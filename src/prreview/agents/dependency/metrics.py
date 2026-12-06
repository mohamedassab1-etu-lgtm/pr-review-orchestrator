"""Dependency graph construction, base-vs-head delta computation, and coupling metrics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import networkx as nx

from prreview.agents.dependency.parse import parse_worktree_file
from prreview.agents.dependency.resolve import ModuleIndex, resolve_imports
from prreview.schemas import PRContext


@dataclass(frozen=True)
class GraphBuildStats:
    """Deterministic parse and resolution counters collected while building a graph."""

    typing_only_excluded: int
    unresolved_imports: int
    unresolved_dynamic_imports: int
    parse_errors: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class CycleWitness:
    """Single witness cycle triggered by an added edge `(u, v)`."""

    edge: tuple[str, str]
    cycle_path: tuple[str, ...]
    nodes: frozenset[str]
    has_lazy_edge: bool


@dataclass(frozen=True)
class GraphDelta:
    """Base-vs-head graph difference after applying module renames."""

    added: tuple[tuple[str, str], ...]
    removed: tuple[tuple[str, str], ...]
    new_cycles: tuple[CycleWitness, ...]
    new_sccs: tuple[tuple[str, ...], ...]
    relabeled_base: nx.DiGraph


def build_graph(worktree_root: Path, index: ModuleIndex) -> tuple[nx.DiGraph, GraphBuildStats]:
    """Build a directed module import graph (`u -> v` means `u` imports `v`).

    Typing-only imports (`if TYPE_CHECKING:`) are excluded from runtime edges and
    counted. Self-edges (`u == v`, i.e., a module importing itself) are never
    added to the graph.
    """
    graph: nx.DiGraph = nx.DiGraph()
    for mod in sorted(index.module_to_relpath.keys()):
        graph.add_node(mod)

    typing_only_excluded = 0
    unresolved_imports = 0
    unresolved_dynamic_imports = 0
    parse_errors = 0
    errors: list[str] = []

    for src_mod in sorted(index.module_to_relpath.keys()):
        rel_path = index.module_to_relpath[src_mod]
        parsed, read_err = parse_worktree_file(worktree_root, rel_path)
        if read_err is not None or parsed is None:
            parse_errors += 1
            errors.append(read_err or f"Unreadable file: {rel_path}")
            continue

        if parsed.has_syntax_error:
            parse_errors += 1
            errors.append(f"Syntax error in {rel_path}")

        unresolved_dynamic_imports += parsed.dynamic_imports
        for imp in resolve_imports(src_mod, parsed.imports, index):
            if imp.kind == "unresolved":
                unresolved_imports += 1
                continue
            if imp.kind != "internal":
                continue
            if imp.typing_only:
                typing_only_excluded += 1
                continue
            if imp.target == src_mod:
                # Never add self-edges (`u == v`).
                continue

            if graph.has_edge(src_mod, imp.target):
                existing = graph[src_mod][imp.target]
                existing["line"] = min(int(existing["line"]), imp.line)
                existing["lazy"] = bool(existing["lazy"]) and imp.lazy
            else:
                graph.add_edge(src_mod, imp.target, line=imp.line, lazy=imp.lazy)

    stats = GraphBuildStats(
        typing_only_excluded=typing_only_excluded,
        unresolved_imports=unresolved_imports,
        unresolved_dynamic_imports=unresolved_dynamic_imports,
        parse_errors=parse_errors,
        errors=tuple(errors),
    )
    return graph, stats


def rename_map_from_pr(
    pr: PRContext,
    base_index: ModuleIndex,
    head_index: ModuleIndex,
) -> dict[str, str]:
    """Build `{old_module: new_module}` from `PRContext.file_details` renames (`status == 'R'`)."""
    mapping: dict[str, str] = {}
    for item in pr.file_details:
        if item.status != "R" or item.old_path is None:
            continue
        old_mod = base_index.relpath_to_module.get(item.old_path)
        new_mod = head_index.relpath_to_module.get(item.path)
        if old_mod is not None and new_mod is not None and old_mod != new_mod:
            mapping[old_mod] = new_mod
    return dict(sorted(mapping.items()))


def delta(
    g_base: nx.DiGraph,
    g_head: nx.DiGraph,
    rename_map: Mapping[str, str] | None = None,
) -> GraphDelta:
    """Compute added/removed edges, new witness cycles, and new SCCs between base and head."""
    relabeled_base = nx.relabel_nodes(g_base, dict(rename_map), copy=True) if rename_map else g_base.copy()

    base_edges = set(relabeled_base.edges)
    head_edges = set(g_head.edges)
    added = tuple(sorted(head_edges - base_edges))
    removed = tuple(sorted(base_edges - head_edges))

    new_cycles: list[CycleWitness] = []
    for u, v in added:
        if g_head.has_node(u) and g_head.has_node(v) and nx.has_path(g_head, v, u):
            witness = nx.shortest_path(g_head, v, u) + [v]
            has_lazy = any(bool(g_head[a][b].get("lazy", False)) for a, b in pairwise(witness))
            new_cycles.append(
                CycleWitness(
                    edge=(u, v),
                    cycle_path=tuple(witness),
                    nodes=frozenset(witness),
                    has_lazy_edge=has_lazy,
                )
            )

    base_sccs = {frozenset(scc) for scc in nx.strongly_connected_components(relabeled_base) if len(scc) > 1}
    head_sccs = [
        tuple(sorted(scc))
        for scc in nx.strongly_connected_components(g_head)
        if len(scc) > 1 and frozenset(scc) not in base_sccs
    ]
    head_sccs.sort()

    return GraphDelta(
        added=added,
        removed=removed,
        new_cycles=tuple(new_cycles),
        new_sccs=tuple(head_sccs),
        relabeled_base=relabeled_base,
    )


def fan_in(graph: nx.DiGraph, module: str) -> int:
    """Afferent coupling (number of modules importing `module`)."""
    return int(graph.in_degree(module)) if graph.has_node(module) else 0


def fan_out(graph: nx.DiGraph, module: str) -> int:
    """Efferent coupling (number of modules imported by `module`)."""
    return int(graph.out_degree(module)) if graph.has_node(module) else 0


def instability(graph: nx.DiGraph, module: str) -> float:
    """Martin instability `I = Ce / (Ca + Ce)` (0.0 for isolated or missing modules)."""
    ca = fan_in(graph, module)
    ce = fan_out(graph, module)
    total = ca + ce
    return ce / total if total else 0.0


def blast_radius(graph: nx.DiGraph, changed_modules: Iterable[str]) -> set[str]:
    """Return transitive dependents (`nx.ancestors`) of `changed_modules` in `graph`."""
    dependents: set[str] = set()
    for mod in sorted(changed_modules):
        if graph.has_node(mod):
            dependents.update(nx.ancestors(graph, mod))
    return dependents
