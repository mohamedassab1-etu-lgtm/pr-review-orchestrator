"""Deterministic Markdown report renderer reading only structured evidence and findings."""

from __future__ import annotations

from collections.abc import Sequence

from prreview.llm_steps.sanitize import redact_secrets
from prreview.schemas import Evidence, FinalReview, Finding, PRContext


def _escape_cell(text: str) -> str:
    return redact_secrets(text).replace("|", "\\|").replace("\n", " ").strip()


def format_evidence_line(finding: Finding) -> str:
    """Render a compact one-line evidence summary directly from structured evidence payloads."""
    if not finding.evidence:
        return "none"
    ev: Evidence = finding.evidence[0]
    data = ev.data
    cat = finding.category

    if cat == "AR1_cycle":
        path = data.get("cycle_path") or data.get("cycle_nodes") or []
        return _escape_cell("cycle: " + " -> ".join(str(x) for x in path[:5]))
    if cat in ("AR2_layer_violation", "AR6_bypass"):
        edge = data.get("edge") or []
        layers = data.get("layers") or []
        edge_txt = " -> ".join(str(x) for x in edge[:2])
        layer_txt = " -> ".join(str(x) for x in layers[:2])
        return _escape_cell(f"{edge_txt} ({layer_txt})")
    if cat == "AR3_coupling":
        return _escape_cell(
            f"fan_in+{data.get('fan_in_delta', 0)}, fan_out+{data.get('fan_out_delta', 0)}, "
            f"dI={data.get('instability_delta', 0)}"
        )
    if cat == "AR4_blast_radius":
        return _escape_cell(
            f"{data.get('dependents_count', 0)}/{data.get('total_modules', 0)} modules "
            f"(ratio={data.get('blast_ratio', 0)})"
        )
    if cat == "DEBT_complexity":
        return _escape_cell(
            f"{data.get('function', '?')} ccn={data.get('ccn_before')}->{data.get('ccn_after')} "
            f"(+{data.get('delta_ccn', 0)})"
        )
    if cat == "DEBT_untested":
        srcs = data.get("changed_source_files") or []
        return _escape_cell(f"{len(srcs)} source file(s), 0 test files")
    if cat == "SEC_sast":
        return _escape_cell(
            f"rule={data.get('rule_id', '?')} {data.get('cwe', '')} "
            f"lines={data.get('start_line')}-{data.get('end_line')}"
        )
    if cat == "SEC_secret":
        return _escape_cell(
            f"pattern={data.get('pattern', '?')} redacted={data.get('redacted', '****')} "
            f"sha256={data.get('sha256_prefix', '')}"
        )
    return _escape_cell(f"{ev.tool}:{ev.kind}")


def render_markdown(
    final: FinalReview,
    pr: PRContext,
    *,
    before_merging: Sequence[str] | None = None,
) -> str:
    """Render a deterministic Markdown PR review report without raw snippets or secrets."""
    verdict_title = final.verdict.upper().replace("_", " ")
    lines: list[str] = [
        f"# PR Review: {verdict_title} (Impact {final.impact_score}/100)",
        "",
        f"- **Repository:** `{pr.repo}`",
        f"- **Range:** `{pr.base_sha[:12]}..{pr.head_sha[:12]}`",
        f"- **Findings:** {len(final.findings)}",
        "",
        "## Summary",
        redact_secrets(final.summary),
        "",
    ]

    if final.findings:
        lines.extend(
            [
                "## Findings",
                "| # | Severity | Type | ID | Location | Evidence |",
                "|---|----------|------|----|----------|----------|",
            ]
        )
        for rank, f in enumerate(final.findings, start=1):
            loc = f"{f.location.path}:{f.location.start_line}" if f.location.start_line else f.location.path
            ev_line = format_evidence_line(f)
            lines.append(
                f"| {rank} | {f.severity} | {f.category} | `{f.id}` | `{_escape_cell(loc)}` | {ev_line} |"
            )
        lines.append("")
    else:
        lines.extend(["## Findings", "No findings detected.", ""])

    actions = list(before_merging or [])
    if not actions and final.findings:
        actions = [
            f"Review `{f.id}` ({f.category}, {f.severity}) at `{f.location.path}`."
            for f in final.findings[:5]
            if f.severity in ("critical", "high", "medium")
        ]
    lines.append("## Before Merging")
    if actions:
        for item in actions:
            lines.append(f"- {redact_secrets(item)}")
    else:
        lines.append("- No blocking actions required.")
    lines.append("")

    if final.notices:
        lines.append("## Notices")
        for notice in final.notices:
            lines.append(f"- {redact_secrets(notice)}")
        lines.append("")

    analyst_summary = ", ".join(f"{k}={v}" for k, v in sorted(final.analysts.items())) or "none"
    cost = final.cost
    lines.extend(
        [
            "## Run Metadata",
            (
                f"Analysts: `{analyst_summary}` | "
                f"Tokens: {int(cost.get('tokens_in', 0))} in / {int(cost.get('tokens_out', 0))} out | "
                f"LLM calls: {int(cost.get('llm_calls', 0))} | "
                f"Elapsed: {cost.get('seconds', 0.0):.2f}s | "
                f"Cost USD: ${cost.get('usd', 0.0):.4f}"
            ),
            "",
        ]
    )
    return "\n".join(lines)
