"""Module indexing and import resolution for Python repositories."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from prreview.agents.dependency.parse import RawImport
from prreview.nodes.ingest import IngestError, safe_resolve_in_worktree

DEFAULT_SRC_ROOTS = ("src",)
DEFAULT_FLAT_ROOTS = (".",)

TEST_DIR_PARTS = frozenset({"tests", "test", "testing"})
EXCLUDED_DIR_PARTS = frozenset(
    {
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
    }
)

ImportKind = Literal["internal", "stdlib", "third_party", "unresolved"]


@dataclass(frozen=True)
class ModuleIndex:
    """Bidirectional mapping between dotted Python module names and worktree-relative paths."""

    module_to_relpath: dict[str, str]
    relpath_to_module: dict[str, str]
    package_modules: frozenset[str]
    files_skipped: int


@dataclass(frozen=True)
class ResolvedImport:
    """Classified and resolved dependency target produced from a `RawImport`."""

    target: str
    kind: ImportKind
    line: int
    typing_only: bool
    lazy: bool


def default_source_roots(worktree_root: Path) -> list[str]:
    """Return `['src']` when `<worktree>/src` is a directory, else `['.']`."""
    if (worktree_root / "src").is_dir():
        return list(DEFAULT_SRC_ROOTS)
    return list(DEFAULT_FLAT_ROOTS)


def is_test_path(rel_path: str) -> bool:
    """Return True if `rel_path` is a test file or sits inside a test directory."""
    parts = Path(rel_path).parts
    if any(part in TEST_DIR_PARTS for part in parts[:-1]):
        return True
    name = parts[-1] if parts else ""
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def _is_excluded_dir(dir_name: str) -> bool:
    if dir_name in EXCLUDED_DIR_PARTS or dir_name in TEST_DIR_PARTS:
        return True
    return dir_name == "__pycache__" or dir_name.startswith(".")


def _count_py_files(dir_path: Path) -> int:
    count = 0
    for _root, dirnames, filenames in os.walk(dir_path, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not (Path(_root) / d).is_symlink())
        count += sum(1 for fname in filenames if fname.endswith(".py"))
    return count


def _module_name_from_parts(parts: tuple[str, ...]) -> tuple[str, bool]:
    """Return `(dotted_module_name, is_package_init)` for parts relative to a source root."""
    if not parts:
        return "", False
    if parts[-1] == "__init__.py":
        return ".".join(parts[:-1]), True
    stem = parts[-1][: -len(".py")]
    return ".".join([*parts[:-1], stem]), False


def build_module_index(
    worktree_root: Path,
    source_roots: Sequence[str] | None = None,
) -> ModuleIndex:
    """Index all non-test Python source modules under `source_roots` inside `worktree_root`."""
    roots = list(source_roots) if source_roots else default_source_roots(worktree_root)
    worktree_resolved = worktree_root.resolve()

    module_to_relpath: dict[str, str] = {}
    relpath_to_module: dict[str, str] = {}
    package_modules: set[str] = set()
    files_skipped = 0

    for src_root in sorted(roots):
        if src_root in (".", "./"):
            root_path = worktree_resolved
        else:
            try:
                root_path = safe_resolve_in_worktree(worktree_resolved, src_root)
            except IngestError:
                continue
        if not root_path.is_dir() or root_path.is_symlink():
            continue

        for cur_dir, dirnames, filenames in os.walk(root_path, followlinks=False):
            cur_path = Path(cur_dir)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                child_dir = cur_path / dname
                if child_dir.is_symlink():
                    continue
                if _is_excluded_dir(dname):
                    files_skipped += _count_py_files(child_dir)
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                if not fname.endswith(".py"):
                    continue
                file_path = cur_path / fname
                if file_path.is_symlink():
                    files_skipped += 1
                    continue
                resolved_file = file_path.resolve()
                if not resolved_file.is_relative_to(worktree_resolved):
                    files_skipped += 1
                    continue

                rel_worktree = resolved_file.relative_to(worktree_resolved).as_posix()
                if is_test_path(rel_worktree):
                    files_skipped += 1
                    continue

                rel_src = resolved_file.relative_to(root_path).parts
                mod_name, is_pkg = _module_name_from_parts(rel_src)
                if not mod_name:
                    files_skipped += 1
                    continue

                if mod_name not in module_to_relpath:
                    module_to_relpath[mod_name] = rel_worktree
                    relpath_to_module[rel_worktree] = mod_name
                    if is_pkg:
                        package_modules.add(mod_name)

    return ModuleIndex(
        module_to_relpath=dict(sorted(module_to_relpath.items())),
        relpath_to_module=dict(sorted(relpath_to_module.items())),
        package_modules=frozenset(sorted(package_modules)),
        files_skipped=files_skipped,
    )


def _longest_indexed_prefix(dotted: str, index: ModuleIndex) -> str | None:
    parts = [p for p in dotted.split(".") if p]
    for end in range(len(parts), 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in index.module_to_relpath:
            return candidate
    return None


def _resolve_relative_base(src_module: str, level: int, index: ModuleIndex) -> list[str] | None:
    pkg_parts = src_module.split(".") if src_module in index.package_modules else src_module.split(".")[:-1]
    upward = level - 1
    if upward >= len(pkg_parts):
        return None
    return pkg_parts[: len(pkg_parts) - upward]


def _classify_external(target: str) -> ImportKind:
    top = target.split(".", 1)[0]
    if top in sys.stdlib_module_names:
        return "stdlib"
    return "third_party"


def resolve_imports(
    src_module: str,
    raw_imports: Sequence[RawImport],
    index: ModuleIndex,
) -> list[ResolvedImport]:
    """Resolve raw tree-sitter imports against `index` and classify internal/stdlib/third-party."""
    resolved: list[ResolvedImport] = []

    for imp in raw_imports:
        if imp.level > 0:
            base_parts = _resolve_relative_base(src_module, imp.level, index)
            if base_parts is None:
                unresolved_name = "." * imp.level + imp.module
                resolved.append(
                    ResolvedImport(
                        target=unresolved_name,
                        kind="unresolved",
                        line=imp.line,
                        typing_only=imp.typing_only,
                        lazy=imp.lazy,
                    )
                )
                continue

            mod_parts = [p for p in imp.module.split(".") if p]
            base_mod = ".".join([*base_parts, *mod_parts])
            candidates = [f"{base_mod}.{name}" for name in imp.names if name != "*"]
            if not candidates:
                hit = _longest_indexed_prefix(base_mod, index)
                resolved.append(
                    ResolvedImport(
                        target=hit or base_mod,
                        kind="internal" if hit else "unresolved",
                        line=imp.line,
                        typing_only=imp.typing_only,
                        lazy=imp.lazy,
                    )
                )
                continue

            for candidate in candidates:
                hit = _longest_indexed_prefix(candidate, index)
                resolved.append(
                    ResolvedImport(
                        target=hit or candidate,
                        kind="internal" if hit else "unresolved",
                        line=imp.line,
                        typing_only=imp.typing_only,
                        lazy=imp.lazy,
                    )
                )
            continue

        # Absolute import (`import a.b` or `from a.b import c`).
        if not imp.names or imp.names == ("*",):
            hit = _longest_indexed_prefix(imp.module, index)
            resolved.append(
                ResolvedImport(
                    target=hit or imp.module,
                    kind="internal" if hit else _classify_external(imp.module),
                    line=imp.line,
                    typing_only=imp.typing_only,
                    lazy=imp.lazy,
                )
            )
            continue

        for name in imp.names:
            if name == "*":
                hit = _longest_indexed_prefix(imp.module, index)
            else:
                # Spec rule: for `from a.b import c`, test `a.b.c` first, else `a.b`.
                hit = _longest_indexed_prefix(f"{imp.module}.{name}", index)
                if hit is None:
                    hit = _longest_indexed_prefix(imp.module, index)

            if hit is not None:
                resolved.append(
                    ResolvedImport(
                        target=hit,
                        kind="internal",
                        line=imp.line,
                        typing_only=imp.typing_only,
                        lazy=imp.lazy,
                    )
                )
            else:
                resolved.append(
                    ResolvedImport(
                        target=imp.module,
                        kind=_classify_external(imp.module),
                        line=imp.line,
                        typing_only=imp.typing_only,
                        lazy=imp.lazy,
                    )
                )

    return resolved
