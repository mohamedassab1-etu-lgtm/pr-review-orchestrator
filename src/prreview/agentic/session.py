"""What the agents share during one review, and the steps the graph calls."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from prreview.agentic import policy, supervisor
from prreview.agentic.analyst import investigate
from prreview.agentic.contracts import (
    AgentLog,
    AgentTask,
    AnalystAnswer,
    Decision,
    StepRecord,
    VerdictProposal,
)
from prreview.agentic.facts import RepoFacts
from prreview.agentic.limits import AGENT_TIME_SHARE, MAX_REMARKS
from prreview.agentic.llm import AgentLLM
from prreview.agentic.tools import Toolbox
from prreview.llm import LLMError
from prreview.observability.budget import BudgetExceeded
from prreview.observability.trace import TraceLogger
from prreview.sandbox import SandboxError
from prreview.schemas import AgentName, AgentReport, Finding, PRContext
from prreview.synthesis.scoring import Verdict

logger = logging.getLogger(__name__)

# Everything that means "the LLM could not do this step": the default rule takes over.
LLM_FAILURES = (LLMError, BudgetExceeded, ValidationError)


def short_reason(exc: Exception) -> str:
    """One line for the report."""
    if isinstance(exc, ValidationError):
        return "answers in the wrong form"
    return " ".join(str(exc).split())[:160]


class AgentSession:
    """Runs the supervisor and the analysts for one review and records what they do."""

    def __init__(self, llm: AgentLLM, trace: TraceLogger | None) -> None:
        self.llm = llm
        self.log = AgentLog()
        self.new_findings: list[Finding] = []
        self.answers: dict[AgentName, AnalystAnswer] = {}
        self.next_tasks: list[AgentTask] = []
        self.started = time.perf_counter()
        self.trace = trace
        self._toolbox: Toolbox | None = None
        self._facts = RepoFacts()

    # --- steps called by the graph -----------------------------------------------------------------

    def open(
        self, pr: PRContext, load_facts: Callable[[], RepoFacts], reports: Sequence[AgentReport]
    ) -> None:
        """Compute the facts and ask the supervisor for a plan."""
        self.started = time.perf_counter()
        if not any(f.path.endswith(".py") for f in pr.file_details):
            self.log.status = "skipped"
            self._problem("no Python file changed, so the agents had nothing to investigate")
            return
        try:
            self._facts = load_facts()
        except (SandboxError, OSError, RuntimeError, ValueError) as exc:
            self._fail(f"facts unavailable ({short_reason(exc)})")
            return
        self._toolbox = Toolbox(pr, self._facts)
        try:
            plan = supervisor.make_plan(self.llm, pr, reports, self._toolbox.leads())
        except LLM_FAILURES as exc:
            self._fail(f"supervisor unavailable ({short_reason(exc)})")
            return
        self.log.plan, self.log.plan_reason = list(plan.tasks), plan.reason
        self.next_tasks = list(plan.tasks)
        names = ", ".join(t.agent for t in plan.tasks) or "nobody"
        self._step(StepRecord(agent="supervisor", thought=plan.reason, action=f"plan: {names}"))

    def work(self, pr: PRContext, reports: Sequence[AgentReport]) -> None:
        """Run the waiting tasks one after the other.

        Design note: one at a time, because the free tier limits calls per minute and the local model can
        only answer one request at a time on this laptop.
        """
        tasks, self.next_tasks = self.next_tasks, []
        findings = {r.agent: r.findings for r in reports}
        for task in tasks:
            if self._out_of_time():
                self._problem(f"{task.agent}: no time left, default rules kept")
                continue
            assert self._toolbox is not None  # tasks exist only after open() succeeded
            try:
                answer = investigate(
                    task.agent,
                    task.question,
                    findings.get(task.agent, []),
                    pr,
                    self._toolbox,
                    self.llm,
                    self._step,
                )
            except LLM_FAILURES as exc:
                self._problem(f"{task.agent}: {short_reason(exc)}; default rules kept")
                continue
            self._receive(task.agent, answer, [f for r in reports for f in r.findings])

    def review(self, reports: Sequence[AgentReport]) -> bool:
        """Let the supervisor send one analyst back. Returns True when there is new work."""
        if not self.answers or self._out_of_time():
            return False
        try:
            task = supervisor.review_work(self.llm, self.answers, reports, self.log)
        except LLM_FAILURES as exc:
            self._problem(f"supervisor review: {short_reason(exc)}")
            return False
        if task is None:
            self._step(StepRecord(agent="supervisor", action="work accepted"))
            return False
        self.next_tasks = [task]
        self.log.plan.append(task)
        self._step(StepRecord(agent="supervisor", thought=task.question, action=f"sent back: {task.agent}"))
        return True

    def close(self) -> None:
        """Set the final status once the investigations are over."""
        if self.log.status == "ok" and self.log.problems:
            self.log.status = "partial" if self.answers else "failed"
        self.log.remarks = self.log.remarks[:MAX_REMARKS]
        self.log.code_chars_sent = self._toolbox.code_chars if self._toolbox else 0

    def decisions(self) -> dict[str, tuple[AgentName, Decision]]:
        """Last decision of each analyst, by finding id."""
        return {d.finding_id: (agent, d) for agent, a in self.answers.items() for d in a.decisions}

    def propose(
        self, findings: Sequence[Finding], default: Verdict, computed: Verdict, impact: int
    ) -> VerdictProposal | None:
        """Ask the supervisor for a verdict; `None` means the code verdict stays."""
        if not self.answers or not findings:
            return None
        try:
            return supervisor.propose_verdict(self.llm, findings, default, computed, impact)
        except LLM_FAILURES as exc:
            self._problem(f"verdict: {short_reason(exc)}")
            return None

    def notices(self) -> list[str]:
        """Lines for the report: how the agents did, and where default rules replaced them."""
        log = self.log
        if log.status in ("failed", "skipped"):
            return [f"Agent mode: default rules used for the whole review ({'; '.join(log.problems)})."]
        refused = sum(not d.accepted for d in log.decisions)
        confirmed = sum(r.status == "confirmed" for r in log.remarks)
        unproven = sum(r.status == "not_confirmed" for r in log.remarks)
        moved = sum(d.accepted and d.before != d.after for d in log.decisions)
        lines = [
            f"Agent mode: {moved} severity change(s) accepted, {refused} refused; "
            f"{confirmed} new finding(s) confirmed by code, {unproven} not confirmed."
        ]
        return lines + [f"Agent mode: {p}." for p in log.problems]

    # --- helpers -----------------------------------------------------------------------------------

    def _receive(self, agent: AgentName, answer: AnalystAnswer, known: list[Finding]) -> None:
        """Store an answer. A second investigation replaces the first one of the same analyst."""
        self.answers[agent] = answer
        self.new_findings = [f for f in self.new_findings if f.agent != agent]
        self.log.remarks = [r for r in self.log.remarks if r.agent != agent]
        for claim in answer.new_findings:
            remark, finding = policy.check_new_finding(
                agent, claim, self._facts, [*known, *self.new_findings], self.llm.model
            )
            self.log.remarks.append(remark)
            if finding is not None:
                self.new_findings.append(finding)
            outcome = {"confirmed": "confirmed by code", "duplicate": "already known"}.get(
                remark.status, "not confirmed"
            )
            self._step(StepRecord(agent="check", action=f"{remark.subject}: {outcome}", result=remark.detail))

    def _step(self, record: StepRecord) -> None:
        """Keep a step in the log and show it live (extra line in `trace.jsonl`)."""
        self.log.steps.append(record)
        if self.trace is None:
            return
        line = {
            "ts": datetime.now(tz=UTC).isoformat(),
            "run_id": self.trace.run_id,
            "node": "agent_step",
            "status": "ok",
            "seconds": round(time.perf_counter() - self.started, 3),
            **record.model_dump(),
        }
        with self.trace.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    def _problem(self, text: str) -> None:
        logger.warning("Agent mode: %s", text)
        self.log.problems.append(text)

    def _fail(self, text: str) -> None:
        self.log.status = "failed"
        self._problem(text)

    def _out_of_time(self) -> bool:
        budget = self.llm.budget
        return budget.elapsed_s() >= budget.max_seconds * AGENT_TIME_SHARE
