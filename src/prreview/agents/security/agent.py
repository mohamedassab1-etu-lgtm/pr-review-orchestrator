"""Pure deterministic Security Reviewer entrypoint (Phase 3a)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from prreview.agents.security.secrets import scan_added_secrets
from prreview.agents.security.semgrep_runner import SEMGREP_TIMEOUT_S, run_semgrep_double_scan
from prreview.schemas import AgentReport, Finding, PRContext

MAX_SECURITY_FINDINGS = 30

_SEV_RANK = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


def _sort_key(finding: Finding) -> tuple[int, str, int, str]:
    return (
        _SEV_RANK[finding.severity],
        finding.location.path,
        finding.location.start_line or 0,
        finding.id,
    )


def analyze_security(
    pr: PRContext,
    config_path: Path | None = None,
    *,
    timeout_s: int = SEMGREP_TIMEOUT_S,
    rules_path: Path | None = None,
    semgrep_bin: Path | None = None,
) -> AgentReport:
    """Run offline Semgrep double-scan + added-lines secret detection without LLM or network calls.

    Args:
        pr: Normalized PR context with base and head directory paths.
        config_path: Reserved optional configuration path (unused in deterministic Phase 3a).
        timeout_s: Optional override for Semgrep per-tree timeout in seconds.
        rules_path: Optional override for the vendored Semgrep rules directory.
        semgrep_bin: Optional override for the `semgrep` binary path.

    Returns:
        Deterministic ``AgentReport`` with ``SEC_sast`` and redacted ``SEC_secret`` findings.
    """
    _ = config_path
    sast_res = run_semgrep_double_scan(
        pr,
        timeout_s=timeout_s,
        rules_path=rules_path,
        semgrep_bin=semgrep_bin,
    )
    secrets_res = scan_added_secrets(pr)

    combined = sorted([*sast_res.findings, *secrets_res.findings], key=_sort_key)
    truncated = len(combined) > MAX_SECURITY_FINDINGS
    kept = combined[:MAX_SECURITY_FINDINGS]

    errors = sorted(set(sast_res.errors) | set(secrets_res.errors))
    is_partial = (not sast_res.semgrep_available) or sast_res.scan_errors > 0 or sast_res.semgrep_skipped > 0
    status: Literal["ok", "partial"] = "partial" if is_partial else "ok"

    metrics = {
        "files_scanned": float(secrets_res.files_scanned),
        "new_sast_findings": float(len(sast_res.findings)),
        "new_secrets": float(len(secrets_res.findings)),
        "rules_loaded": float(sast_res.rules_loaded),
        "scan_errors": float(len(errors)),
        "semgrep_available": 1.0 if sast_res.semgrep_available else 0.0,
        "semgrep_findings_base": float(sast_res.semgrep_findings_base),
        "semgrep_findings_head": float(sast_res.semgrep_findings_head),
        "semgrep_skipped": float(sast_res.semgrep_skipped),
        "truncated": 1.0 if truncated else 0.0,
    }

    return AgentReport(
        agent="security",
        status=status,
        findings=kept,
        metrics=dict(sorted(metrics.items())),
        errors=errors,
    )
