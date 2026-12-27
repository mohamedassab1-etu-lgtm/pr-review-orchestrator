"""Facts about the repository, computed by code in the sandbox before the agents start.

The agents' tools read these facts, and `policy.py` uses them to confirm or refuse what an agent claims.
Nothing here calls an LLM and nothing executes the analysed code: files are only parsed.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import networkx as nx
from pydantic import BaseModel, Field

from prreview.agents.dependency.layers import ArchitectureConfig, load_architecture_config
from prreview.agents.dependency.metrics import build_graph
from prreview.agents.dependency.parse import parse_worktree_file
from prreview.agents.dependency.resolve import ModuleIndex, build_module_index, resolve_imports
from prreview.nodes.ingest import MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import PRContext


class Edge(BaseModel):
    """`source` imports `target` at `line` of the source file."""

    source: str
    target: str
    line: int = 1


class PackageUse(BaseModel):
    """A third-party package imported after the PR and nowhere before it."""

    package: str
    path: str
    line: int


class ApiChange(BaseModel):
    """A public function or class that disappeared, or that old calls can no longer use."""

    path: str
    name: str
    kind: Literal["removed", "signature"]
    line: int
    detail: str
    users: list[str] = Field(default_factory=list)  # modules that still import it after the PR


class RiskyCall(BaseModel):
    """A dangerous call on a line added by the PR, of a kind that our Semgrep rules do not cover."""

    path: str
    line: int
    call: str
    cwe: str
    note: str


class FileSize(BaseModel):
    """Size of a changed file before and after the PR."""

    path: str
    lines_before: int
    lines_after: int
    definitions_before: int
    definitions_after: int


class RepoFacts(BaseModel):
    """Facts shared by the agents' tools and by the confirmation step."""

    modules: dict[str, str] = Field(default_factory=dict)  # module name -> path, after the PR
    edges_after: list[Edge] = Field(default_factory=list)
    edges_before: list[Edge] = Field(default_factory=list)
    layers: dict[str, list[str]] = Field(default_factory=dict)  # top layer first
    new_packages: list[PackageUse] = Field(default_factory=list)
    api_changes: list[ApiChange] = Field(default_factory=list)
    risky_calls: list[RiskyCall] = Field(default_factory=list)
    sizes: list[FileSize] = Field(default_factory=list)


@dataclass(frozen=True)
class _Symbol:
    line: int
    required: int
    params: frozenset[str]
    open_ended: bool  # has **kwargs, or is a class (constructor not analysed)


def _parse(root: Path, rel_path: str) -> tuple[ast.Module, str] | None:
    """Parse one file with `ast`, or return `None` (missing, too big, link, or invalid syntax)."""
    try:
        path = safe_resolve_in_worktree(root, rel_path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        return ast.parse(text), text
    except (IngestError, OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _public_symbols(tree: ast.Module) -> dict[str, _Symbol]:
    found: dict[str, _Symbol] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            found[node.name] = _Symbol(node.lineno, 0, frozenset(), True)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            args = node.args
            positional = [a.arg for a in [*args.posonlyargs, *args.args]]
            keyword_required = sum(1 for d in args.kw_defaults if d is None)
            found[node.name] = _Symbol(
                line=node.lineno,
                required=len(positional) - len(args.defaults) + keyword_required,
                params=frozenset([*positional, *(a.arg for a in args.kwonlyargs)]),
                open_ended=args.kwarg is not None,
            )
    return found


def _names_in(tree: ast.Module) -> set[str]:
    """Every top-level name of a module, re-exports included (`from .x import name`)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def _users_by_symbol(head: Path, index: ModuleIndex) -> dict[tuple[str, str], list[str]]:
    """Map (module, imported name) to the modules that import that name after the PR."""
    users: dict[tuple[str, str], list[str]] = {}
    for user, rel_path in sorted(index.module_to_relpath.items()):
        parsed, _error = parse_worktree_file(head, rel_path)
        for raw in parsed.imports if parsed else ():
            for resolved in resolve_imports(user, [raw], index):
                if resolved.kind == "internal":
                    for name in raw.names:
                        users.setdefault((resolved.target, name), []).append(user)
    return users


def _api_changes(pr: PRContext, head_index: ModuleIndex) -> list[ApiChange]:
    changes: list[ApiChange] = []
    users: dict[tuple[str, str], list[str]] | None = None
    for item in pr.file_details:
        if item.category != "source" or item.status not in ("M", "R") or not item.path.endswith(".py"):
            continue
        before = _parse(Path(pr.base_dir), item.old_path or item.path)
        after = _parse(Path(pr.head_dir), item.path)
        if before is None or after is None:
            continue
        new_symbols, still_there = _public_symbols(after[0]), _names_in(after[0])
        module = head_index.relpath_to_module.get(item.path, "")
        for name, old in sorted(_public_symbols(before[0]).items()):
            new = new_symbols.get(name)
            if new is None and name not in still_there:
                kind: Literal["removed", "signature"] = "removed"
                line, detail = 1, f"{name} existed before the PR (line {old.line}) and is gone"
            elif new is not None and not old.open_ended and not new.open_ended:
                lost = sorted(old.params - new.params)
                if not lost and new.required <= old.required:
                    continue
                kind, line = "signature", new.line
                detail = f"required parameters {old.required} -> {new.required}"
                detail += f"; removed: {', '.join(lost[:5])}" if lost else ""
            else:
                continue
            if users is None:  # the scan reads the whole repository, so do it only when needed
                users = _users_by_symbol(Path(pr.head_dir), head_index)
            used_by = sorted(set(users.get((module, name), [])) - {module})
            changes.append(
                ApiChange(path=item.path, name=name, kind=kind, line=line, detail=detail, users=used_by)
            )
    return changes


def _third_party(root: Path, index: ModuleIndex) -> dict[str, PackageUse]:
    """First import of every third-party package in the repository."""
    found: dict[str, PackageUse] = {}
    for module, rel_path in sorted(index.module_to_relpath.items()):
        parsed, _error = parse_worktree_file(root, rel_path)
        for resolved in resolve_imports(module, parsed.imports, index) if parsed else ():
            package = resolved.target.split(".")[0]
            if resolved.kind == "third_party" and not (root / package).exists():
                found.setdefault(package, PackageUse(package=package, path=rel_path, line=resolved.line))
    return found


def _dotted(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else "")
    return ".".join(reversed(parts)).lstrip(".")


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def classify_risky_call(call: ast.Call) -> tuple[str, str, str] | None:
    """Return (call name, CWE, note) when a call matches the closed list below, else `None`."""
    name = _dotted(call.func)
    last = name.rsplit(".", 1)[-1]
    literal_first = bool(call.args) and isinstance(call.args[0], ast.Constant)
    if last == "extractall" and _keyword(call, "filter") is None:
        return name, "CWE-22", "archive extracted without a filter: files can be written outside the folder"
    if name in ("tempfile.mktemp", "os.tempnam"):
        return name, "CWE-377", "temporary file name that another process can take first"
    if name in ("ssl._create_unverified_context",):
        return name, "CWE-295", "TLS certificates are not checked"
    if name == "os.popen" and not literal_first:
        return name, "CWE-78", "shell command built at run time"
    if last == "render_template_string" and not literal_first:
        return name, "CWE-1336", "template text built at run time"
    if name in ("marshal.loads", "marshal.load", "dill.loads", "dill.load", "pickle.load", "shelve.open"):
        return name, "CWE-502", "loads data that can execute code"
    if last == "run" and _is_true(_keyword(call, "debug")):
        return name, "CWE-489", "debug mode switched on"
    if name in ("jinja2.Environment", "Environment") and not _is_true(_keyword(call, "autoescape")):
        return name, "CWE-79", "template engine without autoescape"
    if name == "os.chmod" and len(call.args) > 1:
        mode = call.args[1]
        if isinstance(mode, ast.Constant) and isinstance(mode.value, int) and mode.value & 0o002:
            return name, "CWE-732", "file made writable by every user"
    return None


def _risky_calls(pr: PRContext) -> Iterator[RiskyCall]:
    for item in pr.file_details:
        if item.category != "source" or not item.path.endswith(".py"):
            continue
        parsed = _parse(Path(pr.head_dir), item.path)
        for node in ast.walk(parsed[0]) if parsed else ():
            if not isinstance(node, ast.Call):
                continue
            if not any(start <= node.lineno <= end for start, end in item.changed_ranges):
                continue
            risk = classify_risky_call(node)
            if risk is not None:
                yield RiskyCall(path=item.path, line=node.lineno, call=risk[0], cwe=risk[1], note=risk[2])


def _sizes(pr: PRContext) -> Iterator[FileSize]:
    for item in pr.file_details:
        if item.category != "source" or item.status == "D" or not item.path.endswith(".py"):
            continue
        after = _parse(Path(pr.head_dir), item.path)
        if after is None:
            continue
        before = None if item.status == "A" else _parse(Path(pr.base_dir), item.old_path or item.path)
        kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        yield FileSize(
            path=item.path,
            lines_before=len(before[1].splitlines()) if before else 0,
            lines_after=len(after[1].splitlines()),
            definitions_before=sum(isinstance(n, kinds) for n in ast.walk(before[0])) if before else 0,
            definitions_after=sum(isinstance(n, kinds) for n in ast.walk(after[0])),
        )


def _edges(graph: nx.DiGraph) -> list[Edge]:
    found = [Edge(source=u, target=v, line=int(d.get("line", 1))) for u, v, d in graph.edges(data=True)]
    return sorted(found, key=lambda e: (e.source, e.target))


def compute_facts(pr: PRContext, config_path: Path | None = None) -> RepoFacts:
    """Compute all facts for one PR. Deterministic: same input, same output."""
    base, head = Path(pr.base_dir), Path(pr.head_dir)
    default_config = base / "architecture.yaml"
    chosen = config_path or (default_config if default_config.is_file() else None)
    config = load_architecture_config(chosen) if chosen else ArchitectureConfig()
    roots = config.source_roots or None
    base_index, head_index = build_module_index(base, roots), build_module_index(head, roots)
    known = _third_party(base, base_index)
    packages = _third_party(head, head_index)
    return RepoFacts(
        modules=dict(sorted(head_index.module_to_relpath.items())),
        edges_after=_edges(build_graph(head, head_index)[0]),
        edges_before=_edges(build_graph(base, base_index)[0]),
        layers={layer.name: layer.modules for layer in config.layers},
        new_packages=[use for name, use in sorted(packages.items()) if name not in known],
        api_changes=_api_changes(pr, head_index),
        risky_calls=sorted(_risky_calls(pr), key=lambda r: (r.path, r.line, r.call)),
        sizes=sorted(_sizes(pr), key=lambda s: s.path),
    )
