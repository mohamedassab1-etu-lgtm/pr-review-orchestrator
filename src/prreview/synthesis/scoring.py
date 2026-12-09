"""Code-owned severity weights, impact score formula, and verdict rules (invariant 4)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from prreview.schemas import Finding, Severity

Verdict = Literal["approve", "comment", "request_changes", "block"]

# Severity weights from docs/PROJECT_SPEC.md section 10 (`info` weighs 0 so downgraded FP drops to 0).
W_SEV: dict[Severity, float] = {
    "info": 0.0,
    "low": 1.0,
    "medium": 3.0,
    "high": 6.0,
    "critical": 10.0,
}

# Category weights calibrated as named constants (to be tuned on DEV only).
W_CAT: dict[str, float] = {
    "AR1_cycle": 1.5,
    "AR2_layer_violation": 1.4,
    "AR6_bypass": 1.4,
    "AR7_api_break": 1.3,
    "AR3_coupling": 1.0,
    "AR4_blast_radius": 1.0,
    "SEC_secret": 1.5,
    "SEC_sast": 1.2,
    "DEBT_complexity": 0.6,
    "DEBT_untested": 0.5,
}
DEFAULT_CAT_WEIGHT = 1.0
IMPACT_K = 15.0

# High severity in these categories forces `request_changes`; `AR4_blast_radius` is intentionally excluded.
REQUEST_CHANGES_HIGH_CATEGORIES = frozenset(
    {
        "AR1_cycle",
        "AR2_layer_violation",
        "AR6_bypass",
        "AR7_api_break",
        "SEC_sast",
    }
)


def finding_risk(finding: Finding) -> float:
    """Compute raw numeric risk contribution for a single finding."""
    return W_SEV[finding.severity] * finding.confidence * W_CAT.get(finding.category, DEFAULT_CAT_WEIGHT)


def score_and_verdict(findings: Sequence[Finding], *, k: float = IMPACT_K) -> tuple[int, Verdict]:
    """Compute bounded impact score `[0, 100]` and PR verdict solely by deterministic code."""
    pr_findings = [f for f in findings if f.introduced_by_pr]
    total = sum(finding_risk(f) for f in pr_findings)
    impact = round(100.0 * (1.0 - math.exp(-total / k))) if total > 0.0 else 0

    crit = any(f.severity == "critical" and f.confidence >= 0.7 for f in pr_findings)
    secret = any(f.category == "SEC_secret" for f in pr_findings)
    req_high = any(
        f.severity == "high" and f.category in REQUEST_CHANGES_HIGH_CATEGORIES for f in pr_findings
    )

    if crit or secret:
        verdict: Verdict = "block"
    elif impact >= 50 or req_high:
        verdict = "request_changes"
    elif impact >= 15:
        verdict = "comment"
    else:
        verdict = "approve"
    return impact, verdict
