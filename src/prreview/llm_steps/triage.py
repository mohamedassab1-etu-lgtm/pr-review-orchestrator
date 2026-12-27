"""Host-only LLM triage for SEC_sast findings with downgrade-only severity enforcement (3b-3)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from prreview.llm import LLM, LLMCache, LLMError, call_json
from prreview.llm_steps.explain import AccountingLLMProxy
from prreview.llm_steps.prompts import SECURITY_TRIAGE_SYSTEM
from prreview.llm_steps.redact import redact_secrets as redact_code
from prreview.llm_steps.sanitize import (
    MAX_TRIAGE,
    REASON_MAX_WORDS,
    SNIPPET_WINDOW_LINES,
    redact_secrets,
    sanitize_output_prose,
    template_explanation,
    wrap_untrusted,
)
from prreview.nodes.ingest import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.observability.budget import BudgetExceeded, BudgetGuard
from prreview.schemas import AgentReport, Evidence, Finding, PRContext, Severity

logger = logging.getLogger(__name__)

_SEVERITY_ORDER: dict[Severity, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


class SecurityTriageResponse(BaseModel):
    """Closed schema returned by the LLM for a single `SEC_sast` triage call."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["true_positive", "false_positive", "needs_human"]
    reason: str
    exploit_plausibility: Literal["low", "medium", "high"]


def _read_snippet_window(
    head_dir: Path,
    rel_path: str,
    start_line: int,
    end_line: int,
    *,
    window_lines: int = SNIPPET_WINDOW_LINES,
) -> str:
    """Safely read a bounded code window around `[start_line, end_line]` from the host worktree."""
    cleaned = rel_path.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned or cleaned.startswith("/"):
        return "[unavailable: unsafe path]"

    try:
        resolved = safe_resolve_in_worktree(head_dir, f"./{cleaned}" if cleaned.startswith("-") else cleaned)
    except IngestError:
        return "[unavailable: path rejected]"

    if resolved.is_symlink() or not resolved.is_file():
        return "[unavailable: missing or symlink file]"
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            return "[unavailable: file exceeds size limit]"
        raw = resolved.read_bytes()
    except OSError:
        return "[unavailable: read error]"

    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return "[unavailable: binary file]"

    lines = raw.decode("utf-8", errors="replace").splitlines()
    if not lines:
        return ""

    s_line = max(1, start_line)
    e_line = max(s_line, end_line)
    center = (s_line + e_line) // 2
    half = max(1, window_lines // 2)
    win_start = max(1, center - half)
    win_end = min(len(lines), win_start + window_lines - 1)
    if win_end - win_start + 1 < window_lines and win_start > 1:
        win_start = max(1, win_end - window_lines + 1)

    formatted: list[str] = []
    for ln in range(win_start, win_end + 1):
        prefix = ">>" if s_line <= ln <= e_line else "  "
        formatted.append(f"{prefix} {ln:4d}: {lines[ln - 1]}")
    return "\n".join(formatted)


def _build_triage_user_prompt(finding: Finding, pr: PRContext) -> str:
    ev_data = finding.evidence[0].data if finding.evidence else {}
    start_line = finding.location.start_line or 1
    end_line = finding.location.end_line or start_line
    raw_window = _read_snippet_window(Path(pr.head_dir), finding.location.path, start_line, end_line)
    redacted_window = redact_code(raw_window)
    wrapped_snippet = wrap_untrusted(redacted_window)

    payload: dict[str, Any] = {
        "id": finding.id,
        "rule_id": str(ev_data.get("rule_id", "")),
        "cwe": str(ev_data.get("cwe", "")),
        "message": str(ev_data.get("message", "")),
        "path": wrap_untrusted(redact_secrets(finding.location.path), max_chars=200),
        "start_line": start_line,
        "end_line": end_line,
        "snippet_window": wrapped_snippet,
    }
    return json.dumps(payload, sort_keys=True, indent=2)


def _apply_triage_verdict(
    finding: Finding,
    triage: SecurityTriageResponse,
    *,
    model_name: str,
) -> Finding:
    clean_reason = sanitize_output_prose(triage.reason, REASON_MAX_WORDS)
    base_exp = finding.explanation.strip() or template_explanation(finding)

    # Code-owned severity policy: false_positive can only downgrade to "info", never upgrade.
    if triage.verdict == "false_positive":
        new_sev: Severity = "info"
        reason_txt = clean_reason or "marked false positive by triage"
        new_exp = f"Triaged as likely false positive: {reason_txt}"
    elif triage.verdict == "true_positive":
        new_sev = finding.severity
        reason_txt = clean_reason or "confirmed by triage"
        new_exp = f"{base_exp} (Triaged true positive: {reason_txt})"
    else:
        new_sev = finding.severity
        reason_txt = clean_reason or "needs manual verification"
        new_exp = f"{base_exp} (Needs human review: {reason_txt})"

    triage_ev = Evidence(
        tool="llm",
        kind="triage_verdict",
        data={
            "verdict": triage.verdict,
            "exploit_plausibility": triage.exploit_plausibility,
            "previous_severity": finding.severity,
            "model": model_name,
        },
    )
    return finding.model_copy(
        update={
            "severity": new_sev,
            "explanation": new_exp,
            "evidence": [*finding.evidence, triage_ev],
        }
    )


def triage_security_findings(
    report: AgentReport,
    pr: PRContext,
    llm: LLM,
    budget: BudgetGuard | None = None,
    cache: LLMCache | None = None,
) -> AgentReport:
    """Triage up to `MAX_TRIAGE` `SEC_sast` findings on the host without touching `SEC_secret`.

    Reads code windows directly from ``pr.head_dir``, redacts secrets before prompting,
    wraps untrusted snippets and paths, never sends PR title/description, and only allows
    downgrading severity (``false_positive -> "info"``).
    """
    sast_candidates = sorted(
        (f for f in report.findings if f.category == "SEC_sast"),
        key=lambda f: (_SEVERITY_ORDER[f.severity], f.location.path, f.location.start_line or 0, f.id),
    )
    selected = sast_candidates[:MAX_TRIAGE]
    selected_ids = {f.id for f in selected}

    if not selected:
        new_metrics = {
            **report.metrics,
            "triage_candidates": 0.0,
            "triage_false_positive": 0.0,
            "triage_true_positive": 0.0,
            "triage_needs_human": 0.0,
            "llm_calls": 0.0,
            "llm_fallback": 0.0,
        }
        return report.model_copy(
            deep=True,
            update={"metrics": dict(sorted(new_metrics.items()))},
        )

    proxy = AccountingLLMProxy(llm)
    active_budget = budget if budget is not None else BudgetGuard(max_tokens=10_000_000, max_seconds=3600.0)
    in_before = active_budget.tokens_in
    out_before = active_budget.tokens_out

    triaged_by_id: dict[str, Finding] = {}
    counts = {"false_positive": 0, "true_positive": 0, "needs_human": 0}
    fallback_used = False

    for finding in selected:
        user_prompt = _build_triage_user_prompt(finding, pr)
        try:
            res = call_json(
                proxy,
                SECURITY_TRIAGE_SYSTEM,
                user_prompt,
                SecurityTriageResponse,
                max_retries=1,
                cache=cache,
                budget=active_budget,
            )
            counts[res.verdict] += 1
            triaged_by_id[finding.id] = _apply_triage_verdict(finding, res, model_name=llm.model)
        except (LLMError, BudgetExceeded, ValidationError) as exc:
            logger.warning("Security triage fallback for %s: %s", finding.id, exc)
            fallback_used = True
            triaged_by_id[finding.id] = finding.model_copy(
                update={"explanation": template_explanation(finding)}
            )

    tokens_in_delta = active_budget.tokens_in - in_before
    tokens_out_delta = active_budget.tokens_out - out_before

    updated_findings: list[Finding] = []
    for f in report.findings:
        if f.id in selected_ids:
            updated_findings.append(triaged_by_id[f.id])
        else:
            updated_findings.append(f.model_copy(deep=True))

    new_metrics = {
        **report.metrics,
        "triage_candidates": float(len(selected)),
        "triage_false_positive": float(counts["false_positive"]),
        "triage_true_positive": float(counts["true_positive"]),
        "triage_needs_human": float(counts["needs_human"]),
        "llm_calls": float(proxy.calls_made),
        "llm_tokens_in": float(tokens_in_delta),
        "llm_tokens_out": float(tokens_out_delta),
        "llm_fallback": 1.0 if fallback_used else 0.0,
    }
    return report.model_copy(
        update={
            "findings": updated_findings,
            "metrics": dict(sorted(new_metrics.items())),
            "tokens_in": report.tokens_in + tokens_in_delta,
            "tokens_out": report.tokens_out + tokens_out_delta,
        }
    )
