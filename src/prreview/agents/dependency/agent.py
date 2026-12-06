"""Pure deterministic Dependency Analyst entrypoint (Phase 2)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from prreview.agents.dependency.layers import (
    ArchitectureConfig,
    detect_dependency_regressions,
    load_architecture_config,
)
from prreview.agents.dependency.metrics import build_graph, delta, rename_map_from_pr
from prreview.agents.dependency.resolve import build_module_index
from prreview.schemas import AgentReport, PRContext


def analyze_dependencies(pr: PRContext, config_path: Path | None = None) -> AgentReport:
    """Analyse base-vs-head module dependency graph deltas without LLM or network calls.

    Args:
        pr: Normalized PR context with base and head directory paths.
        config_path: Optional explicit `architecture.yaml` path; otherwise defaults to
            `<base_dir>/architecture.yaml` (never `head_dir`).

    Returns:
        Deterministic ``AgentReport`` with AR1/AR2/AR3/AR4/AR6 findings and graph metrics.
    """
    base_dir = Path(pr.base_dir)
    head_dir = Path(pr.head_dir)

    degraded_mode = False
    if config_path is not None:
        config = load_architecture_config(config_path)
    else:
        default_cfg = base_dir / "architecture.yaml"
        if default_cfg.is_file():
            config = load_architecture_config(default_cfg)
        else:
            config = ArchitectureConfig()
            degraded_mode = True

    roots = config.source_roots or None
    base_index = build_module_index(base_dir, roots)
    head_index = build_module_index(head_dir, roots)

    g_base, base_stats = build_graph(base_dir, base_index)
    g_head, head_stats = build_graph(head_dir, head_index)

    rename_map = rename_map_from_pr(pr, base_index, head_index)
    graph_delta = delta(g_base, g_head, rename_map=rename_map)

    changed_modules = sorted(
        {head_index.relpath_to_module[p] for p in pr.changed_files if p in head_index.relpath_to_module}
    )

    findings, max_blast_ratio = detect_dependency_regressions(
        graph_delta,
        g_head,
        head_index,
        changed_modules,
        config,
        degraded_mode=degraded_mode,
    )

    errors = sorted(set(base_stats.errors) | set(head_stats.errors))
    total_parse_errors = base_stats.parse_errors + head_stats.parse_errors
    status: Literal["ok", "partial"] = "partial" if total_parse_errors > 0 else "ok"

    new_layer_violations = sum(1 for f in findings if f.category in ("AR2_layer_violation", "AR6_bypass"))

    metrics = {
        "edges_added": float(len(graph_delta.added)),
        "edges_removed": float(len(graph_delta.removed)),
        "cycles_added": float(len(findings_for_cycles := [f for f in findings if f.category == "AR1_cycle"])),
        "new_layer_violations": float(new_layer_violations),
        "max_blast_ratio": round(max_blast_ratio, 6),
        "unresolved_imports": float(head_stats.unresolved_imports),
        "unresolved_dynamic_imports": float(head_stats.unresolved_dynamic_imports),
        "modules_base": float(g_base.number_of_nodes()),
        "modules_head": float(g_head.number_of_nodes()),
        "parse_errors": float(total_parse_errors),
        "files_skipped": float(head_index.files_skipped),
        "degraded_mode": 1.0 if degraded_mode else 0.0,
    }
    _ = findings_for_cycles

    return AgentReport(
        agent="dependency",
        status=status,
        findings=findings,
        metrics=dict(sorted(metrics.items())),
        errors=errors,
    )
