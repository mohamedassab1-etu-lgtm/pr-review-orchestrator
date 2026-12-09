"""Deterministic rule-based router (`plan` node) for choosing analysts (Phase 4)."""

from __future__ import annotations

from typing import Any

from prreview.schemas import AgentName, Plan, PRContext, ReviewState

_NON_CODE_CATEGORIES = frozenset({"docs", "config", "build"})


def build_review_plan(pr: PRContext, *, max_files_per_agent: int = 200) -> Plan:
    """Choose which analysts execute based deterministically on kept PR file categories."""
    bounded_files = max(1, min(2000, max_files_per_agent))
    if not pr.file_details:
        reason = "No changed files kept after ingestion filtering; running security only."
        return Plan(
            run=["security"],
            skip_reasons={"dependency": reason, "debt": reason},
            max_files_per_agent=bounded_files,
        )

    if all(fd.category in _NON_CODE_CATEGORIES for fd in pr.file_details):
        reason = "Only docs/config/build files changed; skipping Python graph/complexity analysts."
        return Plan(
            run=["security"],
            skip_reasons={"dependency": reason, "debt": reason},
            max_files_per_agent=bounded_files,
        )

    all_agents: list[AgentName] = ["dependency", "debt", "security"]
    return Plan(run=all_agents, skip_reasons={}, max_files_per_agent=bounded_files)


def plan_node(state: ReviewState, *, max_files_per_agent: int = 200) -> dict[str, Any]:
    """LangGraph `plan` node producing a validated `Plan` without calling any LLM."""
    pr = state["pr"]
    plan = build_review_plan(pr, max_files_per_agent=max_files_per_agent)
    return {"plan": plan}
