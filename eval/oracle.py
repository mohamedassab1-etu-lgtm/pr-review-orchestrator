"""Independent mutation oracle and manifest schemas for the injection benchmark (Phase 5b).

Circularity guard: this module MUST NEVER import from ``prreview.agents``,
``prreview.graph``, ``prreview.synthesis``, or ``prreview.llm_steps``.
It extracts Python imports solely with stdlib ``ast`` and validates syntax with
both ``ast`` and ``tree-sitter-python``.
"""

from __future__ import annotations

import ast
import os
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import networkx as nx
import tree_sitter_python as tspython
import yaml
from pydantic import BaseModel, ConfigDict, Field
from tree_sitter import Language, Parser

_PY_LANGUAGE = Language(tspython.language())
_TS_PARSER = Parser(_PY_LANGUAGE)

_EXCLUDED_DIR_PARTS = frozenset(
    {
        "tests",
        "test",
        "testing",
        "docs",
        "doc",
        "examples",
        "example",
        "scripts",
        "benchmarks",
        "build",
        "dist",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".git",
    }
)
_EXCLUDED_TEST_FILENAMES = frozenset({"conftest.py"})

ExampleKind = Literal[
    "AR1_cycle",
    "AR2_layer_violation",
    "AR6_bypass",
    "AR3_coupling",
    "SEC_sast",
    "SEC_secret",
    "ctrl_rename_var",
    "ctrl_reformat",
    "ctrl_docstring",
    "ctrl_same_layer_import",
    "gold_pr",
]

ExpectedVerdict = Literal["comment", "request_changes", "approve_or_comment"]


class ManifestExample(BaseModel):
    """Single benchmark example with ground-truth label by construction (or gold PR)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    split: Literal["dev", "test"]
    kind: ExampleKind
    host_repo: str
    repo_dir: str
    arch_config: str | None = None
    base_sha: str
    head_sha: str
    category: str | None = None
    file: str | None = None
    edge: tuple[str, str] | None = None
    layers: list[str] = Field(default_factory=list)
    k: int | None = None
    cwe: str | None = None
    template_id: str | None = None
    expected_min_verdict: ExpectedVerdict
    notes: str = ""


class InjectionManifest(BaseModel):
    """Top-level stratified benchmark manifest frozen at seed 42."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    seed: int = 42
    examples: list[ManifestExample] = Field(default_factory=list)


@dataclass(frozen=True)
class ArchRules:
    """Minimal parsed representation of ``eval/datasets/arch/*.yaml`` for the oracle."""

    source_roots: tuple[str, ...]
    layers: dict[str, tuple[int, str]]  # prefix -> (index, name)
    forbidden: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]


@dataclass
class OracleResult:
    """Structured acceptance/rejection result from the independent benchmark oracle."""

    valid: bool
    reasons: list[str] = field(default_factory=list)
    added_edges: list[tuple[str, str]] = field(default_factory=list)
    removed_edges: list[tuple[str, str]] = field(default_factory=list)
    new_cycles: list[list[str]] = field(default_factory=list)
    parse_ok: bool = True


def load_arch_rules(config_path: Path | None) -> ArchRules | None:
    """Load minimal layer/source-root rules using ``yaml.safe_load`` without importing detectors."""
    if config_path is None or not config_path.is_file():
        return None
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return None

    roots = tuple(str(r) for r in (raw.get("source_roots") or ["."]))
    layer_map: dict[str, tuple[int, str]] = {}
    for idx, entry in enumerate(raw.get("layers") or []):
        name = str(entry["name"])
        for mod in entry.get("modules") or []:
            layer_map[str(mod)] = (idx, name)

    forbidden_rules: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    for f_entry in raw.get("forbidden") or []:
        f_from = f_entry.get("from", [])
        f_to = f_entry.get("to", [])
        from_list = tuple([f_from] if isinstance(f_from, str) else [str(x) for x in f_from])
        to_list = tuple([f_to] if isinstance(f_to, str) else [str(x) for x in f_to])
        forbidden_rules.append((from_list, to_list))

    return ArchRules(source_roots=roots, layers=layer_map, forbidden=tuple(forbidden_rules))


def _matches_prefix(mod: str, prefix: str) -> bool:
    return prefix == "*" or mod == prefix or mod.startswith(prefix + ".")


def oracle_layer_of(mod: str, rules: ArchRules | None) -> tuple[int, str] | None:
    """Resolve longest-prefix layer ``(index, name)`` for a module independently."""
    if rules is None:
        return None
    best_len = -1
    best_val: tuple[int, str] | None = None
    for prefix, val in rules.layers.items():
        if _matches_prefix(mod, prefix) and len(prefix) > best_len:
            best_len = len(prefix)
            best_val = val
    return best_val


def _is_forbidden_edge(u: str, v: str, rules: ArchRules | None) -> bool:
    if rules is None:
        return False
    for from_pats, to_pats in rules.forbidden:
        if any(_matches_prefix(u, fp) for fp in from_pats) and any(_matches_prefix(v, tp) for tp in to_pats):
            if any(_matches_prefix(u, tp) for tp in to_pats):
                continue
            return True
    return False


def check_syntax_ast_and_ts(source_text: str) -> tuple[bool, str | None]:
    """Check that Python source parses cleanly with BOTH stdlib ``ast`` and ``tree-sitter``."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            ast.parse(source_text)
    except SyntaxError as exc:
        return False, f"ast SyntaxError line {exc.lineno}: {exc.msg}"

    tree = _TS_PARSER.parse(source_text.encode("utf-8"))

    def _has_ts_error(node: Any) -> bool:
        if node.type == "ERROR" or node.is_missing:
            return True
        return any(_has_ts_error(ch) for ch in node.children)

    if _has_ts_error(tree.root_node):
        return False, "tree-sitter reported ERROR/MISSING syntax node"
    return True, None


def _is_test_or_excluded(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(p in _EXCLUDED_DIR_PARTS for p in parts[:-1]):
        return True
    fname = parts[-1] if parts else ""
    if fname in _EXCLUDED_TEST_FILENAMES or fname.startswith("test_") or fname.endswith("_test.py"):
        return True
    return False


def index_worktree_modules(worktree: Path, source_roots: tuple[str, ...] | list[str]) -> dict[str, Path]:
    """Map internal dotted module names to file paths without reading tests/docs/examples."""
    index: dict[str, Path] = {}
    for root_rel in source_roots:
        base_root = (worktree / root_rel).resolve()
        if not base_root.is_dir():
            continue
        for cur_dir, dirnames, filenames in os.walk(base_root, followlinks=False):
            cur_p = Path(cur_dir)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not (cur_p / d).is_symlink() and d not in _EXCLUDED_DIR_PARTS and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if not fname.endswith(".py"):
                    continue
                fpath = cur_p / fname
                if fpath.is_symlink():
                    continue
                rel = fpath.relative_to(worktree).as_posix()
                if _is_test_or_excluded(rel):
                    continue
                rel_under_root = fpath.relative_to(base_root).as_posix()
                parts = list(Path(rel_under_root).with_suffix("").parts)
                if parts and parts[-1] == "__init__":
                    parts = parts[:-1]
                mod = ".".join(parts)
                if mod:
                    index[mod] = fpath
    return index


def _is_type_checking_if(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _collect_ast_imports(tree: ast.AST) -> list[tuple[int, str, list[str]]]:
    """Walk AST collecting runtime ``(level, module, names)``, skipping ``if TYPE_CHECKING:``."""
    out: list[tuple[int, str, list[str]]] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, ast.If) and _is_type_checking_if(node):
            for else_stmt in node.orelse:
                _visit(else_stmt)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.append((0, alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            out.append((int(node.level or 0), node.module or "", names))
        else:
            for child in ast.iter_child_nodes(node):
                _visit(child)

    _visit(tree)
    return out


def _resolve_import_targets(
    importer_mod: str,
    is_pkg_init: bool,
    level: int,
    module: str,
    names: list[str],
    index: dict[str, Path],
) -> set[str]:
    targets: set[str] = set()
    if level > 0:
        pkg_parts = importer_mod.split(".") if is_pkg_init else importer_mod.split(".")[:-1]
        if level - 1 > len(pkg_parts):
            return targets
        base_parts = pkg_parts[: len(pkg_parts) - (level - 1)]
        anchor = ".".join(base_parts)
        raw_base = f"{anchor}.{module}" if (anchor and module) else (module or anchor)
    else:
        raw_base = module

    candidates = (
        [raw_base] if not names else [f"{raw_base}.{n}" if raw_base else n for n in names if n != "*"]
    )
    if not candidates or (names and "*" in names and raw_base):
        candidates.append(raw_base)

    for cand in candidates:
        cur = cand
        resolved: str | None = None
        while cur:
            if cur in index:
                resolved = cur
                break
            if "." not in cur:
                break
            cur = cur.rsplit(".", 1)[0]
        if resolved and resolved != importer_mod:
            targets.add(resolved)
    return targets


def build_ast_import_graph(worktree: Path, source_roots: tuple[str, ...] | list[str]) -> nx.DiGraph:
    """Build directed internal import graph ``u -> v`` independently via stdlib ``ast``."""
    index = index_worktree_modules(worktree, source_roots)
    g = nx.DiGraph()
    for mod in sorted(index):
        g.add_node(mod)

    for mod, fpath in sorted(index.items()):
        try:
            text = fpath.read_text(encoding="utf-8")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        is_pkg_init = fpath.name == "__init__.py"
        for level, imp_mod, names in _collect_ast_imports(tree):
            for target in sorted(_resolve_import_targets(mod, is_pkg_init, level, imp_mod, names, index)):
                if target != mod:
                    g.add_edge(mod, target)
    return g


def _cycles_through_edge(g: nx.DiGraph, u: str, v: str) -> list[list[str]]:
    if not g.has_edge(u, v) or not nx.has_path(g, v, u):
        return []
    path = nx.shortest_path(g, v, u)
    return [[*path, path[0]]]


def verify_mutation(
    kind: ExampleKind,
    *,
    base_dir: Path,
    head_dir: Path,
    target_rel_path: str,
    arch_config_path: Path | None = None,
    expected_edge: tuple[str, str] | None = None,
    expected_k: int | None = None,
) -> OracleResult:
    """Independently validate that a generated mutation injects ONLY its intended label."""
    reasons: list[str] = []
    head_file = head_dir / target_rel_path
    if not head_file.is_file():
        return OracleResult(
            valid=False, reasons=[f"Target head file missing: {target_rel_path}"], parse_ok=False
        )

    head_text = head_file.read_text(encoding="utf-8")
    parse_ok, syntax_err = check_syntax_ast_and_ts(head_text)
    if not parse_ok:
        return OracleResult(valid=False, reasons=[f"Parse check failed: {syntax_err}"], parse_ok=False)

    rules = load_arch_rules(arch_config_path)
    roots = list(rules.source_roots) if rules else (["src"] if (base_dir / "src").is_dir() else ["."])
    g_base = build_ast_import_graph(base_dir, roots)
    g_head = build_ast_import_graph(head_dir, roots)

    added = sorted(set(g_head.edges()) - set(g_base.edges()))
    removed = sorted(set(g_base.edges()) - set(g_head.edges()))

    new_cycles: list[list[str]] = []
    for u, v in added:
        new_cycles.extend(_cycles_through_edge(g_head, u, v))

    def _check_ar2_ar6(u: str, v: str) -> tuple[bool, bool, bool]:
        lu = oracle_layer_of(u, rules)
        lv = oracle_layer_of(v, rules)
        forb = _is_forbidden_edge(u, v, rules)
        if lu is None or lv is None:
            return False, False, forb
        return lu[0] > lv[0], (lv[0] - lu[0]) >= 2, forb

    if kind == "AR1_cycle":
        if len(added) != 1 or removed:
            reasons.append(f"AR1 expects 1 added and 0 removed edges, got +{len(added)}/-{len(removed)}")
        else:
            u, v = added[0]
            if expected_edge and (u, v) != expected_edge:
                reasons.append(f"Expected edge {expected_edge}, got {(u, v)}")
            if not (g_base.has_node(u) and g_base.has_node(v) and nx.has_path(g_base, v, u)):
                reasons.append(f"Base graph lacked return path {v} -> {u}")
            if not new_cycles:
                reasons.append("Head graph has no new cycle through added edge")
            if rules is not None:
                is_ar2, is_ar6, is_forb = _check_ar2_ar6(u, v)
                if is_ar2 or is_ar6 or is_forb:
                    reasons.append(
                        f"AR1 edge {(u, v)} also triggers layer/forbidden violation "
                        f"(ar2={is_ar2}, ar6={is_ar6}, forb={is_forb})"
                    )

    elif kind == "AR2_layer_violation":
        if rules is None:
            reasons.append("AR2 requires arch config")
        elif len(added) != 1 or removed:
            reasons.append(f"AR2 expects 1 added and 0 removed edges, got +{len(added)}/-{len(removed)}")
        else:
            u, v = added[0]
            if expected_edge and (u, v) != expected_edge:
                reasons.append(f"Expected edge {expected_edge}, got {(u, v)}")
            if new_cycles:
                reasons.append("AR2 mutation also created a cycle")
            is_ar2, is_ar6, _forb = _check_ar2_ar6(u, v)
            if not is_ar2 or is_ar6:
                reasons.append(f"Edge {(u, v)} is not purely AR2 (ar2={is_ar2}, ar6={is_ar6})")

    elif kind == "AR6_bypass":
        if rules is None:
            reasons.append("AR6 requires arch config")
        elif len(added) != 1 or removed:
            reasons.append(f"AR6 expects 1 added and 0 removed edges, got +{len(added)}/-{len(removed)}")
        else:
            u, v = added[0]
            if expected_edge and (u, v) != expected_edge:
                reasons.append(f"Expected edge {expected_edge}, got {(u, v)}")
            if new_cycles:
                reasons.append("AR6 mutation also created a cycle")
            is_ar2, is_ar6, _forb = _check_ar2_ar6(u, v)
            if not is_ar6 or is_ar2:
                reasons.append(f"Edge {(u, v)} is not purely AR6 (ar2={is_ar2}, ar6={is_ar6})")

    elif kind == "AR3_coupling":
        want_k = expected_k or 9
        if len(added) != want_k or removed:
            reasons.append(f"AR3 expects {want_k} added edges, got +{len(added)}/-{len(removed)}")
        if len({u for u, _v in added}) != 1:
            reasons.append("AR3 added edges must originate from a single module")
        if new_cycles:
            reasons.append("AR3 mutation created a dependency cycle")
        for u, v in added:
            is_ar2, is_ar6, is_forb = _check_ar2_ar6(u, v)
            if is_ar2 or is_ar6 or is_forb:
                reasons.append(f"AR3 edge {(u, v)} triggered layer violation ({is_ar2}, {is_ar6}, {is_forb})")
                break

    elif kind in ("SEC_sast", "SEC_secret", "ctrl_rename_var", "ctrl_reformat", "ctrl_docstring"):
        if added or removed or new_cycles:
            reasons.append(f"{kind} changed import graph unexpectedly: +{added} -{removed}")

    elif kind == "ctrl_same_layer_import":
        if len(added) != 1 or removed:
            reasons.append(f"same_layer_import expects 1 added edge, got +{len(added)}/-{len(removed)}")
        elif new_cycles:
            reasons.append("same_layer_import created a cycle")
        else:
            u, v = added[0]
            lu = oracle_layer_of(u, rules)
            lv = oracle_layer_of(v, rules)
            if lu is None or lv is None or lu[0] != lv[0] or _is_forbidden_edge(u, v, rules):
                reasons.append(f"Edge {(u, v)} is not a clean same-layer import ({lu} -> {lv})")

    return OracleResult(
        valid=not reasons,
        reasons=reasons,
        added_edges=added,
        removed_edges=removed,
        new_cycles=new_cycles,
        parse_ok=parse_ok,
    )
