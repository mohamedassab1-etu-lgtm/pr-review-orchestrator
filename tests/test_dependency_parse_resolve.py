"""Unit tests for tree-sitter import parsing, module indexing, and import resolution (2a)."""

from __future__ import annotations

from pathlib import Path

import pytest

from prreview.agents.dependency import parse as parse_mod
from prreview.agents.dependency.parse import clear_parse_cache, parse_python_bytes, parse_worktree_file
from prreview.agents.dependency.resolve import build_module_index, default_source_roots, resolve_imports


def test_parse_all_import_forms_contexts_and_broken_syntax() -> None:
    clear_parse_cache()
    src = b"""\
import os, json as js
from myapp.services import orders, billing as bill
from myapp.domain import (
    models,
    pricing,
)
from . import sibling
from ..core import helpers
from myapp.legacy import *
import typing
if typing.TYPE_CHECKING:
    from myapp.api import routes
else:
    from myapp.db import connection
if TYPE_CHECKING:
    import dataclasses
if t.TYPE_CHECKING:
    import enum
try:
    import ujson
except ImportError:
    import json
# import fake_comment
S = "from fake_string import nope"
def run():
    import pathlib
fn = lambda: __import__("math")
mod = importlib.import_module("sys")
def broken_syntax(:
    pass
"""
    parsed = parse_python_bytes(src, "src/myapp/app.py")
    assert parsed.has_syntax_error is True
    assert parsed.dynamic_imports == 2

    by_key = {(i.module, i.names, i.level): i for i in parsed.imports}
    assert by_key[("os", (), 0)].typing_only is False
    assert by_key[("json", (), 0)].lazy is False
    assert by_key[("myapp.services", ("orders", "billing"), 0)].typing_only is False
    assert by_key[("myapp.domain", ("models", "pricing"), 0)].line == 3
    assert by_key[("", ("sibling",), 1)].level == 1
    assert by_key[("core", ("helpers",), 2)].level == 2
    assert by_key[("myapp.legacy", ("*",), 0)].names == ("*",)

    # TYPE_CHECKING true branch is typing_only, else branch is runtime.
    assert by_key[("myapp.api", ("routes",), 0)].typing_only is True
    assert by_key[("dataclasses", (), 0)].typing_only is True
    assert by_key[("enum", (), 0)].typing_only is True
    assert by_key[("myapp.db", ("connection",), 0)].typing_only is False

    # try/except imports are normal runtime imports.
    assert by_key[("ujson", (), 0)].typing_only is False
    assert by_key[("ujson", (), 0)].lazy is False

    # Inside function -> lazy.
    assert by_key[("pathlib", (), 0)].lazy is True

    # Strings and comments ignored.
    modules = {i.module for i in parsed.imports}
    assert "fake_comment" not in modules
    assert "fake_string" not in modules


def test_parse_cache_hits_on_identical_sha256(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_parse_cache()
    code = b"import os\nfrom sys import path\n"
    first = parse_python_bytes(code, "a.py")

    def explode(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("Should not re-parse cached bytes")

    monkeypatch.setattr(parse_mod, "_walk_ast", explode)
    second = parse_python_bytes(code, "b.py")
    assert second.imports == first.imports


def test_default_source_roots_src_vs_flat_and_exclusions(tmp_path: Path) -> None:
    src_repo = tmp_path / "src_repo"
    (src_repo / "src" / "pkg").mkdir(parents=True)
    (src_repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (src_repo / "src" / "pkg" / "core.py").write_text("import os\n", encoding="utf-8")
    (src_repo / "src" / "pkg" / "tests").mkdir()
    (src_repo / "src" / "pkg" / "tests" / "test_core.py").write_text("", encoding="utf-8")
    (src_repo / "src" / "pkg" / "conftest.py").write_text("", encoding="utf-8")
    (src_repo / "src" / "docs").mkdir()
    (src_repo / "src" / "docs" / "conf.py").write_text("", encoding="utf-8")
    (src_repo / "src" / "examples").mkdir()
    (src_repo / "src" / "examples" / "demo.py").write_text("", encoding="utf-8")
    (src_repo / "src" / "pkg" / "link.py").symlink_to(src_repo / "src" / "pkg" / "core.py")

    assert default_source_roots(src_repo) == ["src"]
    idx = build_module_index(src_repo)
    assert set(idx.module_to_relpath.keys()) == {"pkg", "pkg.core"}
    assert idx.package_modules == frozenset({"pkg"})
    assert idx.files_skipped == 5

    flat_repo = tmp_path / "flat_repo"
    (flat_repo / "mylib").mkdir(parents=True)
    (flat_repo / "mylib" / "__init__.py").write_text("", encoding="utf-8")
    (flat_repo / "mylib" / "util.py").write_text("", encoding="utf-8")
    (flat_repo / "scripts").mkdir()
    (flat_repo / "scripts" / "gen.py").write_text("", encoding="utf-8")

    assert default_source_roots(flat_repo) == ["."]
    flat_idx = build_module_index(flat_repo)
    assert set(flat_idx.module_to_relpath.keys()) == {"mylib", "mylib.util"}
    assert flat_idx.files_skipped == 1


def test_resolve_package_vs_module_relative_and_classification(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src" / "myapp" / "services").mkdir(parents=True)
    (repo / "src" / "myapp" / "domain").mkdir(parents=True)
    (repo / "src" / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "myapp" / "services" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "myapp" / "services" / "orders.py").write_text("", encoding="utf-8")
    (repo / "src" / "myapp" / "services" / "billing.py").write_text(
        "from myapp.services import orders\n"
        "from myapp.services.orders import place_order\n"
        "from . import orders as ord_mod\n"
        "from ..domain import models\n"
        "from ...outside import bad\n"
        "from myapp.services import *\n"
        "import json\n"
        "import pydantic\n",
        encoding="utf-8",
    )
    (repo / "src" / "myapp" / "domain" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "myapp" / "domain" / "models.py").write_text("", encoding="utf-8")

    index = build_module_index(repo, ["src"])
    parsed, err = parse_worktree_file(repo, "src/myapp/services/billing.py")
    assert err is None and parsed is not None

    resolved = resolve_imports("myapp.services.billing", parsed.imports, index)
    targets = [(r.target, r.kind) for r in resolved]
    assert targets == [
        ("myapp.services.orders", "internal"),
        ("myapp.services.orders", "internal"),
        ("myapp.services.orders", "internal"),
        ("myapp.domain.models", "internal"),
        ("...outside", "unresolved"),
        ("myapp.services", "internal"),
        ("json", "stdlib"),
        ("pydantic", "third_party"),
    ]


def test_parse_worktree_file_blocks_escape_and_symlink(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "real.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "link.py").symlink_to("real.py")

    parsed_link, err_link = parse_worktree_file(repo, "link.py")
    assert parsed_link is None and err_link is not None

    parsed_escape, err_escape = parse_worktree_file(repo, "../outside.py")
    assert parsed_escape is None and err_escape is not None
