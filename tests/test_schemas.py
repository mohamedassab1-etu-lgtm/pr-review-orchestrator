"""Unit tests for Pydantic v2 contracts and deterministic finding IDs."""

import operator
from typing import Annotated, get_args, get_type_hints

import pytest
from pydantic import ValidationError

from prreview.schemas import (
    AgentReport,
    ChangedFile,
    Evidence,
    FinalReview,
    Finding,
    Location,
    Plan,
    PRContext,
    ReviewState,
    SkippedFile,
    make_finding_id,
)


def _sample_evidence() -> Evidence:
    return Evidence(
        tool="networkx",
        kind="edge_list",
        data={"edges": [["myapp.db", "myapp.api"]], "meta": {"layer_from": 3, "layer_to": 0}},
    )


def _sample_finding() -> Finding:
    loc = Location(path="src/myapp/db/repo.py", start_line=10, end_line=12)
    ev = _sample_evidence()
    return Finding(
        id=make_finding_id("AR2_layer_violation", loc, [ev]),
        agent="dependency",
        category="AR2_layer_violation",
        title="Infrastructure imports interface layer",
        severity="high",
        confidence=0.95,
        location=loc,
        evidence=[ev],
    )


def test_finding_without_evidence_rejected() -> None:
    loc = Location(path="src/myapp/db/repo.py", start_line=1)
    with pytest.raises(ValidationError):
        Finding(
            id="f1",
            agent="dependency",
            category="AR1_cycle",
            title="Cycle detected",
            severity="high",
            confidence=0.9,
            location=loc,
            evidence=[],
        )


def test_finding_missing_evidence_field_rejected() -> None:
    loc = Location(path="src/myapp/db/repo.py", start_line=1)
    with pytest.raises(ValidationError):
        Finding.model_validate(
            {
                "id": "f1",
                "agent": "dependency",
                "category": "AR1_cycle",
                "title": "Cycle detected",
                "severity": "high",
                "confidence": 0.9,
                "location": loc.model_dump(),
            }
        )


@pytest.mark.parametrize("bad_category", ["AR9_unknown", "OTHER", ""])
def test_finding_invalid_category_rejected(bad_category: str) -> None:
    loc = Location(path="src/myapp/a.py")
    with pytest.raises(ValidationError):
        Finding(
            id="f1",
            agent="dependency",
            category=bad_category,  # type: ignore[arg-type]
            title="Invalid",
            severity="low",
            confidence=0.5,
            location=loc,
            evidence=[_sample_evidence()],
        )


@pytest.mark.parametrize("bad_confidence", [-0.01, 1.01, 2.0])
def test_finding_confidence_out_of_bounds_rejected(bad_confidence: float) -> None:
    loc = Location(path="src/myapp/a.py")
    with pytest.raises(ValidationError):
        Finding(
            id="f1",
            agent="dependency",
            category="AR3_coupling",
            title="Coupling increase",
            severity="medium",
            confidence=bad_confidence,
            location=loc,
            evidence=[_sample_evidence()],
        )


def test_finding_id_deterministic_and_dict_order_independent() -> None:
    loc = Location(path="src/myapp/services/orders.py", start_line=4, end_line=9)
    ev1 = Evidence(
        tool="networkx",
        kind="edge_list",
        data={"z": 1, "a": {"second": 2, "first": 1}, "edges": [["a", "b"], ["b", "a"]]},
    )
    ev2 = Evidence(
        tool="networkx",
        kind="edge_list",
        data={"a": {"first": 1, "second": 2}, "edges": [["a", "b"], ["b", "a"]], "z": 1},
    )

    id1 = make_finding_id("AR1_cycle", loc, [ev1])
    id2 = make_finding_id("AR1_cycle", loc, [ev2])
    assert id1 == id2
    assert id1.startswith("AR1_cycle:")

    other_loc = Location(path="src/myapp/services/orders.py", start_line=5, end_line=9)
    assert make_finding_id("AR1_cycle", other_loc, [ev1]) != id1
    assert make_finding_id("AR6_bypass", loc, [ev1]) != id1


def test_finding_id_tuple_and_list_match() -> None:
    loc = Location(path="src/myapp/api/routes.py", start_line=12)
    ev_tuple = Evidence(tool="networkx", kind="cycle", data={"cycle": ("a", "b", "a")})
    ev_list = Evidence(tool="networkx", kind="cycle", data={"cycle": ["a", "b", "a"]})

    assert make_finding_id("AR1_cycle", loc, [ev_tuple]) == make_finding_id("AR1_cycle", loc, [ev_list])


def test_finding_id_rejects_set_with_type_error() -> None:
    loc = Location(path="src/myapp/api/routes.py", start_line=12)
    ev_set = Evidence(tool="networkx", kind="nodes", data={"nodes": {"a", "b"}})

    with pytest.raises(TypeError):
        make_finding_id("AR3_coupling", loc, [ev_set])


def test_changed_file_invalid_status_or_category_rejected() -> None:
    with pytest.raises(ValidationError):
        ChangedFile(path="src/a.py", status="X")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        ChangedFile(path="src/a.py", status="M", category="other")  # type: ignore[arg-type]


def test_pr_context_core_and_optional_fields() -> None:
    core = PRContext(
        repo="/tmp/repo",
        base_sha="abc123",
        head_sha="def456",
        base_dir="/tmp/work/base",
        head_dir="/tmp/work/head",
        changed_files=["src/myapp/api/routes.py"],
        languages={"python": 1},
    )
    assert core.file_details == []
    assert core.skipped_files == []

    full = PRContext(
        repo="/tmp/repo",
        pr_number=7,
        base_sha="abc123",
        head_sha="def456",
        base_dir="/tmp/work/base",
        head_dir="/tmp/work/head",
        changed_files=["src/myapp/api/routes.py"],
        languages={"python": 1},
        title="Refactor routes",
        description="Moves endpoint helper",
        file_details=[
            ChangedFile(
                path="src/myapp/api/routes.py",
                old_path="src/myapp/api/old_routes.py",
                status="R",
                category="source",
                changed_ranges=[(10, 25)],
            )
        ],
        skipped_files=[SkippedFile(path="vendor/lib.py", reason="vendored")],
    )
    assert full.file_details[0].status == "R"
    assert full.skipped_files[0].reason == "vendored"


def test_final_review_agent_report_plan_and_state_validate() -> None:
    finding = _sample_finding()
    report = AgentReport(agent="dependency", status="ok", findings=[finding], metrics={"edges_added": 1.0})
    plan = Plan(run=["dependency", "debt", "security"])
    review = FinalReview(
        verdict="request_changes",
        impact_score=62,
        summary="One architectural layer violation introduced.",
        findings=[finding],
        analysts={"dependency": "ok", "debt": "ok", "security": "ok"},
        cost={"tokens_in": 120.0, "tokens_out": 45.0, "seconds": 1.2},
    )
    assert review.verdict == "request_changes"
    assert report.findings[0].id == finding.id
    assert plan.max_files_per_agent == 200

    with pytest.raises(ValidationError):
        FinalReview(
            verdict="request_changes",
            impact_score=101,
            summary="Invalid score",
            findings=[],
            analysts={},
            cost={},
        )

    with pytest.raises(ValidationError):
        Plan(run=[])

    hints = get_type_hints(ReviewState, include_extras=True)
    assert Annotated[list[AgentReport], operator.add] == hints["reports"]
    assert operator.add in get_args(hints["reports"])
