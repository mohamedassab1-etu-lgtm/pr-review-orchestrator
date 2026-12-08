"""Pure deterministic Technical-Debt Detector entrypoint (Phase 3a)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from prreview.agents.debt.complexity import (
    MAX_DEBT_FINDINGS,
    UNTESTED_CONFIDENCE,
    analyze_complexity_deltas,
)
from prreview.schemas import AgentReport, Evidence, Finding, Location, PRContext, make_finding_id


def _build_untested_finding(pr: PRContext) -> Finding | None:
    changed_source_files = sorted(
        fd.path for fd in pr.file_details if fd.category == "source" and fd.status in ("A", "M")
    )
    if not changed_source_files:
        return None
    changed_test_files = sorted(fd.path for fd in pr.file_details if fd.category == "test")
    if changed_test_files:
        return None

    location = Location(path=changed_source_files[0])
    evidence = Evidence(
        tool="lizard",
        kind="tests_touched",
        data={
            "changed_source_files": changed_source_files,
            "changed_test_files": [],
            "ratio": 0.0,
        },
    )
    count = len(changed_source_files)
    return Finding(
        id=make_finding_id("DEBT_untested", location, [evidence]),
        agent="debt",
        category="DEBT_untested",
        title=f"{count} source file(s) changed without test file changes",
        severity="low",
        confidence=UNTESTED_CONFIDENCE,
        location=location,
        evidence=[evidence],
        explanation=(
            f"Modified or added {count} source file(s) without touching any test files in this PR "
            "(heuristic signal only; does not measure test coverage)."
        ),
        suggestion="Consider adding or updating unit tests for the modified source behavior.",
        introduced_by_pr=True,
    )


def analyze_debt(pr: PRContext, config_path: Path | None = None) -> AgentReport:
    """Analyse function complexity deltas and tests-touched heuristic without LLM or network calls.

    Args:
        pr: Normalized PR context with base and head directory paths.
        config_path: Reserved optional configuration path (unused in deterministic Phase 3a).

    Returns:
        Deterministic ``AgentReport`` containing ``DEBT_complexity`` and optional ``DEBT_untested``.
    """
    _ = config_path
    untested = _build_untested_finding(pr)
    complexity_cap = MAX_DEBT_FINDINGS - (1 if untested is not None else 0)
    analysis = analyze_complexity_deltas(pr, max_findings=complexity_cap)

    findings = list(analysis.findings)
    if untested is not None:
        findings.append(untested)

    status: Literal["ok", "partial"] = "partial" if analysis.parse_errors > 0 else "ok"
    metrics = {
        "distribution_functions": float(analysis.baseline.distribution_functions),
        "distribution_truncated": 1.0 if analysis.baseline.distribution_truncated else 0.0,
        "files_skipped": float(analysis.files_skipped),
        "functions_analyzed": float(analysis.functions_analyzed),
        "functions_flagged": float(analysis.functions_flagged),
        "max_ccn_after": float(analysis.max_ccn_after),
        "max_delta_ccn": float(analysis.max_delta_ccn),
        "p90": float(analysis.baseline.p90),
        "p95": float(analysis.baseline.p95),
        "parse_errors": float(analysis.parse_errors),
        "truncated": 1.0 if analysis.truncated else 0.0,
    }

    return AgentReport(
        agent="debt",
        status=status,
        findings=findings,
        metrics=dict(sorted(metrics.items())),
        errors=list(analysis.errors),
    )
