"""Placeholder pass-through `verify` node (Phase 4; reflection loop added Dec 10)."""

from __future__ import annotations

from typing import Any

from prreview.schemas import Finding, ReviewState


def verify_node(state: ReviewState) -> dict[str, Any]:
    """Flatten enriched analyst findings into `verified` (pass-through until Phase 5 Verifier)."""
    reports = state.get("enriched_reports") or state.get("reports") or []
    verified: list[Finding] = []
    for report in sorted(reports, key=lambda r: r.agent):
        verified.extend(f.model_copy(deep=True) for f in report.findings)
    return {
        "verified": verified,
        "loops": int(state.get("loops", 0)),
    }
