"""Host-side `verify` node delegating independent re-checks to the sandbox Verifier (Phase 5a)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from prreview.config import Settings, load_settings
from prreview.sandbox import SandboxError, run_verify_sandboxed
from prreview.schemas import Evidence, Finding, PRContext, ReviewState, Severity
from prreview.synthesis.scoring import finding_risk
from prreview.verifier import MAX_VERIFY_FINDINGS, VERIFIABLE_CATEGORIES, VerifyReport

logger = logging.getLogger(__name__)

VerifyRunner = Callable[[PRContext, Sequence[Finding], Path | None, Settings], VerifyReport]

_SEVERITY_DOWNGRADE: dict[Severity, Severity] = {
    "critical": "high",
    "high": "medium",
    "medium": "low",
    "low": "info",
    "info": "info",
}

_SEVERITY_RANK: dict[Severity, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


def _default_verify_runner(
    pr: PRContext,
    findings: Sequence[Finding],
    config_path: Path | None,
    settings: Settings,
) -> VerifyReport:
    return run_verify_sandboxed(pr, findings, config_path=config_path, settings=settings)


def select_verify_candidates(findings: Sequence[Finding]) -> list[Finding]:
    """Select up to `MAX_VERIFY_FINDINGS` highest-risk findings from verifiable categories."""
    verifiable = [f for f in findings if f.category in VERIFIABLE_CATEGORIES]
    verifiable.sort(
        key=lambda f: (
            -finding_risk(f),
            _SEVERITY_RANK[f.severity],
            f.category,
            f.location.path,
            f.location.start_line or 0,
            f.id,
        )
    )
    return verifiable[:MAX_VERIFY_FINDINGS]


def apply_verify_policy(
    findings: Sequence[Finding],
    report: VerifyReport,
) -> tuple[list[Finding], int, int, int, list[str]]:
    """Apply code-owned verification policy: confirmed=keep, inconclusive=downgrade, contradicted=drop."""
    checks_by_id = {c.finding_id: c for c in report.checks}
    verified: list[Finding] = []
    confirmed = 0
    downgraded = 0
    dropped_ids: list[str] = []

    for f in findings:
        check = checks_by_id.get(f.id)
        if check is None or check.status == "not_applicable":
            verified.append(f.model_copy(deep=True))
            continue

        prev_sev = f.severity
        ev = Evidence(
            tool="verifier",
            kind="recheck",
            data={
                "status": check.status,
                "tool": check.tool,
                "previous_severity": prev_sev,
                "detail": check.detail,
            },
        )
        if check.status == "contradicted":
            dropped_ids.append(f.id)
            continue

        new_sev = _SEVERITY_DOWNGRADE[prev_sev] if check.status == "inconclusive" else prev_sev
        if check.status == "confirmed":
            confirmed += 1
        elif check.status == "inconclusive" and new_sev != prev_sev:
            downgraded += 1

        verified.append(
            f.model_copy(
                update={
                    "severity": new_sev,
                    "evidence": [*f.evidence, ev],
                }
            )
        )

    return verified, confirmed, downgraded, len(dropped_ids), dropped_ids


def verify_node(
    state: ReviewState,
    *,
    verify_enabled: bool = True,
    verify_runner: VerifyRunner | None = None,
    config_path: Path | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Run independent sandbox verification on top candidates and enforce policy in code."""
    reports = state.get("enriched_reports") or state.get("reports") or []
    all_findings: list[Finding] = []
    for report in sorted(reports, key=lambda r: r.agent):
        all_findings.extend(f.model_copy(deep=True) for f in report.findings)

    notices = list(state.get("notices", []))
    loops = int(state.get("loops", 0))

    if not verify_enabled or not all_findings:
        return {
            "verified": all_findings,
            "verified_confirmed": 0,
            "verified_downgraded": 0,
            "verified_dropped": 0,
            "notices": notices,
            "loops": loops,
        }

    candidates = select_verify_candidates(all_findings)
    if not candidates:
        return {
            "verified": all_findings,
            "verified_confirmed": 0,
            "verified_downgraded": 0,
            "verified_dropped": 0,
            "notices": notices,
            "loops": loops,
        }

    cfg = settings or load_settings()
    runner = verify_runner or _default_verify_runner
    pr = state["pr"]
    try:
        verify_report = runner(pr, candidates, config_path, cfg)
    except (SandboxError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("Verifier failed; leaving findings unchanged: %s", exc)
        notices.append(f"Verifier unavailable ({exc}); findings left unchanged.")
        return {
            "verified": all_findings,
            "verified_confirmed": 0,
            "verified_downgraded": 0,
            "verified_dropped": 0,
            "notices": notices,
            "loops": loops,
        }

    verified, confirmed, downgraded, dropped, dropped_ids = apply_verify_policy(all_findings, verify_report)
    if dropped_ids:
        notices.append(f"Verifier dropped {len(dropped_ids)} finding(s): {', '.join(dropped_ids)}")
    notices.append(
        f"Verifier checked {len(candidates)} finding(s): "
        f"{confirmed} confirmed, {downgraded} downgraded, {dropped} dropped."
    )
    if verify_report.errors:
        notices.append(f"Verifier noted {len(verify_report.errors)} warning(s): {verify_report.errors[0]}")

    return {
        "verified": verified,
        "verified_confirmed": confirmed,
        "verified_downgraded": downgraded,
        "verified_dropped": dropped,
        "notices": notices,
        "loops": loops,
    }
