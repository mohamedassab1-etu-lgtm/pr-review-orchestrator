"""Tree-sitter Python import extraction with SHA-256 caching and safe file reading."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_python as tspython
from tree_sitter import Language, Node, Parser

from prreview.nodes.ingest import MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree

_PY_LANGUAGE = Language(tspython.language())
_PARSER = Parser(_PY_LANGUAGE)

_MAX_CACHE_ENTRIES = 10_000
_PARSE_CACHE: dict[str, tuple[tuple[RawImport, ...], int, bool]] = {}


@dataclass(frozen=True)
class RawImport:
    """Single import statement or entry extracted from Python source via tree-sitter."""

    level: int
    module: str
    names: tuple[str, ...]
    line: int
    typing_only: bool
    lazy: bool


@dataclass(frozen=True)
class ParsedFile:
    """Extracted imports and syntax/dynamic-import counts for one Python file."""

    rel_path: str
    imports: tuple[RawImport, ...]
    dynamic_imports: int
    has_syntax_error: bool


def clear_parse_cache() -> None:
    """Clear the in-process SHA-256 parse cache (mainly for tests)."""
    _PARSE_CACHE.clear()


def _node_text(node: Node, source: bytes) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _is_type_checking_condition(cond: Node | None, source: bytes) -> bool:
    if cond is None:
        return False
    text = _node_text(cond, source).strip()
    if text == "TYPE_CHECKING":
        return True
    if text.endswith(".TYPE_CHECKING"):
        prefix = text[: -len(".TYPE_CHECKING")]
        return all(part.isidentifier() for part in prefix.split("."))
    return False


def _extract_dotted_or_aliased_name(node: Node, source: bytes) -> str:
    if node.type == "aliased_import":
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            return _node_text(name_node, source)
    return _node_text(node, source)


def _extract_import_statement(
    node: Node,
    source: bytes,
    *,
    typing_only: bool,
    lazy: bool,
) -> list[RawImport]:
    results: list[RawImport] = []
    line = node.start_point[0] + 1
    for child in node.children:
        if child.type in ("dotted_name", "aliased_import"):
            mod = _extract_dotted_or_aliased_name(child, source)
            if mod:
                results.append(
                    RawImport(
                        level=0,
                        module=mod,
                        names=(),
                        line=line,
                        typing_only=typing_only,
                        lazy=lazy,
                    )
                )
    return results


def _extract_import_from_statement(
    node: Node,
    source: bytes,
    *,
    typing_only: bool,
    lazy: bool,
) -> RawImport | None:
    line = node.start_point[0] + 1
    mod_node = node.child_by_field_name("module_name")
    if mod_node is None:
        return None

    level = 0
    module = ""
    if mod_node.type == "relative_import":
        for child in mod_node.children:
            if child.type == "import_prefix":
                level = _node_text(child, source).count(".")
            elif child.type == "dotted_name":
                module = _node_text(child, source)
    else:
        module = _node_text(mod_node, source)

    names: list[str] = []
    for idx, child in enumerate(node.children):
        if child.type == "wildcard_import":
            names.append("*")
            continue
        if node.field_name_for_child(idx) == "name":
            extracted = _extract_dotted_or_aliased_name(child, source)
            if extracted:
                names.append(extracted)

    return RawImport(
        level=level,
        module=module,
        names=tuple(names),
        line=line,
        typing_only=typing_only,
        lazy=lazy,
    )


def _walk_ast(
    node: Node,
    source: bytes,
    *,
    typing_only: bool,
    lazy: bool,
    imports: list[RawImport],
    dynamic_count: list[int],
) -> None:
    ntype = node.type

    # Ignore strings and comments completely so `"import foo"` in literals is skipped.
    if ntype in ("string", "comment"):
        return

    if ntype == "import_statement":
        imports.extend(_extract_import_statement(node, source, typing_only=typing_only, lazy=lazy))
        return

    if ntype == "import_from_statement":
        imp = _extract_import_from_statement(node, source, typing_only=typing_only, lazy=lazy)
        if imp is not None:
            imports.append(imp)
        return

    if ntype == "if_statement":
        cond = node.child_by_field_name("condition")
        is_tc = _is_type_checking_condition(cond, source)
        for idx, child in enumerate(node.children):
            field = node.field_name_for_child(idx)
            if field == "consequence":
                _walk_ast(
                    child,
                    source,
                    typing_only=typing_only or is_tc,
                    lazy=lazy,
                    imports=imports,
                    dynamic_count=dynamic_count,
                )
            else:
                # `else_clause` / `elif_clause` are NOT inside TYPE_CHECKING.
                _walk_ast(
                    child,
                    source,
                    typing_only=typing_only,
                    lazy=lazy,
                    imports=imports,
                    dynamic_count=dynamic_count,
                )
        return

    if ntype in ("function_definition", "lambda"):
        for idx, child in enumerate(node.children):
            field = node.field_name_for_child(idx)
            child_lazy = lazy or (field == "body")
            _walk_ast(
                child,
                source,
                typing_only=typing_only,
                lazy=child_lazy,
                imports=imports,
                dynamic_count=dynamic_count,
            )
        return

    if ntype == "call":
        fn = node.child_by_field_name("function")
        if fn is not None and _node_text(fn, source).strip() in ("__import__", "importlib.import_module"):
            dynamic_count[0] += 1

    for child in node.children:
        _walk_ast(
            child,
            source,
            typing_only=typing_only,
            lazy=lazy,
            imports=imports,
            dynamic_count=dynamic_count,
        )


def parse_python_bytes(source: bytes, rel_path: str) -> ParsedFile:
    """Parse Python source bytes with tree-sitter, using an in-process SHA-256 cache."""
    digest = hashlib.sha256(source).hexdigest()
    cached = _PARSE_CACHE.get(digest)
    if cached is not None:
        imports_tuple, dyn_count, has_err = cached
        return ParsedFile(
            rel_path=rel_path,
            imports=imports_tuple,
            dynamic_imports=dyn_count,
            has_syntax_error=has_err,
        )

    tree = _PARSER.parse(source)
    imports: list[RawImport] = []
    dynamic_count = [0]
    _walk_ast(
        tree.root_node,
        source,
        typing_only=False,
        lazy=False,
        imports=imports,
        dynamic_count=dynamic_count,
    )
    imports_tuple = tuple(imports)
    has_err = tree.root_node.has_error

    if len(_PARSE_CACHE) >= _MAX_CACHE_ENTRIES:
        _PARSE_CACHE.clear()
    _PARSE_CACHE[digest] = (imports_tuple, dynamic_count[0], has_err)

    return ParsedFile(
        rel_path=rel_path,
        imports=imports_tuple,
        dynamic_imports=dynamic_count[0],
        has_syntax_error=has_err,
    )


def parse_worktree_file(worktree_root: Path, rel_path: str) -> tuple[ParsedFile | None, str | None]:
    """Safely read and parse a Python file inside `worktree_root`, enforcing size and symlink checks."""
    try:
        resolved = safe_resolve_in_worktree(worktree_root, rel_path)
    except IngestError as exc:
        return None, str(exc)

    if resolved.is_symlink():
        return None, f"Skipped symlink outside safe files: {rel_path}"
    if not resolved.is_file():
        return None, f"Missing or non-regular file: {rel_path}"

    try:
        size = resolved.stat().st_size
        if size > MAX_FILE_BYTES:
            return None, f"File exceeds MAX_FILE_BYTES ({size} > {MAX_FILE_BYTES}): {rel_path}"
        source = resolved.read_bytes()
    except OSError as exc:
        return None, f"Failed reading {rel_path}: {exc}"

    return parse_python_bytes(source, rel_path), None
