"""Tests verifying determinism, AST validity, graph invariants, and ingestion of the toy repo."""

import ast
import json
import subprocess
from pathlib import Path

import networkx as nx
import yaml
from fixtures.toy_repo import TOY_ARCHITECTURE_YAML, ToyRepo, build_toy_repo

from prreview.nodes.ingest import cleanup_worktrees, ingest_local

EXPECTED_BRANCHES = {
    "regress/ar1-cycle",
    "regress/ar2-layer-violation",
    "regress/ar6-bypass",
    "regress/ar3-coupling",
    "regress/ar4-blast-radius",
    "regress/ar5-god-module",
    "regress/ar7-api-break",
    "regress/sec-sql-injection",
    "regress/sec-secret",
    "harmless/rename-local-var",
    "harmless/reformat",
    "harmless/docstring",
    "harmless/same-layer-import",
}


def _git_show(repo: Path, rev: str, rel_path: str) -> str:
    proc = subprocess.run(
        ["git", "show", f"{rev}:{rel_path}"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _git_ls_py(repo: Path, rev: str) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", rev],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line.endswith(".py")]


def _module_name(rel_path: str) -> str | None:
    if not rel_path.startswith("src/myapp/") or not rel_path.endswith(".py"):
        return None
    if rel_path.endswith("/__init__.py"):
        return None
    return rel_path[len("src/") : -len(".py")].replace("/", ".")


def _extract_import_graph(repo: Path, rev: str) -> nx.DiGraph:
    """Test-only AST import extractor for absolute `myapp.*` imports."""
    graph: nx.DiGraph = nx.DiGraph()
    py_files = _git_ls_py(repo, rev)
    modules: dict[str, str] = {}
    for rel_path in py_files:
        mod = _module_name(rel_path)
        if mod is not None:
            modules[rel_path] = mod
            graph.add_node(mod)

    known_modules = set(modules.values())
    for rel_path, src_mod in modules.items():
        tree = ast.parse(_git_show(repo, rev, rel_path), filename=rel_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("myapp."):
                assert node.level == 0, f"Relative import found in {rel_path}"
                if node.module in known_modules:
                    graph.add_edge(src_mod, node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in known_modules:
                        graph.add_edge(src_mod, alias.name)
    return graph


def _layer_index_map() -> dict[str, int]:
    cfg = yaml.safe_load(TOY_ARCHITECTURE_YAML)
    mapping: dict[str, int] = {}
    for idx, layer in enumerate(cfg["layers"]):
        for prefix in layer["modules"]:
            mapping[prefix] = idx
    return mapping


def _layer_of(mod: str, layer_map: dict[str, int]) -> int | None:
    for prefix, idx in layer_map.items():
        if mod == prefix or mod.startswith(prefix + "."):
            return idx
    return None


def test_toy_repo_generation_is_deterministic(tmp_path: Path) -> None:
    first = build_toy_repo(tmp_path / "run1")
    second = build_toy_repo(tmp_path / "run2")

    assert first.main_sha == second.main_sha
    assert first.branches == second.branches
    assert first.expected == second.expected
    assert first.expected_path.read_text(encoding="utf-8") == second.expected_path.read_text(encoding="utf-8")


def test_toy_repo_all_python_files_parse(toy_repo: ToyRepo) -> None:
    for rev in [toy_repo.main_sha, *toy_repo.branches.values()]:
        for rel_path in _git_ls_py(toy_repo.repo_path, rev):
            source = _git_show(toy_repo.repo_path, rev, rel_path)
            ast.parse(source, filename=f"{rev[:8]}:{rel_path}")


def test_toy_repo_main_has_no_cycles_and_no_legacy_usage(toy_repo: ToyRepo) -> None:
    graph = _extract_import_graph(toy_repo.repo_path, toy_repo.main_sha)
    assert list(nx.simple_cycles(graph)) == []
    for _u, v in graph.edges:
        assert not v.startswith("myapp.legacy")

    layer_map = _layer_index_map()
    for u, v in graph.edges:
        lu, lv = _layer_of(u, layer_map), _layer_of(v, layer_map)
        assert lu is not None and lv is not None
        assert lu <= lv, f"Pre-existing upward edge on main: {u} -> {v}"


def test_toy_repo_per_branch_graph_properties(toy_repo: ToyRepo) -> None:
    base_graph = _extract_import_graph(toy_repo.repo_path, toy_repo.main_sha)
    layer_map = _layer_index_map()

    for branch, branch_sha in toy_repo.branches.items():
        head_graph = _extract_import_graph(toy_repo.repo_path, branch_sha)
        cycles = list(nx.simple_cycles(head_graph))
        added_edges = sorted(set(head_graph.edges) - set(base_graph.edges))

        upward_edges = [
            (u, v)
            for (u, v) in added_edges
            if (_l_u := _layer_of(u, layer_map)) is not None
            and (_l_v := _layer_of(v, layer_map)) is not None
            and _l_u > _l_v
        ]
        bypass_edges = [
            (u, v)
            for (u, v) in added_edges
            if (_l_u := _layer_of(u, layer_map)) is not None
            and (_l_v := _layer_of(v, layer_map)) is not None
            and (_l_v - _l_u) > 1
        ]

        if branch == "regress/ar1-cycle":
            assert len(cycles) == 1
            for u, v in added_edges:
                assert _layer_of(u, layer_map) == _layer_of(v, layer_map)
            assert not upward_edges
        else:
            assert cycles == [], f"Unexpected cycle in {branch}: {cycles}"

        if branch == "regress/ar2-layer-violation":
            assert len(upward_edges) == 1
        else:
            assert upward_edges == [], f"Unexpected upward edge in {branch}: {upward_edges}"

        if branch == "regress/ar6-bypass":
            assert len(bypass_edges) == 1
            assert not upward_edges

        if branch == "regress/ar3-coupling":
            assert len(added_edges) == 10
            sources = {u for u, _v in added_edges}
            assert sources == {"myapp.api.serializers"}


def test_toy_repo_blast_radius_calibration(toy_repo: ToyRepo) -> None:
    base_graph = _extract_import_graph(toy_repo.repo_path, toy_repo.main_sha)
    n_modules = base_graph.number_of_nodes()

    for branch, info in toy_repo.expected.items():
        mod = _module_name(info["changed_file"])
        assert mod is not None
        ratio = len(nx.ancestors(base_graph, mod)) / n_modules
        if branch == "regress/ar4-blast-radius":
            assert ratio >= 0.35, f"AR4 ratio too low: {ratio}"
        else:
            assert ratio <= 0.25, f"Non-AR4 branch {branch} ratio too high: {ratio}"


def test_toy_repo_branches_differ_in_one_file_and_ingest_matches(
    toy_repo: ToyRepo,
    tmp_path: Path,
) -> None:
    workdir = tmp_path / "ingest_work"
    created_worktrees: list[Path] = []
    try:
        for branch, branch_sha in toy_repo.branches.items():
            diff_proc = subprocess.run(
                ["git", "diff", "--name-only", f"{toy_repo.main_sha}..{branch_sha}"],
                cwd=toy_repo.repo_path,
                capture_output=True,
                text=True,
                check=True,
            )
            diff_files = [line for line in diff_proc.stdout.splitlines() if line]
            expected_file = toy_repo.expected[branch]["changed_file"]
            assert diff_files == [expected_file]

            ctx = ingest_local(toy_repo.repo_path, toy_repo.main_sha, branch_sha, workdir=workdir)
            created_worktrees.extend([Path(ctx.base_dir), Path(ctx.head_dir)])
            assert ctx.changed_files == [expected_file]
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))


def test_toy_repo_expected_json_covers_all_13_branches(toy_repo: ToyRepo) -> None:
    assert toy_repo.expected_path.is_file()
    loaded = json.loads(toy_repo.expected_path.read_text(encoding="utf-8"))
    assert set(loaded.keys()) == EXPECTED_BRANCHES
    assert set(toy_repo.branches.keys()) == EXPECTED_BRANCHES
    assert len(loaded) == 13


def test_generator_source_does_not_contain_full_aws_key_literal() -> None:
    forbidden_literal = "AKIA" + "IOSFODNN7EXAMPLE"
    generator_src = Path(__file__).parent / "fixtures" / "toy_repo.py"
    assert forbidden_literal not in generator_src.read_text(encoding="utf-8")
