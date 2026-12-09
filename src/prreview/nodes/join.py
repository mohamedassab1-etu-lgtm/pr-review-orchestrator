"""Fan-in `join` node aggregating parallel analyst reports and user-facing notices."""

from __future__ import annotations

from collections import Counter
from typing import Any

from prreview.schemas import AgentReport, Plan, PRContext, ReviewState


def _collect_join_notices(
    reports: list[AgentReport],
    plan: Plan,
    pr: PRContext,
) -> list[str]:
    notices: list[str] = []

    for report in reports:
        is_skipped = report.metrics.get("skipped") == 1.0
        if is_skipped:
            reason = plan.skip_reasons.get(report.agent, "skipped by planner")
            notices.append(f"Analyst '{report.agent}' skipped: {reason}")
        elif report.status == "failed":
            detail = "; ".join(report.errors[:2]) or "unexpected error"
            notices.append(
                f"Analyst '{report.agent}' failed ({detail}); review continues with partial results."
            )
        elif report.status == "partial":
            detail = "; ".join(report.errors[:2]) or "incomplete analysis"
            notices.append(f"Analyst '{report.agent}' returned partial results ({detail}).")

    if pr.skipped_files:
        reason_counts = Counter(sf.reason for sf in pr.skipped_files)
        summary = ", ".join(f"{reason}={cnt}" for reason, cnt in sorted(reason_counts.items()))
        notices.append(f"Ingestion skipped {len(pr.skipped_files)} file(s): {summary}.")

        unsupported = sorted(
            sf.path for sf in pr.skipped_files if sf.reason.startswith("unsupported language")
        )
        if unsupported:
            shown = ", ".join(unsupported[:5])
            suffix = "..." if len(unsupported) > 5 else ""
            notices.append(f"Unsupported language files skipped (Python-only MVP): {shown}{suffix}.")

    unsandboxed = any(
        report.metrics.get("skipped") != 1.0
        and report.status != "failed"
        and report.metrics.get("sandboxed") == 0.0
        for report in reports
    )
    if unsandboxed:
        notices.append(
            "NOT SANDBOXED: analysers ran in-process without Docker isolation (SANDBOX_MODE=none)."
        )

    return notices


def join_node(state: ReviewState) -> dict[str, Any]:
    """Aggregate parallel `AgentReport` entries deterministically without re-appending to `reports`."""
    # Design note: `state["reports"]` uses an `operator.add` reducer, so `join_node` must NOT
    # return `{"reports": ...}` or LangGraph will duplicate every report. Store sorted reports
    # in `enriched_reports` and build `analysts` + `notices`.
    raw_reports = list(state.get("reports", []))
    sorted_reports = sorted(raw_reports, key=lambda r: r.agent)
    plan = state.get("plan") or Plan(run=["dependency", "debt", "security"])
    pr = state["pr"]

    analysts: dict[str, str] = {}
    for report in sorted_reports:
        if report.metrics.get("skipped") == 1.0:
            analysts[report.agent] = "skipped"
        else:
            analysts[report.agent] = report.status

    notices = _collect_join_notices(sorted_reports, plan, pr)
    tokens_in = sum(r.tokens_in for r in sorted_reports)
    tokens_out = sum(r.tokens_out for r in sorted_reports)

    return {
        "enriched_reports": sorted_reports,
        "analysts": analysts,
        "notices": notices,
        "llm_calls": 0,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }
