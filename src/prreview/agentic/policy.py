"""Limits applied by code to what the agents decide. No LLM is called here.

The rule everywhere: when a decision is refused, the default rule stays in force for that item.
"""

from __future__ import annotations

from collections.abc import Sequence

from prreview.agentic.contracts import (
    Decision,
    DecisionRecord,
    NewCategory,
    NewFinding,
    RemarkRecord,
    Verdict,
    VerdictProposal,
    VerdictRecord,
)
from prreview.agentic.facts import RepoFacts
from prreview.agentic.limits import REASON_WORDS
from prreview.llm_steps.redact import redact_secrets
from prreview.llm_steps.sanitize import EXPLANATION_MAX_WORDS, SUGGESTION_MAX_WORDS, sanitize_output_prose
from prreview.schemas import AgentName, Category, Evidence, Finding, Location, Severity, make_finding_id

SEVERITIES: tuple[Severity, ...] = ("info", "low", "medium", "high", "critical")
VERDICTS: tuple[Verdict, ...] = ("approve", "comment", "request_changes", "block")

ALLOWED_NEW: dict[AgentName, frozenset[NewCategory]] = {
    "dependency": frozenset({"AR7_api_break", "AR8_new_infra_dep", "other"}),
    "debt": frozenset({"AR5_god_module", "other"}),
    "security": frozenset({"SEC_sast", "other"}),
}
# Architecture rules measured on the import graph. Design note: on DEV the agents lowered three correct
# findings with reasons that only repeated them, so a serious one can be explained or raised, not lowered.
MEASURED_ARCHITECTURE: frozenset[Category] = frozenset({"AR1_cycle", "AR2_layer_violation", "AR6_bypass"})
CONFIRMED_CONFIDENCE = 0.8
LINE_TOLERANCE = 2
# A module counts as "too big and still growing" only with these measured values.
GOD_MIN_LINES, GOD_MIN_GROWTH = 400, 60
GOD_MIN_DEFINITIONS, GOD_MIN_NEW_DEFINITIONS = 25, 5


def _clean(text: str, words: int) -> str:
    return sanitize_output_prose(redact_secrets(text), words)


def _verifier_status(finding: Finding) -> str | None:
    checks = [e for e in finding.evidence if e.tool == "verifier" and e.kind == "recheck"]
    return str(checks[-1].data.get("status")) if checks else None


def is_protected(finding: Finding) -> bool:
    """True for a serious architecture problem measured by code: agents may not soften it."""
    return finding.category in MEASURED_ARCHITECTURE and finding.severity in ("high", "critical")


def refuse_severity(finding: Finding, proposed: Severity, reason: str) -> str | None:
    """Return why a severity change is refused, or `None` when it is allowed."""
    step = SEVERITIES.index(proposed) - SEVERITIES.index(finding.severity)
    if finding.category == "SEC_secret":
        return "a hard-coded secret is never changed by an agent"
    if finding.severity == "critical" and step < 0:
        return "a critical problem cannot be softened"
    if is_protected(finding) and step < 0:
        return "a serious architecture problem measured by code cannot be softened"
    if abs(step) > 1:
        return "more than one level"
    if not reason:
        return "no reason given"
    if _verifier_status(finding) == "inconclusive":
        return "the Verifier could not confirm this finding, so the default rule stays"
    return None


def apply_decisions(
    verified: Sequence[Finding],
    decisions: dict[str, tuple[AgentName, Decision]],
    model: str,
) -> tuple[list[Finding], list[DecisionRecord]]:
    """Apply the agents' explanations and, within the limits, their severity changes."""
    updated: list[Finding] = []
    records: list[DecisionRecord] = []
    for finding in verified:
        agent, decision = decisions.get(finding.id, (finding.agent, None))
        if decision is None or finding.category == "SEC_secret" or agent != finding.agent:
            updated.append(finding)
            continue
        reason = _clean(decision.reason, REASON_WORDS)
        changed = decision.severity != finding.severity
        refusal = refuse_severity(finding, decision.severity, reason) if changed else None
        after = finding.severity if refusal else decision.severity
        record = DecisionRecord(
            finding_id=finding.id,
            agent=agent,
            before=finding.severity,
            proposed=decision.severity,
            after=after,
            accepted=refusal is None,
            why=refusal or reason,
        )
        records.append(record)
        evidence = Evidence(
            tool="llm",
            kind="agent_decision",
            data={**record.model_dump(exclude={"finding_id"}), "model": model},
        )
        updated.append(
            finding.model_copy(
                update={
                    "severity": after,
                    "explanation": _clean(decision.explanation, EXPLANATION_MAX_WORDS) or finding.explanation,
                    "suggestion": _clean(decision.suggestion, SUGGESTION_MAX_WORDS) or finding.suggestion,
                    "evidence": [*finding.evidence, evidence],
                }
            )
        )
    return updated, records


# --- new findings --------------------------------------------------------------------------------


def _same_name(claimed: str, real: str) -> bool:
    """`mktemp`, `tempfile.mktemp()` and `tempfile.mktemp(suffix)` name the same thing."""
    a, b = claimed.split("(", 1)[0].strip(), real
    return bool(a) and (a == b or a.rsplit(".", 1)[-1] == b.rsplit(".", 1)[-1])


Proof = tuple[str, int, Severity, str, dict[str, object]]  # path, line, severity, sentence, measured facts


def _prove(claim: NewFinding, facts: RepoFacts) -> Proof | None:
    """Look for a computed fact that proves the claim. The severity comes from code, not from the LLM."""
    if claim.category == "AR7_api_break":
        for change in facts.api_changes:
            # The agent may point at the changed file or at a caller that breaks: both are the same problem.
            places = {change.path, *(facts.modules.get(m) for m in change.users)}
            if claim.path in places and _same_name(claim.subject, change.name):
                severity: Severity = "medium" if change.users else "low"
                users = f"; still imported by {len(change.users)} module(s)" if change.users else ""
                data = {**change.model_dump(exclude={"users"}), "users": change.users[:10]}
                return change.path, change.line, severity, change.detail + users, data
    elif claim.category == "AR8_new_infra_dep":
        for use in facts.new_packages:
            if claim.subject.strip().split(".")[0].lower() == use.package.lower():
                text = f"{use.package} is imported nowhere before the PR"
                return use.path, use.line, "low", text, use.model_dump()
    elif claim.category == "AR5_god_module":
        for size in facts.sizes:
            grown = size.lines_after - size.lines_before
            defs = size.definitions_after - size.definitions_before
            big = size.lines_after >= GOD_MIN_LINES and grown >= GOD_MIN_GROWTH
            many = size.definitions_after >= GOD_MIN_DEFINITIONS and defs >= GOD_MIN_NEW_DEFINITIONS
            if size.path == claim.path and (big or many):
                text = f"{size.lines_after} lines (+{grown}), {size.definitions_after} definitions (+{defs})"
                return size.path, 1, "low", text, size.model_dump()
    elif claim.category == "SEC_sast":
        for call in facts.risky_calls:
            near = abs(call.line - claim.line) <= LINE_TOLERANCE
            if call.path == claim.path and near and _same_name(claim.subject, call.call):
                data = {
                    "rule_id": f"agent:{call.call}",
                    "cwe": call.cwe,
                    "message": call.note,
                    "start_line": call.line,
                    "end_line": call.line,
                }
                return call.path, call.line, "medium", f"{call.call} on an added line: {call.note}", data
    return None


def check_new_finding(
    agent: AgentName,
    claim: NewFinding,
    facts: RepoFacts,
    known: Sequence[Finding],
    model: str,
) -> tuple[RemarkRecord, Finding | None]:
    """Confirm a claim with computed facts, or keep it as a remark that counts for nothing."""
    remark = RemarkRecord(
        agent=agent,
        category=claim.category,
        path=_clean(claim.path, 3)[:200],
        line=claim.line,
        subject=_clean(claim.subject, 8)[:100],
        explanation=_clean(claim.explanation, EXPLANATION_MAX_WORDS),
        status="not_confirmed",
        detail="no computed fact proves it",
    )
    if claim.category != "other" and claim.category not in ALLOWED_NEW[agent]:
        remark.detail = "outside the role of this analyst"
        return remark, None
    if claim.category == "other":
        remark.detail = "this kind of problem cannot be checked by code"
        return remark, None
    proof = _prove(claim, facts)
    if proof is None:
        return remark, None
    path, line, severity, sentence, data = proof
    category: Category = claim.category
    location = Location(path=path, start_line=line, end_line=line)
    fact = Evidence(tool="facts", kind="code_check", data=data)
    finding_id = make_finding_id(category, location, [fact])
    if any(
        f.id == finding_id
        or (f.category == category and f.location.path == path and f.location.start_line == line)
        for f in known
    ):
        remark.status, remark.detail = "duplicate", "already reported"
        return remark, None
    remark.status, remark.detail, remark.finding_id = "confirmed", sentence, finding_id
    remark.path, remark.line = path, line
    recheck = {"status": "confirmed", "tool": "code facts", "previous_severity": severity, "detail": sentence}
    finding = Finding(
        id=finding_id,
        agent=agent,
        category=category,
        title=f"{_TITLES[category]}: {remark.subject}",
        severity=severity,
        confidence=CONFIRMED_CONFIDENCE,
        location=location,
        evidence=[
            fact,
            Evidence(tool="llm", kind="proposed_by_agent", data={"agent": agent, "model": model}),
            Evidence(tool="verifier", kind="recheck", data=recheck),
        ],
        explanation=remark.explanation or sentence,
        suggestion=_clean(claim.suggestion, SUGGESTION_MAX_WORDS) or None,
    )
    return remark, finding


_TITLES: dict[str, str] = {
    "AR5_god_module": "Module with too many responsibilities",
    "AR7_api_break": "Public function or class broken",
    "AR8_new_infra_dep": "New infrastructure dependency",
    "SEC_sast": "Dangerous call",
}


# --- verdict -------------------------------------------------------------------------------------


def within_one_step(verdict: Verdict, default: Verdict) -> Verdict:
    """Bring a verdict back to at most one step from the default one; `block` is never softened."""
    if default == "block":
        return "block"
    base = VERDICTS.index(default)
    return VERDICTS[max(base - 1, min(base + 1, VERDICTS.index(verdict)))]


def decide_verdict(
    default: Verdict, computed: Verdict, proposal: VerdictProposal | None, *, protected: bool = False
) -> VerdictRecord:
    """Final verdict. `default`: default rules only. `computed`: same formula on the agents' findings.

    `protected`: a serious architecture problem was measured, so the verdict cannot go below the default.
    """
    computed = within_one_step(computed, default)
    if protected:
        computed = max(computed, default, key=VERDICTS.index)
    record = VerdictRecord(default_rules=default, computed=computed, final=computed)
    if proposal is None:
        record.why = "no proposal from the supervisor"
        return record
    record.proposed = proposal.verdict
    reason = _clean(proposal.reason, REASON_WORDS)
    if not reason:
        record.why = "refused: no reason given"
    elif within_one_step(proposal.verdict, default) != proposal.verdict:
        limit = "a blocking problem cannot be softened" if default == "block" else "more than one step"
        record.why = f"refused: {limit}"
    elif protected and VERDICTS.index(proposal.verdict) < VERDICTS.index(default):
        record.why = "refused: a serious architecture problem measured by code cannot be softened"
    else:
        record.final, record.accepted, record.why = proposal.verdict, True, reason
    return record
