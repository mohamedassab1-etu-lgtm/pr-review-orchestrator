"""Unit tests for graph building, delta/renames, instability, and blast-radius direction (2b)."""

from __future__ import annotations

from pathlib import Path

import networkx as nx

from prreview.agents.dependency.metrics import (
    blast_radius,
    build_graph,
    delta,
    fan_in,
    fan_out,
    instability,
    rename_map_from_pr,
)
from prreview.agents.dependency.resolve import build_module_index
from prreview.schemas import ChangedFile, PRContext


def test_ancestors_means_transitive_dependents_on_toy_graph() -> None:
    # Edge u -> v means `u imports v`.
    g: nx.DiGraph = nx.DiGraph()
    g.add_edge("api", "services")
    g.add_edge("services", "domain")
    g.add_edge("domain", "db")
    g.add_edge("cli", "services")

    assert blast_radius(g, ["db"]) == {"api", "cli", "services", "domain"}
    assert blast_radius(g, ["api"]) == set()
    assert fan_in(g, "services") == 2
    assert fan_out(g, "services") == 1
    assert instability(g, "services") == 1 / 3
    assert instability(g, "db") == 0.0
    assert instability(g, "api") == 1.0
    assert instability(g, "missing") == 0.0


def test_build_graph_excludes_typing_only_and_self_edges(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "a.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "from pkg import a\n"
        "from pkg import b\n"
        "if TYPE_CHECKING:\n"
        "    from pkg import c\n"
        "def f():\n"
        "    from pkg import d\n",
        encoding="utf-8",
    )
    (repo / "src" / "pkg" / "b.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "c.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "d.py").write_text("", encoding="utf-8")

    idx = build_module_index(repo, ["src"])
    g, stats = build_graph(repo, idx)

    assert set(g.nodes) == {"pkg", "pkg.a", "pkg.b", "pkg.c", "pkg.d"}
    assert sorted(g.edges) == [("pkg.a", "pkg.b"), ("pkg.a", "pkg.d")]
    assert g["pkg.a"]["pkg.b"]["lazy"] is False
    assert g["pkg.a"]["pkg.d"]["lazy"] is True
    assert ("pkg.a", "pkg.a") not in g.edges
    assert stats.typing_only_excluded == 1


def test_delta_with_pure_rename_produces_no_added_or_removed_edges(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "src" / "pkg").mkdir(parents=True)
        (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (root / "src" / "pkg" / "core.py").write_text("", encoding="utf-8")

    (base / "src" / "pkg" / "old_mod.py").write_text("from pkg import core\n", encoding="utf-8")
    (base / "src" / "pkg" / "caller.py").write_text("from pkg import old_mod\n", encoding="utf-8")

    (head / "src" / "pkg" / "new_mod.py").write_text("from pkg import core\n", encoding="utf-8")
    (head / "src" / "pkg" / "caller.py").write_text("from pkg import new_mod\n", encoding="utf-8")

    base_idx = build_module_index(base, ["src"])
    head_idx = build_module_index(head, ["src"])
    g_base, _ = build_graph(base, base_idx)
    g_head, _ = build_graph(head, head_idx)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["src/pkg/caller.py", "src/pkg/new_mod.py"],
        languages={".py": 2},
        file_details=[
            ChangedFile(path="src/pkg/caller.py", status="M"),
            ChangedFile(path="src/pkg/new_mod.py", old_path="src/pkg/old_mod.py", status="R"),
        ],
    )
    rmap = rename_map_from_pr(pr, base_idx, head_idx)
    assert rmap == {"pkg.old_mod": "pkg.new_mod"}

    d = delta(g_base, g_head, rename_map=rmap)
    assert d.added == ()
    assert d.removed == ()
    assert d.new_cycles == ()
    assert d.new_sccs == ()
