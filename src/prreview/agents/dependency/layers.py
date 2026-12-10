"""Architecture config loading and deterministic AR1/AR2/AR3/AR4/AR6 detectors."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import networkx as nx
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from prreview.agents.dependency.metrics import GraphDelta, blast_radius, instability
from prreview.agents.dependency.resolve import ModuleIndex
from prreview.schemas import Evidence, Finding, Location, Severity, make_finding_id

MIN_EDGES_FOR_INSTABILITY_SHIFT = 3
HIGH_BLAST_RATIO = 0.6
MIN_MODULES_FOR_AR4_PERCENTILE = 5
AR4_BASE_QUANTILE = 0.90

CONFIDENCE_DEFAULT = 0.95
CONFIDENCE_HEURISTIC = 0.85
CONFIDENCE_LAZY = 0.70
CONFIDENCE_PKG_INIT_CYCLE = 0.70

SEVERITY_AR1_CROSS: Severity = "high"
SEVERITY_AR1_LOCAL: Severity = "medium"
SEVERITY_AR2: Severity = "high"
SEVERITY_AR6: Severity = "high"
SEVERITY_AR3: Severity = "medium"
SEVERITY_AR4_MEDIUM: Severity = "medium"
SEVERITY_AR4_HIGH: Severity = "high"


class LayerSpec(BaseModel):
    """Named architectural layer and its module prefixes (ordered top to bottom)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    modules: list[str]


class ForbiddenRule(BaseModel):
    """Explicit forbidden edge rule beyond standard top-down layering."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source: str | list[str] = Field(alias="from")
    to: str | list[str]
    reason: str = ""


class ThresholdsConfig(BaseModel):
    """Numeric thresholds for coupling and blast-radius regression rules."""

    model_config = ConfigDict(extra="forbid")

    max_new_fanout: int = Field(default=8, gt=0)
    max_new_fanin: int = Field(default=10, gt=0)
    max_blast_radius_ratio: float = Field(default=0.30, gt=0.0, le=1.0)
    instability_shift: float = Field(default=0.25, gt=0.0, le=1.0)


class ArchitectureConfig(BaseModel):
    """Validated contents of a repository's `architecture.yaml`."""

    model_config = ConfigDict(extra="forbid")

    source_roots: list[str] = Field(default_factory=list)
    layers: list[LayerSpec] = Field(default_factory=list)
    forbidden: list[ForbiddenRule] = Field(default_factory=list)
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)


def load_architecture_config(path: Path) -> ArchitectureConfig:
    """Load and strictly validate `architecture.yaml` using `yaml.safe_load`."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Cannot read architecture config {path}: {exc}") from exc

    try:
        loaded = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {path}: {exc}") from exc

    if loaded is None:
        return ArchitectureConfig()
    if not isinstance(loaded, dict):
        raise ValueError(f"Architecture config {path} must be a YAML mapping")

    try:
        return ArchitectureConfig.model_validate(loaded)
    except ValidationError as exc:
        raise ValueError(f"Invalid architecture config {path}: {exc}") from exc


def _matches_prefix(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


def _matches_pattern(module: str, pattern: str | list[str]) -> bool:
    patterns = [pattern] if isinstance(pattern, str) else pattern
    for pat in patterns:
        if pat == "*" or _matches_prefix(module, pat):
            return True
    return False


def layer_index(module: str, layers: Sequence[LayerSpec]) -> tuple[int, str] | None:
    """Return `(index, layer_name)` for the longest matching module prefix, or `None`."""
    best: tuple[int, int, str] | None = None  # (prefix_len, layer_idx, layer_name)
    for idx, layer in enumerate(layers):
        for prefix in layer.modules:
            if _matches_prefix(module, prefix):
                cand = (len(prefix), idx, layer.name)
                if best is None or cand[0] > best[0]:
                    best = cand
    if best is None:
        return None
    return best[1], best[2]


def _parent_package(module: str) -> str:
    return module.rsplit(".", 1)[0] if "." in module else module


def _is_package_init_cycle(cycle_nodes: frozenset[str]) -> bool:
    for pkg in cycle_nodes:
        if all(node == pkg or node.startswith(pkg + ".") for node in cycle_nodes):
            return True
    return False


def _detect_cycles(
    graph_delta: GraphDelta,
    g_head: nx.DiGraph,
    head_index: ModuleIndex,
    layers: Sequence[LayerSpec],
) -> list[Finding]:
    grouped: dict[tuple[str, ...], list[Any]] = defaultdict(list)
    for cw in graph_delta.new_cycles:
        grouped[tuple(sorted(cw.nodes))].append(cw)

    findings: list[Finding] = []
    for node_key in sorted(grouped.keys()):
        witnesses = sorted(grouped[node_key], key=lambda w: (w.edge[0], w.edge[1], w.cycle_path))
        added_edges = sorted({w.edge for w in witnesses})
        first_u, first_v = added_edges[0]
        witness_path = list(witnesses[0].cycle_path)
        has_lazy = any(w.has_lazy_edge for w in witnesses)
        cycle_nodes = frozenset(node_key)
        is_pkg_init = _is_package_init_cycle(cycle_nodes)

        packages = {_parent_package(m) for m in cycle_nodes}
        layer_ids = {li[0] for m in cycle_nodes if (li := layer_index(m, layers)) is not None}
        crosses = len(packages) > 1 or len(layer_ids) > 1

        if is_pkg_init:
            severity: Severity = SEVERITY_AR1_LOCAL
        else:
            severity = SEVERITY_AR1_CROSS if crosses else SEVERITY_AR1_LOCAL

        confidence = CONFIDENCE_DEFAULT
        if is_pkg_init:
            confidence = min(confidence, CONFIDENCE_PKG_INIT_CYCLE)
        if has_lazy:
            confidence = min(confidence, CONFIDENCE_LAZY)

        line = int(g_head[first_u][first_v].get("line", 1))
        rel_path = head_index.module_to_relpath[first_u]
        loc = Location(path=rel_path, start_line=line, end_line=line)

        ev_data: dict[str, Any] = {
            "added_edges": [[u, v] for u, v in added_edges],
            "cycle_nodes": list(node_key),
            "cycle_path": witness_path,
        }
        if is_pkg_init:
            ev_data["package_init_cycle"] = True
        if has_lazy:
            ev_data["has_lazy_edge"] = True

        evidence = [Evidence(tool="networkx", kind="cycle", data=ev_data)]
        id_ev = [Evidence(tool="networkx", kind="cycle", data={"cycle_nodes": list(node_key)})]
        findings.append(
            Finding(
                id=make_finding_id("AR1_cycle", loc, id_ev),
                agent="dependency",
                category="AR1_cycle",
                title=f"New dependency cycle involving {first_u} -> {first_v}",
                severity=severity,
                confidence=confidence,
                location=loc,
                evidence=evidence,
            )
        )
    return findings


def _detect_layer_and_bypass(
    graph_delta: GraphDelta,
    g_head: nx.DiGraph,
    head_index: ModuleIndex,
    config: ArchitectureConfig,
) -> list[Finding]:
    findings: list[Finding] = []
    for u, v in sorted(graph_delta.added):
        line = int(g_head[u][v].get("line", 1))
        rel_path = head_index.module_to_relpath[u]
        loc = Location(path=rel_path, start_line=line, end_line=line)

        lu = layer_index(u, config.layers)
        lv = layer_index(v, config.layers)

        forbidden_reasons: list[str] = []
        for rule in config.forbidden:
            # Source already matching `to` prefix (e.g. legacy -> legacy) is never a violation.
            if _matches_pattern(u, rule.to):
                continue
            if _matches_pattern(u, rule.source) and _matches_pattern(v, rule.to):
                forbidden_reasons.append(rule.reason or "forbidden dependency")

        is_upward = lu is not None and lv is not None and lu[0] > lv[0]
        if is_upward or forbidden_reasons:
            ev_data: dict[str, Any] = {"edge": [u, v]}
            if lu is not None and lv is not None:
                ev_data["layers"] = [lu[1], lv[1]]
            if forbidden_reasons:
                ev_data["forbidden_reasons"] = sorted(set(forbidden_reasons))
            ev = [Evidence(tool="networkx", kind="layer_violation", data=ev_data)]
            findings.append(
                Finding(
                    id=make_finding_id("AR2_layer_violation", loc, ev),
                    agent="dependency",
                    category="AR2_layer_violation",
                    title=f"Layer or forbidden dependency violation: {u} -> {v}",
                    severity=SEVERITY_AR2,
                    confidence=CONFIDENCE_DEFAULT,
                    location=loc,
                    evidence=ev,
                )
            )
            continue

        if lu is not None and lv is not None and (lv[0] - lu[0]) >= 2:
            gap = lv[0] - lu[0]
            skipped_layers = [layer.name for layer in config.layers[lu[0] + 1 : lv[0]]]
            ev = [
                Evidence(
                    tool="networkx",
                    kind="layer_bypass",
                    data={
                        "edge": [u, v],
                        "layers": [lu[1], lv[1]],
                        "layer_gap": gap,
                        "skipped_layers": skipped_layers,
                    },
                )
            ]
            findings.append(
                Finding(
                    id=make_finding_id("AR6_bypass", loc, ev),
                    agent="dependency",
                    category="AR6_bypass",
                    title=f"Cross-boundary layer bypass: {u} -> {v}",
                    severity=SEVERITY_AR6,
                    confidence=CONFIDENCE_DEFAULT,
                    location=loc,
                    evidence=ev,
                )
            )
    return findings


def _detect_coupling(
    graph_delta: GraphDelta,
    g_head: nx.DiGraph,
    head_index: ModuleIndex,
    thresholds: ThresholdsConfig,
) -> list[Finding]:
    touched_modules: set[str] = set()
    for u, v in graph_delta.added:
        touched_modules.add(u)
        touched_modules.add(v)
    for u, v in graph_delta.removed:
        touched_modules.add(u)
        touched_modules.add(v)

    findings: list[Finding] = []
    for mod in sorted(touched_modules):
        if mod not in head_index.module_to_relpath or not g_head.has_node(mod):
            continue

        new_fanout = sum(1 for u, _v in graph_delta.added if u == mod)
        new_fanin = sum(1 for _u, v in graph_delta.added if v == mod)
        changed_edges = sum(1 for u, v in graph_delta.added if u == mod or v == mod) + sum(
            1 for u, v in graph_delta.removed if u == mod or v == mod
        )

        i_head = instability(g_head, mod)
        in_base = graph_delta.relabeled_base.has_node(mod)
        i_base = instability(graph_delta.relabeled_base, mod) if in_base else None
        i_delta = (
            abs(i_head - i_base)
            if (in_base and i_base is not None and changed_edges >= MIN_EDGES_FOR_INSTABILITY_SHIFT)
            else 0.0
        )

        reasons: list[str] = []
        if new_fanout > thresholds.max_new_fanout:
            reasons.append("max_new_fanout")
        if new_fanin > thresholds.max_new_fanin:
            reasons.append("max_new_fanin")
        if i_delta > thresholds.instability_shift:
            reasons.append("instability_shift")

        if not reasons:
            continue

        loc = Location(path=head_index.module_to_relpath[mod])
        ev = [
            Evidence(
                tool="networkx",
                kind="metric_delta",
                data={
                    "module": mod,
                    "reasons": sorted(reasons),
                    "new_fanout": new_fanout,
                    "new_fanin": new_fanin,
                    "edges_changed": changed_edges,
                    "instability_head": round(i_head, 4),
                    "instability_delta": round(i_delta, 4),
                },
            )
        ]
        findings.append(
            Finding(
                id=make_finding_id("AR3_coupling", loc, ev),
                agent="dependency",
                category="AR3_coupling",
                title=f"Coupling increase on {mod}",
                severity=SEVERITY_AR3,
                confidence=CONFIDENCE_HEURISTIC,
                location=loc,
                evidence=ev,
            )
        )
    return findings


def _base_blast_p90(g_base: nx.DiGraph) -> float:
    """Compute interpolated 90th-percentile base blast ratio when the repo has >=5 modules."""
    n = g_base.number_of_nodes()
    if n < MIN_MODULES_FOR_AR4_PERCENTILE:
        return 0.0
    ratios = sorted(len(nx.ancestors(g_base, mod)) / n for mod in g_base.nodes())
    pos = AR4_BASE_QUANTILE * (len(ratios) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(ratios[lo])
    frac = pos - lo
    return float(ratios[lo] * (1.0 - frac) + ratios[hi] * frac)


def _detect_blast_radius(
    changed_modules: Sequence[str],
    g_base: nx.DiGraph,
    g_head: nx.DiGraph,
    head_index: ModuleIndex,
    thresholds: ThresholdsConfig,
) -> tuple[list[Finding], float]:
    total_modules = g_head.number_of_nodes()
    if not changed_modules or total_modules == 0:
        return [], 0.0

    dependents = sorted(blast_radius(g_head, changed_modules))
    ratio = len(dependents) / total_modules
    base_p90 = _base_blast_p90(g_base)
    # Design note (6d DEV tuning): require both the configured absolute floor AND repo-relative
    # top-decile (`>= p90(base)`) so baseline hub repos like Flask/Seaborn do not flag average modules.
    if ratio <= thresholds.max_blast_radius_ratio or ratio < base_p90:
        return [], ratio

    severity: Severity = SEVERITY_AR4_HIGH if ratio >= HIGH_BLAST_RATIO else SEVERITY_AR4_MEDIUM
    primary_mod = sorted(changed_modules)[0]
    loc = Location(path=head_index.module_to_relpath[primary_mod])
    ev = [
        Evidence(
            tool="networkx",
            kind="metric_delta",
            data={
                "changed_modules": sorted(changed_modules),
                "dependents_count": len(dependents),
                "total_modules": total_modules,
                "blast_ratio": round(ratio, 4),
                "base_p90": round(base_p90, 4),
            },
        )
    ]
    finding = Finding(
        id=make_finding_id("AR4_blast_radius", loc, ev),
        agent="dependency",
        category="AR4_blast_radius",
        title=f"High blast radius ({len(dependents)}/{total_modules} modules depend on changes)",
        severity=severity,
        confidence=CONFIDENCE_HEURISTIC,
        location=loc,
        evidence=ev,
    )
    return [finding], ratio


def detect_dependency_regressions(
    graph_delta: GraphDelta,
    g_head: nx.DiGraph,
    head_index: ModuleIndex,
    changed_modules: Sequence[str],
    config: ArchitectureConfig,
    *,
    degraded_mode: bool,
) -> tuple[list[Finding], float]:
    """Run deterministic AR1/AR2/AR3/AR4/AR6 checks (AR2/AR6 skipped in degraded mode)."""
    findings: list[Finding] = []
    findings.extend(_detect_cycles(graph_delta, g_head, head_index, config.layers))
    if not degraded_mode:
        findings.extend(_detect_layer_and_bypass(graph_delta, g_head, head_index, config))
    findings.extend(_detect_coupling(graph_delta, g_head, head_index, config.thresholds))
    blast_findings, max_blast_ratio = _detect_blast_radius(
        changed_modules, graph_delta.relabeled_base, g_head, head_index, config.thresholds
    )
    findings.extend(blast_findings)

    findings.sort(key=lambda f: (f.category, f.location.path, f.location.start_line or 0, f.id))
    return findings, max_blast_ratio
