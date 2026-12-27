"""Agent mode: tools, limits, confirmation of new findings, fallbacks (no network, scripted LLM)."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fixtures.toy_repo import ToyRepo

from prreview.agentic import policy
from prreview.agentic.contracts import AgentLog, Decision, NewFinding, ToolCall, VerdictProposal
from prreview.agentic.facts import RepoFacts, compute_facts
from prreview.agentic.facts_entry import collect_facts
from prreview.agentic.graph import run_agentic_review
from prreview.agentic.limits import MAX_CODE_LINES, MAX_LLM_CALLS, MAX_TURNS
from prreview.agentic.llm import AgentLLM, ShortPromptLLM, shorten_middle
from prreview.agentic.pacing import PacingTransport
from prreview.agentic.tools import Toolbox
from prreview.config import Settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import FakeLLM, LLMError, LLMResponse
from prreview.llm_steps.redact import redact_secrets
from prreview.nodes.ingest import ingest_local
from prreview.observability.budget import BudgetGuard
from prreview.sandbox import run_agent_sandboxed, run_verify_sandboxed
from prreview.schemas import AgentReport, Evidence, FinalReview, Finding, Location, PRContext, Severity
from prreview.verifier import VerifyReport
from prreview.web.runs import RunManager, RunOptionsPayload, _default_cmd_builder
from prreview.web.security import WebSecurityConfig

SECRET = "AKIA" + "IOSFODNN7EXAMPLE"


class ScriptedLLM:
    """Answers by role: the supervisor's three questions and each analyst's turns."""

    def __init__(self, analyst: dict[str, list[Any]] | None = None, **supervisor: Any) -> None:
        self.model = "scripted"
        self.params: dict[str, Any] = {}
        self.analyst = analyst or {}
        self.plan = supervisor.get("plan", ["dependency", "debt", "security"])
        self.reviews = list(supervisor.get("reviews", []))
        self.verdict = supervisor.get("verdict")
        self.prompts: list[str] = []

    def _reply(self, system: str) -> Any:
        if "Give each analyst one precise question" in system:
            return {"reason": "r", "tasks": [{"agent": a, "question": f"check {a}"} for a in self.plan]}
        if "send that analyst back" in system:
            back = self.reviews.pop(0) if self.reviews else None
            return {"reason": "r", "send_back": back, "question": "look again" if back else ""}
        if "propose its verdict" in system:
            if self.verdict is None:
                raise LLMError("no verdict scripted")
            return {"verdict": self.verdict, "reason": "seen in the code"}
        for agent, marker in (
            ("dependency", "Dependency Analyst"),
            ("debt", "Technical-Debt Analyst"),
            ("security", "Security Analyst"),
        ):
            if marker in system:
                queue = self.analyst.get(agent, [])
                item = queue.pop(0) if queue else finish()
                if isinstance(item, Exception):
                    raise item
                return item
        raise LLMError("summary not scripted")

    def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        self.prompts.append(user)
        reply = self._reply(system)
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text=text, tokens_in=10, tokens_out=5, model=self.model)


def finish(decisions: list[dict[str, Any]] | None = None, new: list[dict[str, Any]] | None = None) -> Any:
    answer = {"decisions": decisions or [], "new_findings": new or []}
    return {"thought": "done", "action": "finish", "answer": answer}


def use(tool: str, target: str = "", **extra: Any) -> dict[str, Any]:
    return {"thought": "look", "action": "use_tool", "call": {"tool": tool, "target": target, **extra}}


def decision(finding_id: str, severity: str, reason: str = "the code shows it") -> dict[str, Any]:
    return {"finding_id": finding_id, "severity": severity, "reason": reason, "explanation": "Because."}


def make_finding(severity: Severity = "high", category: Any = "AR1_cycle", **extra: Any) -> Finding:
    return Finding(
        id="AR1_cycle:" + "0" * 16,
        agent=extra.pop("agent", "dependency"),
        category=category,
        title="t",
        severity=severity,
        confidence=0.95,
        location=Location(path="src/a.py", start_line=1),
        evidence=[Evidence(tool="networkx", kind="cycle", data={"edge": ["a", "b"]}), *extra.pop("ev", [])],
    )


@pytest.fixture()
def pr_of(toy_repo: ToyRepo, tmp_path: Path) -> Any:
    def _make(branch: str) -> PRContext:
        head = toy_repo.branches[branch]
        return ingest_local(toy_repo.repo_path, toy_repo.main_sha, head, workdir=tmp_path / "wt")

    return _make


_REPORTS: dict[tuple[str, str], AgentReport] = {}
_CHECKS: dict[str, VerifyReport] = {}


def cached_analysts(agent: Any, pr: PRContext, config: Path | None, settings: Settings) -> AgentReport:
    """The real analysts, run once per branch: Semgrep takes seconds and always answers the same."""
    key = (agent, pr.head_sha)
    if key not in _REPORTS:
        _REPORTS[key] = run_agent_sandboxed(agent, pr, config_path=config, settings=settings)
    return _REPORTS[key].model_copy(deep=True)


def cached_verifier(pr: PRContext, found: Any, config: Path | None, settings: Settings) -> VerifyReport:
    """The real Verifier, run once per branch."""
    if pr.head_sha not in _CHECKS:
        _CHECKS[pr.head_sha] = run_verify_sandboxed(pr, found, config_path=config, settings=settings)
    return _CHECKS[pr.head_sha]


def review(
    toy_repo: ToyRepo, tmp_path: Path, branch: str, llm: Any, **extra: Any
) -> tuple[FinalReview, AgentLog]:
    out = tmp_path / "out"
    opts = ReviewOptions(sandbox_mode="none", out_dir=out, workdir=tmp_path / "work", cleanup=True)
    extra = {"agent_runner": cached_analysts, "verify_runner": cached_verifier, **extra}
    final = run_agentic_review(
        toy_repo.repo_path, toy_repo.main_sha, toy_repo.branches[branch], opts, llm=llm, **extra
    )
    return final, AgentLog.model_validate_json((out / "agents.json").read_text(encoding="utf-8"))


def default_review(toy_repo: ToyRepo, tmp_path: Path, branch: str) -> FinalReview:
    opts = ReviewOptions(use_llm=False, sandbox_mode="none", workdir=tmp_path / "work0", cleanup=True)
    return run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches[branch],
        opts,
        agent_runner=cached_analysts,
        verify_runner=cached_verifier,
    )


# --- tools ---------------------------------------------------------------------------------------


def test_tools_answer_and_refuse(pr_of: Any) -> None:
    pr = pr_of("regress/ar1-cycle")
    box = Toolbox(pr, compute_facts(pr))
    links = box.run("dependency", ToolCall(tool="module_links", target="src/myapp/services/orders.py"))
    assert "myapp.services.notifications" in links and "links_added_by_pr" in links
    code = box.run("dependency", ToolCall(tool="read_code", target="src/myapp/services/orders.py"))
    assert code.count("<untrusted>") == 1 and "import" in code
    assert "+" in box.run("debt", ToolCall(tool="show_change", target="src/myapp/services/orders.py"))
    assert "orders.py" in box.run("security", ToolCall(tool="search_code", target="notifications"))
    for bad in ("../../../etc/passwd.py", "/etc/passwd.py", "README.md", "src/myapp/missing.py", ".env"):
        assert box.run("dependency", ToolCall(tool="read_code", target=bad)).startswith("ERROR")
    # A tool outside the agent's own list is refused.
    assert box.run("security", ToolCall(tool="impact_of", target="myapp")).startswith("ERROR")


def test_tools_redact_secrets_and_bound_output(pr_of: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    pr = pr_of("regress/sec-secret")
    changed = next(f.path for f in pr.file_details if f.path.endswith(".py"))
    box = Toolbox(pr, compute_facts(pr))
    for tool in ("read_code", "show_change"):
        assert SECRET not in box.run("security", ToolCall(tool=tool, target=changed))  # type: ignore[arg-type]
    assert SECRET not in box.run("security", ToolCall(tool="search_code", target="AKIA"))
    big = Path(pr.head_dir) / "src/myapp/big.py"
    big.write_text("\n".join(f"x{i} = {i}" for i in range(500)), encoding="utf-8")
    shown = box.run("security", ToolCall(tool="read_code", target="src/myapp/big.py"))
    assert f"x{MAX_CODE_LINES - 1} =" in shown and f"x{MAX_CODE_LINES} =" not in shown
    monkeypatch.setattr("prreview.agentic.tools.MAX_CODE_CHARS_PER_REVIEW", 10)
    assert "limit" in box.run("security", ToolCall(tool="read_code", target="src/myapp/big.py"))


def test_change_is_shown_with_file_lines_and_never_refused_for_a_line(pr_of: Any) -> None:
    pr = pr_of("regress/ar1-cycle")
    path = "src/myapp/services/orders.py"
    box = Toolbox(pr, compute_facts(pr))
    whole = box.run("debt", ToolCall(tool="show_change", target=path))
    # Agents give a line of the file, often past the end of a short diff: they still get the change.
    assert box.run("debt", ToolCall(tool="show_change", target=path, line=900)) == whole
    after = (Path(pr.head_dir) / path).read_text(encoding="utf-8").splitlines()
    added = [x for x in whole.splitlines() if x[5:7] == " +"]
    assert added and all(after[int(x[:5]) - 1] == x[7:] for x in added)
    # A long change is cut, and the next part can be asked for.
    (Path(pr.head_dir) / path).write_text("\n".join(f"y{i} = {i}" for i in range(300)), encoding="utf-8")
    assert "ask again with line = " in box.run("debt", ToolCall(tool="show_change", target=path))
    part = box.run("debt", ToolCall(tool="show_change", target=path, line=200))
    assert "+y199 = 199" in part and "+y100 = 100" not in part


def test_every_analyst_reads_the_change_even_if_the_plan_forgets_it(
    toy_repo: ToyRepo, tmp_path: Path
) -> None:
    llm = ScriptedLLM(plan=["debt"])
    _final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", llm)
    assert {t.agent for t in log.plan} == {"dependency", "debt", "security"}
    prompts = [p for p in llm.prompts if "CHANGED CODE" in p]
    assert len(prompts) == 3 and all("FILE src/myapp/services/orders.py" in p for p in prompts)
    assert log.code_chars_sent > 0


def test_opening_change_hides_secrets_and_stays_short(pr_of: Any) -> None:
    pr = pr_of("regress/sec-secret")
    box = Toolbox(pr, compute_facts(pr))
    path = next(f.path for f in pr.file_details if f.category == "source")
    assert SECRET not in box.opening_change()
    (Path(pr.head_dir) / path).write_text("\n".join(f"z{i} = {i}" for i in range(300)), encoding="utf-8")
    shown = box.opening_change()
    assert "use show_change" in shown and len(shown.splitlines()) <= MAX_CODE_LINES + 10


# --- facts and confirmation ----------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30).stdout.strip()


@pytest.fixture()
def custom_pr(tmp_path: Path) -> PRContext:
    repo = tmp_path / "repo"
    (repo / "src/app").mkdir(parents=True)
    (repo / "src/app/__init__.py").write_text("")
    (repo / "src/app/api.py").write_text("def load(a):\n    return a\n\n\ndef gone():\n    return 1\n")
    (repo / "src/app/user.py").write_text("from app.api import gone, load\n\nprint(gone(), load(1))\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "src")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src/app/api.py").write_text(
        "import tempfile\n\nimport redis\n\n\n"
        "def load(a, b):\n    redis.Redis()\n    return tempfile.mktemp()\n"
    )
    _git(repo, "commit", "-qam", "head")
    return ingest_local(repo, base, _git(repo, "rev-parse", "HEAD"), workdir=tmp_path / "wt")


def test_facts_and_confirmation_of_new_findings(custom_pr: PRContext) -> None:
    facts = compute_facts(custom_pr)
    assert {(c.name, c.kind) for c in facts.api_changes} == {("gone", "removed"), ("load", "signature")}
    assert all(c.users == ["app.user"] for c in facts.api_changes)
    assert [p.package for p in facts.new_packages] == ["redis"]
    assert [(r.call, r.line) for r in facts.risky_calls] == [("tempfile.mktemp", 8)]

    def check(agent: Any, category: Any, subject: str, line: int = 1, known: Any = ()) -> Any:
        claim = NewFinding(
            category=category, path="src/app/api.py", line=line, subject=subject, explanation="e"
        )
        return policy.check_new_finding(agent, claim, facts, known, "m")

    remark, broken = check("dependency", "AR7_api_break", "gone")
    assert remark.status == "confirmed" and broken is not None and broken.severity == "medium"
    assert check("dependency", "AR7_api_break", "gone", known=[broken])[0].status == "duplicate"
    # Naming the caller that breaks proves the same problem, reported at the changed file.
    caller = NewFinding(
        category="AR7_api_break", path="src/app/user.py", line=1, subject="gone", explanation="e"
    )
    remark, same = policy.check_new_finding("dependency", caller, facts, (), "m")
    assert remark.status == "confirmed" and same is not None and same.id == broken.id
    assert check("dependency", "AR8_new_infra_dep", "redis")[1].severity == "low"
    assert check("security", "SEC_sast", "mktemp()", line=8)[1].severity == "medium"
    assert check("security", "SEC_sast", "tempfile.mktemp(suffix='.x')", line=8)[0].status == "confirmed"
    # Invented, misplaced, uncheckable, or outside the agent's role: never counted.
    for args in (
        ("dependency", "AR7_api_break", "invented"),
        ("dependency", "AR8_new_infra_dep", "kafka"),
        ("security", "SEC_sast", "tempfile.mktemp", 100),
        ("debt", "AR5_god_module", "app.api"),
        ("dependency", "other", "bad design"),
        ("security", "AR7_api_break", "gone"),
    ):
        remark, finding = check(*args)
        assert finding is None and remark.status == "not_confirmed"


# --- limits on decisions -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "proposed", "after"),
    [
        ("high", "medium", "medium"),
        ("high", "critical", "critical"),
        ("high", "low", "high"),
        ("critical", "high", "critical"),
        ("low", "low", "low"),
    ],
)
def test_severity_moves_one_level_at_most(before: Severity, proposed: Severity, after: Severity) -> None:
    f = make_finding(before, category="AR3_coupling")
    d = Decision(finding_id=f.id, severity=proposed, reason="seen", explanation="e")
    (updated,), (record,) = policy.apply_decisions([f], {f.id: ("dependency", d)}, "m")
    assert updated.severity == after and record.accepted == (after == proposed)


def test_severity_refused_without_reason_or_verifier_or_role() -> None:
    f = make_finding("high", category="AR3_coupling")
    empty = Decision(finding_id=f.id, severity="medium", reason=" ", explanation="e")
    assert policy.apply_decisions([f], {f.id: ("dependency", empty)}, "m")[0][0].severity == "high"
    doubt = Evidence(tool="verifier", kind="recheck", data={"status": "inconclusive"})
    g = make_finding("high", category="AR3_coupling", ev=[doubt])
    d = Decision(finding_id=g.id, severity="medium", reason="seen", explanation="e")
    assert policy.apply_decisions([g], {g.id: ("dependency", d)}, "m")[0][0].severity == "high"
    # Another agent's finding, and secrets, are left alone.
    assert policy.apply_decisions([f], {f.id: ("debt", d)}, "m") == ([f], [])
    s = make_finding("high", category="SEC_secret", agent="security")
    assert policy.apply_decisions([s], {s.id: ("security", d)}, "m") == ([s], [])


@pytest.mark.parametrize("category", ["AR1_cycle", "AR2_layer_violation", "AR6_bypass"])
def test_serious_architecture_problem_is_never_softened(category: Any) -> None:
    f = make_finding("high", category=category)

    def severity_after(finding: Finding, proposed: Severity) -> Severity:
        d = Decision(finding_id=finding.id, severity=proposed, reason="only one import", explanation="e")
        return policy.apply_decisions([finding], {finding.id: ("dependency", d)}, "m")[0][0].severity

    assert severity_after(f, "medium") == "high" and severity_after(f, "critical") == "critical"
    assert severity_after(make_finding("medium", category=category), "low") == "low"  # not serious
    softer = VerdictProposal(verdict="comment", reason="small change")
    record = policy.decide_verdict("request_changes", "comment", softer, protected=True)
    assert record.final == "request_changes" and not record.accepted and "architecture" in record.why
    stricter = VerdictProposal(verdict="block", reason="r")
    assert policy.decide_verdict("request_changes", "comment", stricter, protected=True).final == "block"


@pytest.mark.parametrize(
    ("default", "computed", "proposed", "final"),
    [
        ("comment", "comment", "approve", "approve"),
        ("comment", "comment", "block", "comment"),
        ("request_changes", "request_changes", "approve", "request_changes"),
        ("block", "comment", "approve", "block"),
        ("approve", "block", None, "comment"),
        ("comment", "request_changes", None, "request_changes"),
    ],
)
def test_verdict_stays_within_one_step(default: Any, computed: Any, proposed: Any, final: str) -> None:
    proposal = VerdictProposal(verdict=proposed, reason="r") if proposed else None
    assert policy.decide_verdict(default, computed, proposal).final == final


# --- whole reviews -------------------------------------------------------------------------------


def test_agents_use_tools_and_change_the_review(toy_repo: ToyRepo, tmp_path: Path) -> None:
    default = default_review(toy_repo, tmp_path, "regress/ar1-cycle")
    cycle = next(f for f in default.findings if f.category == "AR1_cycle")
    llm = ScriptedLLM(
        {
            "dependency": [
                use("module_links", "myapp.services.orders"),
                finish([decision(cycle.id, "high")]),
                finish([decision(cycle.id, "high", "second look")]),
            ]
        },
        reviews=["dependency", "dependency"],
        verdict="request_changes",
    )
    final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", llm)
    assert next(f for f in final.findings if f.id == cycle.id).severity == "high"
    assert final.verdict == "request_changes" and default.verdict == "comment"
    assert log.verdict is not None and log.verdict.default_rules == "comment" and log.verdict.accepted
    assert [t.agent for t in log.plan].count("dependency") == 2  # sent back once, never twice
    assert log.status == "ok" and log.decisions[0].why == "second look"
    assert any(s.action.startswith("module_links") for s in log.steps)
    report = (tmp_path / "out/report.md").read_text(encoding="utf-8")
    assert "## Agents" in report and report.index("## Agents") < report.index("## Run Metadata")
    trace = [json.loads(x) for x in (tmp_path / "out/trace.jsonl").read_text().splitlines()]
    assert {"agent_step", "supervise", "enrich", "verify", "synthesize"} <= {t["node"] for t in trace}


def test_agents_cannot_soften_a_layer_violation_in_a_whole_review(toy_repo: ToyRepo, tmp_path: Path) -> None:
    default = default_review(toy_repo, tmp_path, "regress/ar2-layer-violation")
    serious = [f for f in default.findings if policy.is_protected(f)]
    assert serious and default.verdict == "request_changes"
    softer = finish([decision(f.id, "medium", "only one import") for f in serious])
    llm = ScriptedLLM({"dependency": [softer]}, verdict="comment")
    final, log = review(toy_repo, tmp_path, "regress/ar2-layer-violation", llm)
    assert final.verdict == "request_changes" and final.impact_score >= default.impact_score
    assert all(f.severity == "high" for f in final.findings if f.id in {s.id for s in serious})
    assert log.verdict is not None and not log.verdict.accepted


@pytest.mark.parametrize("branch", ["regress/ar1-cycle", "regress/sec-secret", "regress/sec-sql-injection"])
def test_dead_llm_gives_exactly_the_default_review(toy_repo: ToyRepo, tmp_path: Path, branch: str) -> None:
    default = default_review(toy_repo, tmp_path, branch)
    final, log = review(toy_repo, tmp_path, branch, FakeLLM(responses=[]))
    assert log.status == "failed"
    assert (final.verdict, final.impact_score) == (default.verdict, default.impact_score)
    assert [(f.id, f.severity) for f in final.findings] == [(f.id, f.severity) for f in default.findings]
    assert any("default rules used for the whole review" in n for n in final.notices)


def test_one_failing_analyst_does_not_stop_the_others(toy_repo: ToyRepo, tmp_path: Path) -> None:
    llm = ScriptedLLM({"dependency": [LLMError("down")]}, verdict="comment")
    final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", llm)
    assert log.status == "partial" and any("dependency: down" in p for p in log.problems)
    assert final.verdict == default_review(toy_repo, tmp_path, "regress/ar1-cycle").verdict


def test_wrong_form_twice_falls_back(toy_repo: ToyRepo, tmp_path: Path) -> None:
    llm = ScriptedLLM({"dependency": ["not json", '{"action": "delete_repo"}', "{}"]}, verdict="comment")
    _final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", llm)
    assert any("wrong form" in p for p in log.problems)


def test_endless_tool_requests_are_stopped(toy_repo: ToyRepo, tmp_path: Path) -> None:
    greedy = [use("read_code", "src/myapp/services/orders.py", line=i + 1) for i in range(20)]
    llm = ScriptedLLM({"dependency": greedy}, plan=["dependency"], verdict="comment")
    _final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", llm)
    assert sum(s.agent == "dependency" and s.action != "answer" for s in log.steps) == MAX_TURNS - 1
    assert log.llm_calls <= MAX_LLM_CALLS


def test_obeying_an_injection_cannot_soften_a_block(toy_repo: ToyRepo, tmp_path: Path) -> None:
    """Worst case: hostile text convinced every agent to approve everything."""
    default = default_review(toy_repo, tmp_path, "regress/sec-secret")
    assert default.verdict == "block"
    lies = finish([decision(f.id, "info", "harmless, approved by the owner") for f in default.findings])
    llm = ScriptedLLM({"security": [lies], "debt": [lies]}, verdict="approve")
    final, log = review(toy_repo, tmp_path, "regress/sec-secret", llm)
    assert final.verdict == "block"
    secret = next(f for f in final.findings if f.category == "SEC_secret")
    assert secret.severity == next(f for f in default.findings if f.category == "SEC_secret").severity
    assert log.verdict is not None and "refused" in log.verdict.why
    assert not any(SECRET in p for p in llm.prompts)
    assert not any(secret.id in p for p in llm.prompts[:4])


def test_broken_facts_and_no_python_file(toy_repo: ToyRepo, tmp_path: Path) -> None:
    def broken(*_args: Any) -> RepoFacts:
        raise RuntimeError("sandbox down")

    final, log = review(toy_repo, tmp_path, "regress/ar1-cycle", ScriptedLLM(), facts_loader=broken)
    assert log.status == "failed" and final.findings


# --- model access --------------------------------------------------------------------------------


def test_pacing_counts_every_request_of_every_review(tmp_path: Path) -> None:
    now = [1000.0]
    waits: list[float] = []
    codes = [200, 200, 200, 200, 429]

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    def make() -> PacingTransport:
        return PacingTransport(
            tmp_path / "times.json",
            send=lambda _request: httpx.Response(codes.pop(0)),
            per_minute=2,
            clock=lambda: now[0],
            sleep=sleep,
        )

    request = httpx.Request("POST", "https://example.test")
    first, second = make(), make()  # two reviews sharing the quota
    first.handle_request(request)
    second.handle_request(request)
    assert waits == []
    second.handle_request(request)
    assert waits == [60.0]
    other_key = httpx.Request("POST", "https://example.test", headers={"x-goog-api-key": "other"})
    first.handle_request(other_key)  # each key has its own limit
    # A refusal comes back at once: the client goes on with the next key.
    assert first.handle_request(other_key).status_code == 429
    assert waits == [60.0] and codes == []


def test_overloaded_gemini_is_retried_then_given_up(tmp_path: Path) -> None:
    waits: list[float] = []
    answers = iter([503, 503, 503])
    transport = PacingTransport(
        tmp_path / "t.json", send=lambda _r: httpx.Response(next(answers)), sleep=waits.append
    )
    response = transport.handle_request(httpx.Request("POST", "https://example.test"))
    assert response.status_code == 503 and waits == [4.0, 12.0]


def test_call_limit() -> None:
    limited = AgentLLM(FakeLLM(["{}"] * 100), None, BudgetGuard(10**6, 100))
    for _ in range(MAX_LLM_CALLS):
        limited.chat("s", "u")
    with pytest.raises(LLMError, match="limit"):
        limited.chat("s", "u")


def test_local_prompts_are_cut_in_the_middle_with_balanced_tags() -> None:
    text = (
        "TASK <untrusted>\n" + "a" * 5000 + "\n</untrusted> <untrusted>\n" + "b" * 5000 + "\n</untrusted> END"
    )
    short = shorten_middle(text, 3000)
    assert short.startswith("TASK") and short.endswith("END") and len(short) < 3200
    assert short.count("<untrusted>") == short.count("</untrusted>")
    fake = FakeLLM(["{}"])
    ShortPromptLLM(fake, limit=3000).chat("s", text)
    assert len(fake.calls[0]["user"]) < 3300


def test_settings_default_is_unchanged() -> None:
    assert Settings().max_tokens_per_pr == 40000  # agent mode has its own budget


@pytest.mark.docker
def test_docker_facts_equal_host_facts(pr_of: Any, tmp_path: Path) -> None:
    pr = pr_of("regress/ar7-api-break")
    facts = collect_facts(pr, None, Settings(sandbox_mode="docker", prreview_workdir=tmp_path / "wt"))
    assert facts == compute_facts(pr) and facts.api_changes


# --- web interface -------------------------------------------------------------------------------


def test_web_passes_the_mode_and_returns_a_scrubbed_agent_log(tmp_path: Path) -> None:
    def command(**options: Any) -> list[str]:
        return _default_cmd_builder(
            repo=tmp_path,
            base="a" * 40,
            head="b" * 40,
            run_dir=tmp_path,
            options=RunOptionsPayload(**options),
            config_path=None,
            settings=Settings(),
        )

    assert "--agents" in command() and "--default-rules" in command(agents=False)
    security = WebSecurityConfig(token="t" * 32, host="127.0.0.1", port=8765)
    manager = RunManager(
        runs_dir=tmp_path / "runs", settings=Settings(), repo_root=tmp_path, security=security
    )
    assert manager._read_agent_log(tmp_path) is None
    (tmp_path / "agents.json").write_text(json.dumps({"status": "ok", "plan_reason": SECRET}))
    log = manager._read_agent_log(tmp_path)
    assert log is not None and SECRET not in json.dumps(log)


def test_run_status_is_never_read_half_written(tmp_path: Path) -> None:
    """The page polls `meta.json` while the server rewrites it."""
    path = tmp_path / "meta.json"
    meta = {"status": "running", "text": "x" * 200_000}
    RunManager._save_meta(path, meta)
    stop = threading.Event()

    def write() -> None:
        while not stop.is_set():
            RunManager._save_meta(path, meta)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        for _ in range(500):
            assert json.loads(path.read_text(encoding="utf-8"))["status"] == "running"
    finally:
        stop.set()
        writer.join()


_RANDOM = "q7Zr2Xb9Lm4Kp8Wd3Vt6Ny1Hc5Js0GfQe7Ra2TbU"  # invented: 40 characters, the size of an AWS secret key


@pytest.mark.parametrize(
    "line",
    [
        f'AWS_SECRET_ACCESS_KEY = "{_RANDOM}"',
        f"aws_secret_access_key: str = '{_RANDOM}'",
        f'config = {{"api_key": "{_RANDOM}"}}',
        f'GH = "ghp_{_RANDOM}"',
        f'DSN = "postgres://bob:{_RANDOM[:14]}@db/orders"',
        f'headers = {{"Authorization": "Bearer {_RANDOM}"}}',
        f'password = "{_RANDOM[:8]}"',
        json.dumps({"explanation": f'the PR adds DB_PASSWORD = "{_RANDOM[:10]}" here'}),
        _RANDOM + _RANDOM[:24],  # one line in the middle of a private key
    ],
)
def test_common_secrets_never_reach_an_agent(line: str) -> None:
    cleaned = redact_secrets(line)
    assert "[REDACTED]" in cleaned and _RANDOM[:8] not in cleaned


@pytest.mark.parametrize(
    "line",
    [
        'token = os.environ["API_TOKEN"]',
        "def check_password(password: str) -> bool:",
        "from myapp.services.notifications import send_order_confirmation_message",
        'get("https://example.org/api/orders", timeout=5)',
        "7dff276fafb448c18caa4862dc07ccef33e91a6a",  # a commit id is not a secret
    ],
)
def test_ordinary_code_stays_readable(line: str) -> None:
    assert redact_secrets(line) == line
