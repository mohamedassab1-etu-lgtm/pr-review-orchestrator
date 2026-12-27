"""The supervisor agent: plans the work, reviews it once, proposes the verdict (course ch. 5, star)."""

from __future__ import annotations

import json
from collections.abc import Sequence

from prreview.agentic.analyst import describe_changes, describe_findings
from prreview.agentic.contracts import (
    AgentLog,
    AgentTask,
    AnalystAnswer,
    SupervisorPlan,
    SupervisorReview,
    Verdict,
    VerdictProposal,
)
from prreview.agentic.limits import QUESTION_WORDS, REASON_WORDS
from prreview.agentic.llm import AgentLLM
from prreview.agentic.prompts import (
    SUPERVISOR_PLAN_SYSTEM,
    SUPERVISOR_REVIEW_SYSTEM,
    SUPERVISOR_VERDICT_SYSTEM,
)
from prreview.llm_steps.redact import redact_secrets
from prreview.llm_steps.sanitize import sanitize_output_prose, wrap_untrusted
from prreview.schemas import AgentName, AgentReport, Finding, PRContext

DEFAULT_QUESTIONS: dict[AgentName, str] = {
    "dependency": "Does this change worsen the architecture: broken public functions, new packages, links?",
    "debt": "Does this change make a module harder to maintain, for example by giving it unrelated duties?",
    "security": "Does the changed code open a security hole that the scanner did not report?",
}


def make_plan(llm: AgentLLM, pr: PRContext, reports: Sequence[AgentReport], leads: str) -> SupervisorPlan:
    """Ask for a plan; keep one task per analyst, and only analysts whose tools really ran.

    Design note: when source code changed, every analyst looks at it, even if the supervisor forgot one. The
    supervisor follows the findings of the tools, so it skipped the analysts who could see something new.
    """
    usable = {r.agent for r in reports if r.status != "failed" and r.metrics.get("skipped") != 1.0}
    findings = "\n".join(f"{r.agent} ({r.status}): {describe_findings(r.findings)}" for r in reports)
    user = f"CHANGED FILES\n{describe_changes(pr)}\n\nFINDINGS OF THE TOOLS\n{findings}\n\nLEADS\n{leads}"
    plan = llm.ask(SUPERVISOR_PLAN_SYSTEM, user, SupervisorPlan)
    tasks: dict[AgentName, AgentTask] = {}
    for task in plan.tasks:
        if task.agent in usable:
            question = sanitize_output_prose(redact_secrets(task.question), QUESTION_WORDS)
            tasks.setdefault(task.agent, AgentTask(agent=task.agent, question=question))
    if any(f.category == "source" and f.path.endswith(".py") for f in pr.file_details):
        for agent in DEFAULT_QUESTIONS:
            if agent in usable and agent not in tasks:
                tasks[agent] = AgentTask(agent=agent, question=DEFAULT_QUESTIONS[agent])
    return SupervisorPlan(reason=sanitize_output_prose(plan.reason, REASON_WORDS), tasks=list(tasks.values()))


def review_work(
    llm: AgentLLM, answers: dict[AgentName, AnalystAnswer], reports: Sequence[AgentReport], log: AgentLog
) -> AgentTask | None:
    """Return a second task for one analyst, or `None` when the work is accepted."""
    if not answers:
        return None
    work = {
        agent: {
            "decisions": [d.model_dump(exclude={"suggestion"}) for d in answer.decisions],
            "checks_of_new_findings": [
                {"subject": r.subject, "status": r.status, "detail": r.detail}
                for r in log.remarks
                if r.agent == agent
            ],
        }
        for agent, answer in answers.items()
    }
    findings = "\n".join(describe_findings(r.findings) for r in reports if r.findings)
    # The answers were written after reading hostile code, so they are untrusted here too.
    text = wrap_untrusted(redact_secrets(json.dumps(work, indent=1)), max_chars=12_000)
    user = f"FINDINGS OF THE TOOLS\n{findings or 'none'}\n\nANSWERS OF THE ANALYSTS\n{text}"
    review = llm.ask(SUPERVISOR_REVIEW_SYSTEM, user, SupervisorReview)
    if review.send_back is None or review.send_back not in answers:
        return None
    question = sanitize_output_prose(redact_secrets(review.question), QUESTION_WORDS)
    return AgentTask(agent=review.send_back, question=question) if question else None


def propose_verdict(
    llm: AgentLLM, findings: Sequence[Finding], default: Verdict, computed: Verdict, impact: int
) -> VerdictProposal:
    """Ask for a verdict. `policy.decide_verdict` checks the limits afterwards."""
    items = [
        {
            "finding_id": f.id,
            "category": f.category,
            "severity": f.severity,
            "explanation": wrap_untrusted(redact_secrets(f.explanation or f.title), max_chars=400),
        }
        for f in findings[:12]
    ]
    facts = {
        "default_rules_verdict": default,
        "verdict_computed_from_these_findings": computed,
        "impact_score": impact,
        "findings": items,
    }
    return llm.ask(SUPERVISOR_VERDICT_SYSTEM, json.dumps(facts, indent=1), VerdictProposal)
