"""Pydantic v2 data contracts and LangGraph state definitions.

All data crossing agent, tool, LLM, and node boundaries uses these typed models
(design invariant 7).
"""

from __future__ import annotations

import hashlib
import json
import operator
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field

Severity = Literal["info", "low", "medium", "high", "critical"]
Category = Literal[
    "AR1_cycle",
    "AR2_layer_violation",
    "AR3_coupling",
    "AR4_blast_radius",
    "AR5_god_module",
    "AR6_bypass",
    "AR7_api_break",
    "AR8_new_infra_dep",
    "DEBT_complexity",
    "DEBT_duplication",
    "DEBT_untested",
    "DEBT_hotspot",
    "SEC_sast",
    "SEC_dependency",
    "SEC_secret",
]
AgentName = Literal["dependency", "debt", "security"]


class Location(BaseModel):
    """Source file location for a finding."""

    path: str
    start_line: int | None = None
    end_line: int | None = None


class Evidence(BaseModel):
    """Machine-checkable fact supporting a finding (design invariant 2)."""

    tool: str  # "semgrep" | "networkx" | "lizard" | "osv" | ...
    kind: str  # "rule_match" | "edge_list" | "metric_delta" | ...
    data: dict[str, Any]  # raw machine-checkable payload (rule id, edges, numbers)


class Finding(BaseModel):
    """Single review finding backed by at least one machine evidence item."""

    id: str  # stable hash of (category, location, key evidence)
    agent: AgentName
    category: Category
    title: str
    severity: Severity
    confidence: float = Field(ge=0, le=1)
    location: Location
    evidence: list[Evidence] = Field(min_length=1)
    explanation: str = ""
    suggestion: str | None = None
    introduced_by_pr: bool = True


class AgentReport(BaseModel):
    """Output produced by one analyst node (supports partial/failed status per invariant 6)."""

    agent: AgentName
    status: Literal["ok", "partial", "failed"]
    findings: list[Finding] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    latency_s: float = 0.0


class Plan(BaseModel):
    """Execution plan choosing which analysts run and per-agent file budgets."""

    run: list[AgentName] = Field(min_length=1)
    skip_reasons: dict[AgentName, str] = Field(default_factory=dict)
    max_files_per_agent: int = Field(default=200, ge=1, le=2000)


class ChangedFile(BaseModel):
    """Metadata for a changed file collected during PR ingestion."""

    path: str
    old_path: str | None = None
    status: Literal["A", "M", "D", "R"]
    category: Literal["source", "test", "config", "docs", "build"] = "source"
    changed_ranges: list[tuple[int, int]] = Field(default_factory=list)


class SkippedFile(BaseModel):
    """File excluded during ingestion filtering along with the skip reason."""

    path: str
    reason: str


class PRContext(BaseModel):
    """Normalized PR inputs and worktree paths produced by ingestion."""

    repo: str
    pr_number: int | None = None
    base_sha: str
    head_sha: str
    base_dir: str
    head_dir: str
    changed_files: list[str]
    languages: dict[str, int]
    title: str = ""  # UNTRUSTED
    description: str = ""  # UNTRUSTED
    file_details: list[ChangedFile] = Field(default_factory=list)
    skipped_files: list[SkippedFile] = Field(default_factory=list)


class FinalReview(BaseModel):
    """Final aggregated review with code-computed score and verdict (invariant 4)."""

    verdict: Literal["approve", "comment", "request_changes", "block"]
    impact_score: int = Field(ge=0, le=100)
    summary: str
    findings: list[Finding]
    analysts: dict[str, str]  # agent -> status
    cost: dict[str, float]  # tokens, usd estimate, seconds
    notices: list[str] = Field(default_factory=list)


class ReviewState(TypedDict, total=False):
    """LangGraph shared workflow state across parallel analyst branches."""

    pr: PRContext
    plan: Plan
    reports: Annotated[list[AgentReport], operator.add]  # reducer for parallel branches
    enriched_reports: list[AgentReport]
    analysts: dict[str, str]
    notices: list[str]
    verified: list[Finding]
    verified_confirmed: int
    verified_downgraded: int
    verified_dropped: int
    loops: int
    llm_calls: int
    tokens_in: int
    tokens_out: int
    final: FinalReview


def _normalize_evidence_item(item: Evidence | Any) -> Any:
    # Design note: use model_dump() in Python mode (not mode="json") so non-JSON types
    # such as `set` stay intact and trigger TypeError in json.dumps rather than
    # serializing in arbitrary iteration order.
    return item.model_dump() if isinstance(item, Evidence) else item


def make_finding_id(
    category: Category,
    location: Location,
    key_evidence: Sequence[Evidence] | Mapping[str, Any],
) -> str:
    """Compute a deterministic finding ID from category, location, and key evidence.

    Args:
        category: Regression or issue category from the closed taxonomy.
        location: Normalized file/line location of the finding.
        key_evidence: Evidence sequence or mapping containing only JSON-serializable values.

    Returns:
        Stable string identifier ``"<category>:<16-hex-sha256>"``.

    Raises:
        TypeError: If ``key_evidence`` contains non-JSON-serializable values (e.g. ``set``).
    """
    evidence_payload: Any
    if isinstance(key_evidence, Mapping):
        evidence_payload = dict(key_evidence)
    else:
        evidence_payload = [_normalize_evidence_item(item) for item in key_evidence]

    payload = {
        "category": category,
        "location": location.model_dump(),
        "evidence": evidence_payload,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"{category}:{digest}"
