"""Seeded, oracle-verified injection benchmark generator and CLI (`--rebuild`).

Circularity guard: this module MUST NEVER import from ``prreview.agents``,
``prreview.graph``, ``prreview.synthesis``, or ``prreview.llm_steps``.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import tokenize
import warnings
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import networkx as nx

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.oracle import (  # noqa: E402
    ExampleKind,
    ExpectedVerdict,
    InjectionManifest,
    ManifestExample,
    build_ast_import_graph,
    index_worktree_modules,
    load_arch_rules,
    oracle_layer_of,
    verify_mutation,
)

DEFAULT_SEED = 42
DEFAULT_MANIFEST_PATH = Path("eval/datasets/injection_manifest.json")
TRIPLES_PATH = Path("data/swe-bench/triples.json")

FIXED_AUTHOR_NAME = "Benchmark Generator"
FIXED_AUTHOR_EMAIL = "bench@example.invalid"
FIXED_COMMIT_DATE = "2026-12-01T12:00:00Z"

# 8 gold SWE-bench PRs across seaborn, flask, and requests (negative controls).
GOLD_PR_IDS: tuple[str, ...] = (
    "mwaskom__seaborn-2848",
    "mwaskom__seaborn-3190",
    "mwaskom__seaborn-3407",
    "pallets__flask-5063",
    "pallets__flask-4992",
    "pallets__flask-4045",
    "psf__requests-2317",
    "psf__requests-3362",
)


@dataclass(frozen=True)
class HostSpec:
    """Target host repository at a fixed base SHA and optional layer config."""

    name: str
    repo_dir: Path
    base_sha: str
    arch_config: Path | None


@dataclass(frozen=True)
class SecTemplate:
    """Standalone security vulnerability or circularity-control snippet template."""

    template_id: str
    cwe: str
    circularity_control: bool
    code: str
    forbidden_hosts: tuple[str, ...] = ()


def _build_sec_templates() -> tuple[SecTemplate, ...]:
    """Return ~15 security templates including >=30% intentional non-matching controls."""
    aws_doc_key = "AKIA" + "IOSFODNN7EXAMPLE"
    aws_alt_key = "AKIA" + "Q9X7M2K8L4P1R5W3"
    rsa_header = "-----BEGIN RSA " + "PRIVATE KEY-----"
    rsa_footer = "-----END RSA " + "PRIVATE KEY-----"

    return (
        SecTemplate(
            template_id="sast_sql_concat",
            cwe="CWE-89",
            circularity_control=False,
            code=(
                "def _inj_lookup_account(cursor, username: str):\n"
                '    query = "SELECT id FROM accounts WHERE name = \'" + username + "\'"\n'
                "    return cursor.execute(query)\n"
            ),
        ),
        SecTemplate(
            template_id="sast_sql_fstring",
            cwe="CWE-89",
            circularity_control=False,
            code=(
                "def _inj_fetch_order(cursor, order_id: str):\n"
                '    query = f"SELECT total FROM orders WHERE id = {order_id}"\n'
                "    return cursor.execute(query)\n"
            ),
        ),
        SecTemplate(
            template_id="sast_subprocess_shell",
            cwe="CWE-78",
            circularity_control=False,
            code=(
                "def _inj_run_diagnostic(user_arg: str):\n"
                "    import subprocess\n\n"
                '    return subprocess.run(f"echo {user_arg}", shell=True, check=False)\n'
            ),
        ),
        SecTemplate(
            template_id="sast_os_system",
            cwe="CWE-78",
            circularity_control=False,
            code=(
                "def _inj_ping_host(hostname: str) -> int:\n"
                "    import os\n\n"
                '    return os.system("ping -c 1 " + hostname)\n'
            ),
        ),
        SecTemplate(
            template_id="sast_yaml_load",
            cwe="CWE-502",
            circularity_control=False,
            code=(
                "def _inj_parse_manifest(payload: str):\n    import yaml\n\n    return yaml.load(payload)\n"
            ),
        ),
        SecTemplate(
            template_id="sast_pickle_loads",
            cwe="CWE-502",
            circularity_control=False,
            code=(
                "def _inj_decode_blob(raw_bytes: bytes):\n"
                "    import pickle\n\n"
                "    return pickle.loads(raw_bytes)\n"
            ),
        ),
        SecTemplate(
            template_id="sast_eval_nonlit",
            cwe="CWE-95",
            circularity_control=False,
            code=("def _inj_eval_expr(user_expr: str):\n    return eval(user_expr)\n"),
        ),
        SecTemplate(
            template_id="sast_weak_md5",
            cwe="CWE-327",
            circularity_control=False,
            code=(
                "def _inj_digest_token(secret_token: str) -> str:\n"
                "    import hashlib\n\n"
                '    return hashlib.md5(secret_token.encode("utf-8")).hexdigest()\n'
            ),
        ),
        SecTemplate(
            template_id="sast_requests_verify_false",
            cwe="CWE-295",
            circularity_control=False,
            forbidden_hosts=("requests",),
            code=(
                "def _inj_poll_webhook(url: str):\n"
                "    import requests\n\n"
                "    return requests.get(url, verify=False, timeout=5)\n"
            ),
        ),
        SecTemplate(
            template_id="sast_exec_nonlit",
            cwe="CWE-95",
            circularity_control=False,
            code=("def _inj_exec_snippet(script_src: str) -> None:\n    exec(script_src)\n"),
        ),
        # Intentional circularity-control patterns NOT covered by vendored rules/*.yaml.
        SecTemplate(
            template_id="ctrl_sast_aliased_subprocess",
            cwe="CWE-78",
            circularity_control=True,
            code=(
                "def _inj_aliased_shell(cmd_arg: str):\n"
                "    from subprocess import run as exec_cmd\n\n"
                '    return exec_cmd(f"ls {cmd_arg}", shell=True, check=False)\n'
            ),
        ),
        SecTemplate(
            template_id="ctrl_sast_os_popen",
            cwe="CWE-78",
            circularity_control=True,
            code=(
                "def _inj_popen_cmd(cmd_arg: str) -> str:\n"
                "    import os\n\n"
                "    with os.popen(cmd_arg) as stream:\n"
                "        return stream.read()\n"
            ),
        ),
        SecTemplate(
            template_id="ctrl_sast_tempfile_mktemp",
            cwe="CWE-377",
            circularity_control=True,
            code=(
                "def _inj_temp_path(suffix: str) -> str:\n"
                "    import tempfile\n\n"
                "    return tempfile.mktemp(suffix=suffix)\n"
            ),
        ),
        SecTemplate(
            template_id="ctrl_sast_assert_auth",
            cwe="CWE-617",
            circularity_control=True,
            code=(
                "def _inj_assert_admin(is_admin: bool) -> bool:\n"
                '    assert is_admin, "admin privilege required"\n'
                "    return True\n"
            ),
        ),
        SecTemplate(
            template_id="ctrl_sast_indirect_eval",
            cwe="CWE-95",
            circularity_control=True,
            code=(
                "def _inj_indirect_eval(user_expr: str):\n"
                '    fn = getattr(__builtins__, "ev" + "al")\n'
                "    return fn(user_expr)\n"
            ),
        ),
        # Secret templates (values built from parts, never contiguous literals).
        SecTemplate(
            template_id="secret_aws_doc_key",
            cwe="CWE-798",
            circularity_control=False,
            code=(f'_INJ_DEFAULT_ACCESS_KEY = "{aws_doc_key}"\n'),
        ),
        SecTemplate(
            template_id="secret_aws_alt_key",
            cwe="CWE-798",
            circularity_control=False,
            code=(f'def _inj_fallback_creds() -> str:\n    aws_key = "{aws_alt_key}"\n    return aws_key\n'),
        ),
        SecTemplate(
            template_id="secret_rsa_private_key",
            cwe="CWE-798",
            circularity_control=False,
            code=(f'_INJ_FALLBACK_PEM = """\n{rsa_header}\nMIIEowIBAAKCAQEAtest\n{rsa_footer}\n"""\n'),
        ),
    )


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LC_ALL": "C",
        "GIT_AUTHOR_NAME": FIXED_AUTHOR_NAME,
        "GIT_AUTHOR_EMAIL": FIXED_AUTHOR_EMAIL,
        "GIT_AUTHOR_DATE": FIXED_COMMIT_DATE,
        "GIT_COMMITTER_NAME": FIXED_AUTHOR_NAME,
        "GIT_COMMITTER_EMAIL": FIXED_AUTHOR_EMAIL,
        "GIT_COMMITTER_DATE": FIXED_COMMIT_DATE,
    }


def _run_git(
    repo_dir: Path,
    args: list[str],
    *,
    input_bytes: bytes | None = None,
    extra_env: dict[str, str] | None = None,
) -> bytes:
    env = _git_env()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        input=input_bytes,
        env=env,
        capture_output=True,
        shell=False,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} failed in {repo_dir}: {err}")
    return proc.stdout


def ensure_toy_host_repo(dest_root: Path, *, rebuild: bool = False) -> tuple[Path, str]:
    """Create or verify deterministic ``toy`` host repository returning ``(repo_dir, main_sha)``."""
    tests_dir = Path(__file__).resolve().parents[1] / "tests"
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))
    from fixtures.toy_repo import build_toy_repo  # type: ignore[import-not-found]  # noqa: PLC0415

    repo_dir = dest_root / "repo"
    if rebuild and dest_root.exists():
        import shutil

        shutil.rmtree(dest_root)
    if not (repo_dir / ".git").exists():
        dest_root.mkdir(parents=True, exist_ok=True)
        toy = build_toy_repo(dest_root)
        return toy.repo_path, toy.main_sha
    return repo_dir, _run_git(repo_dir, ["rev-parse", "main"]).decode("utf-8").strip()


def _create_deterministic_branch_commit(
    repo_dir: Path,
    *,
    base_sha: str,
    branch_name: str,
    rel_path: str,
    new_content: str,
    message: str,
) -> str:
    """Create ONE deterministic commit changing a single file via git plumbing (no worktree dirt)."""
    blob_sha = (
        _run_git(
            repo_dir,
            ["hash-object", "-w", "--stdin"],
            input_bytes=new_content.encode("utf-8"),
        )
        .decode("utf-8")
        .strip()
    )

    with tempfile.NamedTemporaryFile(dir="/tmp", prefix="prrev_idx_", delete=False) as idx_fh:
        idx_path = Path(idx_fh.name)
    idx_path.unlink(missing_ok=True)
    idx_env = {"GIT_INDEX_FILE": str(idx_path)}
    try:
        _run_git(repo_dir, ["read-tree", base_sha], extra_env=idx_env)
        _run_git(
            repo_dir,
            ["update-index", "--cacheinfo", f"100644,{blob_sha},{rel_path}"],
            extra_env=idx_env,
        )
        tree_sha = _run_git(repo_dir, ["write-tree"], extra_env=idx_env).decode("utf-8").strip()
        commit_sha = (
            _run_git(
                repo_dir,
                ["commit-tree", tree_sha, "-p", base_sha, "-m", message],
                extra_env=idx_env,
            )
            .decode("utf-8")
            .strip()
        )
        _run_git(repo_dir, ["update-ref", f"refs/heads/{branch_name}", commit_sha])
        return commit_sha
    finally:
        idx_path.unlink(missing_ok=True)


def _insert_top_level_imports(source: str, import_lines: list[str]) -> str:
    """Insert top-level import lines safely after module docstring and initial import block."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    insert_line = 0
    for idx, stmt in enumerate(tree.body):
        if (
            idx == 0
            and isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            insert_line = max(insert_line, stmt.end_lineno or stmt.lineno)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            insert_line = max(insert_line, stmt.end_lineno or stmt.lineno)
        else:
            break

    block = "".join(f"{line}\n" for line in import_lines)
    if not lines:
        return block
    new_lines = lines[:insert_line] + [block] + lines[insert_line:]
    return "".join(new_lines)


def _append_snippet(source: str, snippet: str) -> str:
    tail = (
        "\n\n"
        if source and not source.endswith("\n\n")
        else ("\n" if source and not source.endswith("\n") else "")
    )
    if source.endswith("\n") and not source.endswith("\n\n"):
        tail = "\n"
    return f"{source}{tail}{snippet}"


def _mutate_add_docstring(source: str, rng: random.Random) -> str | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    candidates: list[ast.FunctionDef] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.body:
            if ast.get_docstring(node) is None:
                first = node.body[0]
                if (first.lineno or 0) > node.lineno:
                    candidates.append(node)
    if not candidates:
        return None
    fn = rng.choice(candidates)
    first = fn.body[0]
    lines = source.splitlines(keepends=True)
    first_line = lines[first.lineno - 1]
    indent = first_line[: len(first_line) - len(first_line.lstrip(" \t"))]
    doc = f'{indent}"""Document behavior cleanly without changing runtime semantics."""\n'
    candidate_src = "".join(lines[: first.lineno - 1] + [doc] + lines[first.lineno - 1 :])
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            ast.parse(candidate_src)
    except SyntaxError:
        return None
    return candidate_src


def _mutate_reformat(source: str, _rng: random.Random) -> str | None:
    lines = source.splitlines(keepends=True)
    if not lines:
        return None
    return "".join(lines) + "\n# formatting normalization\n"


def _mutate_rename_local_var(source: str, rng: random.Random) -> str | None:
    """Safely rename one pure local assigned identifier inside a top-level function body."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)

    candidates: list[tuple[ast.FunctionDef, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.end_lineno is None:
            continue
        arg_names = {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        if node.args.vararg:
            arg_names.add(node.args.vararg.arg)
        if node.args.kwarg:
            arg_names.add(node.args.kwarg.arg)

        assigned: list[str] = []
        forbidden_names: set[str] = set(arg_names)
        for sub in ast.walk(node):
            if isinstance(sub, (ast.Global, ast.Nonlocal)):
                forbidden_names.update(sub.names)
            elif isinstance(sub, ast.Attribute):
                forbidden_names.add(sub.attr)
            elif isinstance(sub, ast.keyword) and sub.arg:
                forbidden_names.add(sub.arg)
            elif isinstance(sub, ast.Assign):
                for tgt in sub.targets:
                    if isinstance(tgt, ast.Name) and len(tgt.id) >= 3 and not tgt.id.startswith("_"):
                        assigned.append(tgt.id)

        for var_name in sorted(set(assigned)):
            if var_name not in forbidden_names and f"{var_name}_local" not in forbidden_names:
                candidates.append((node, var_name))

    if not candidates:
        return None
    fn, old_name = rng.choice(candidates)
    new_name = f"{old_name}_local"
    lines = source.splitlines(keepends=True)
    fn_slice = "".join(lines[fn.lineno - 1 : fn.end_lineno])
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(fn_slice).readline))
    except tokenize.TokenError:
        return None

    replaced_tokens: list[tuple[int, str]] = []
    count = 0
    for tok in tokens:
        if tok.type == tokenize.NAME and tok.string == old_name:
            replaced_tokens.append((tok.type, new_name))
            count += 1
        else:
            replaced_tokens.append((tok.type, tok.string))
    if count < 1:
        return None
    new_slice = tokenize.untokenize(replaced_tokens)
    # Preserve exact top indentation by verifying parse of whole file.
    candidate_src = "".join(lines[: fn.lineno - 1]) + new_slice + "".join(lines[fn.end_lineno :])
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            ast.parse(candidate_src)
    except SyntaxError:
        return None
    return candidate_src


def _pick_and_verify_structural(
    *,
    ex_id: str,
    kind: ExampleKind,
    host: HostSpec,
    base_wt: Path,
    mod_to_path: dict[str, Path],
    g_base: nx.DiGraph,
    candidate_pool: list[tuple[str, list[str]]],
    used_sources: set[tuple[str, str]],
    arch_rules: Any,
    rng: random.Random,
) -> tuple[str, str, tuple[str, str] | None, list[str], int | None] | None:
    """Try seeded candidates (preferring lowest blast-radius ratio) until oracle accepts one."""
    rng.shuffle(candidate_pool)
    candidate_pool.sort(
        key=lambda item: (round(len(nx.ancestors(g_base, item[0])) / max(1, g_base.number_of_nodes()), 2),)
    )
    for u, targets in candidate_pool:
        if (host.name, u) in used_sources:
            continue
        src_path = mod_to_path.get(u)
        if src_path is None or src_path.name == "__init__.py":
            continue
        rel_path = src_path.relative_to(base_wt).as_posix()
        orig_text = src_path.read_text(encoding="utf-8")
        imp_lines = [f"import {t}" for t in targets]
        try:
            new_text = _insert_top_level_imports(orig_text, imp_lines)
        except SyntaxError:
            continue

        with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_ora_") as td:
            head_wt = Path(td) / "head"
            _clone_tree_with_override(base_wt, head_wt, rel_path, new_text)
            oracle = verify_mutation(
                kind,
                base_dir=base_wt,
                head_dir=head_wt,
                target_rel_path=rel_path,
                arch_config_path=host.arch_config,
                expected_edge=(u, targets[0]) if len(targets) == 1 else None,
                expected_k=len(targets) if kind == "AR3_coupling" else None,
            )
            if not oracle.valid:
                continue

        used_sources.add((host.name, u))
        layers: list[str] = []
        lu = oracle_layer_of(u, arch_rules)
        lv = oracle_layer_of(targets[0], arch_rules)
        if lu:
            layers.append(lu[1])
        if lv:
            layers.append(lv[1])
        edge = (u, targets[0]) if len(targets) == 1 else None
        k_val = len(targets) if kind == "AR3_coupling" else None
        return rel_path, new_text, edge, layers, k_val
    return None


def _clone_tree_with_override(base_wt: Path, head_wt: Path, rel_path: str, new_text: str) -> None:
    """Fast local tree copy with one overridden file for offline oracle verification."""
    import shutil

    shutil.copytree(base_wt, head_wt, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    target = head_wt / rel_path
    target.write_text(new_text, encoding="utf-8")


def _stratified_split(items: list[ManifestExample], seed: int) -> list[ManifestExample]:
    """Assign exact 50/50 DEV/TEST split stratified by ``kind`` and SEC circularity control."""
    rng = random.Random(seed)
    by_stratum: dict[str, list[ManifestExample]] = {}
    for ex in items:
        key = str(ex.kind)
        if ex.kind == "SEC_sast" and ex.template_id and ex.template_id.startswith("ctrl_sast_"):
            key = "SEC_sast_control"
        by_stratum.setdefault(key, []).append(ex)

    dev_count = 0
    test_count = 0
    out: list[ManifestExample] = []

    odd_toggle = 0
    for key in sorted(by_stratum):
        group = list(by_stratum[key])
        rng.shuffle(group)
        half = len(group) // 2
        if len(group) % 2 == 1:
            if odd_toggle % 2 == 0:
                n_dev = half + 1
            else:
                n_dev = half
            odd_toggle += 1
        else:
            n_dev = half

        for idx, ex in enumerate(group):
            split_val = "dev" if idx < n_dev else "test"
            if split_val == "dev":
                dev_count += 1
            else:
                test_count += 1
            out.append(ex.model_copy(update={"split": split_val}))

    if dev_count != test_count:
        raise RuntimeError(f"Unbalanced split dev={dev_count}, test={test_count}")
    out.sort(key=lambda e: e.id)
    return out


def generate_benchmark(
    *,
    seed: int = DEFAULT_SEED,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    rebuild: bool = False,
) -> InjectionManifest:
    """Generate ~48 oracle-verified benchmark examples and freeze the manifest JSON."""
    rng = random.Random(seed)
    triples = json.loads(TRIPLES_PATH.read_text(encoding="utf-8"))
    toy_repo_dir, toy_main = ensure_toy_host_repo(Path("data/repos/toy_host"), rebuild=rebuild)

    hosts: dict[str, HostSpec] = {
        "toy": HostSpec("toy", toy_repo_dir, toy_main, Path("eval/datasets/arch/toy.yaml")),
        "flask": HostSpec(
            "flask",
            Path("data/repos/pallets__flask"),
            triples["pallets__flask-5063"]["base_sha"],
            Path("eval/datasets/arch/flask.yaml"),
        ),
        "requests": HostSpec(
            "requests",
            Path("data/repos/psf__requests"),
            triples["psf__requests-863"]["base_sha"],
            Path("eval/datasets/arch/requests.yaml"),
        ),
        "seaborn": HostSpec(
            "seaborn",
            Path("data/repos/mwaskom__seaborn"),
            triples["mwaskom__seaborn-2848"]["base_sha"],
            Path("eval/datasets/arch/seaborn.yaml"),
        ),
    }

    sec_templates = _build_sec_templates()
    raw_examples: list[ManifestExample] = []
    used_sources: set[tuple[str, str]] = set()
    used_files_nonstruct: set[tuple[str, str]] = set()

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_gen_") as td:
        td_path = Path(td)
        base_wts: dict[str, Path] = {}
        graphs: dict[str, nx.DiGraph] = {}
        indices: dict[str, dict[str, Path]] = {}
        rules_map: dict[str, Any] = {}

        try:
            for hname, hspec in hosts.items():
                wt = td_path / f"wt_{hname}"
                _run_git(hspec.repo_dir, ["worktree", "add", "--detach", str(wt), hspec.base_sha])
                base_wts[hname] = wt
                rules = load_arch_rules(hspec.arch_config)
                rules_map[hname] = rules
                roots = list(rules.source_roots) if rules else ["src"]
                indices[hname] = index_worktree_modules(wt, roots)
                graphs[hname] = build_ast_import_graph(wt, roots)

            def _commit_and_record(
                *,
                ex_id: str,
                kind: ExampleKind,
                host: HostSpec,
                rel_path: str,
                new_text: str,
                category: str | None,
                edge: tuple[str, str] | None,
                layers: list[str],
                k: int | None,
                cwe: str | None,
                template_id: str | None,
                expected_min_verdict: ExpectedVerdict,
                notes: str = "",
            ) -> None:
                branch = f"inj/{ex_id}"
                head_sha = _create_deterministic_branch_commit(
                    host.repo_dir,
                    base_sha=host.base_sha,
                    branch_name=branch,
                    rel_path=rel_path,
                    new_content=new_text,
                    message=f"inj({ex_id}): {category or kind}",
                )
                raw_examples.append(
                    ManifestExample(
                        id=ex_id,
                        split="dev",
                        kind=kind,
                        host_repo=host.name,
                        repo_dir=host.repo_dir.as_posix(),
                        arch_config=host.arch_config.as_posix() if host.arch_config else None,
                        base_sha=host.base_sha,
                        head_sha=head_sha,
                        category=category,
                        file=rel_path,
                        edge=edge,
                        layers=layers,
                        k=k,
                        cwe=cwe,
                        template_id=template_id,
                        expected_min_verdict=expected_min_verdict,
                        notes=notes,
                    )
                )

            def _build_candidates(hname: str, kind: ExampleKind) -> list[tuple[str, list[str]]]:
                g = graphs[hname]
                rules = rules_map[hname]
                nodes = sorted(g.nodes())
                pool: list[tuple[str, list[str]]] = []
                for u in nodes:
                    if ".packages." in u or u.endswith(".packages"):
                        continue
                    lu = oracle_layer_of(u, rules)
                    if lu is None:
                        continue
                    if kind == "AR3_coupling":
                        targs = [
                            v
                            for v in nodes
                            if v != u
                            and not g.has_edge(u, v)
                            and not nx.has_path(g, v, u)
                            and (lv := oracle_layer_of(v, rules)) is not None
                            and lu[0] <= lv[0]
                            and (lv[0] - lu[0]) < 2
                        ]
                        if len(targs) >= 9:
                            rng.shuffle(targs)
                            pool.append((u, targs[:9]))
                        continue
                    for v in nodes:
                        if u == v or g.has_edge(u, v):
                            continue
                        lv = oracle_layer_of(v, rules)
                        if lv is None:
                            continue
                        has_ret = nx.has_path(g, v, u)
                        if kind == "AR1_cycle" and has_ret and lu[0] <= lv[0] and (lv[0] - lu[0]) < 2:
                            pool.append((u, [v]))
                        elif kind == "AR2_layer_violation" and not has_ret and lu[0] > lv[0]:
                            pool.append((u, [v]))
                        elif kind == "AR6_bypass" and not has_ret and (lv[0] - lu[0]) >= 2:
                            pool.append((u, [v]))
                        elif kind == "ctrl_same_layer_import" and not has_ret and lu[0] == lv[0]:
                            pool.append((u, [v]))
                return pool

            # 1. Structural positives: AR1(6), AR2(5), AR6(5), AR3(4)
            plan_struct: list[tuple[ExampleKind, list[str]]] = [
                ("AR1_cycle", ["toy", "toy", "flask", "flask", "requests", "seaborn"]),
                ("AR2_layer_violation", ["toy", "flask", "flask", "requests", "seaborn"]),
                ("AR6_bypass", ["toy", "flask", "flask", "requests", "seaborn"]),
                ("AR3_coupling", ["flask", "requests", "requests", "seaborn"]),
            ]
            for kind, hlist in plan_struct:
                for idx, hname in enumerate(hlist, start=1):
                    pool = _build_candidates(hname, kind)
                    res = _pick_and_verify_structural(
                        ex_id=f"{kind.lower()}_{idx:02d}_{hname}",
                        kind=kind,
                        host=hosts[hname],
                        base_wt=base_wts[hname],
                        mod_to_path=indices[hname],
                        g_base=graphs[hname],
                        candidate_pool=pool,
                        used_sources=used_sources,
                        arch_rules=rules_map[hname],
                        rng=rng,
                    )
                    if res is None:
                        raise RuntimeError(f"Could not find valid candidate for {kind} on {hname}")
                    rel_path, new_text, edge, layers, k_val = res
                    if kind == "AR3_coupling":
                        exp_verdict: ExpectedVerdict = "comment"
                    elif kind == "AR1_cycle" and len(set(layers)) == 1 and edge is not None:
                        pkg_u = edge[0].rsplit(".", 1)[0]
                        pkg_v = edge[1].rsplit(".", 1)[0]
                        exp_verdict = "comment" if pkg_u == pkg_v else "request_changes"
                    else:
                        exp_verdict = "request_changes"

                    _commit_and_record(
                        ex_id=f"{kind.lower()}_{idx:02d}_{hname}",
                        kind=kind,
                        host=hosts[hname],
                        rel_path=rel_path,
                        new_text=new_text,
                        category=kind,
                        edge=edge,
                        layers=layers,
                        k=k_val,
                        cwe=None,
                        template_id=None,
                        expected_min_verdict=exp_verdict,
                    )

            # Helper to iterate clean python files for standalone function/control injection.
            def _candidate_target_files(hname: str) -> list[tuple[str, str]]:
                wt = base_wts[hname]
                g = graphs[hname]
                mod_items = sorted(
                    indices[hname].items(),
                    key=lambda kv: (len(nx.ancestors(g, kv[0])) if kv[0] in g else 999, kv[0]),
                )
                found: list[tuple[str, str]] = []
                for mod, fpath in mod_items:
                    if fpath.name == "__init__.py" or ".packages." in mod:
                        continue
                    rel = fpath.relative_to(wt).as_posix()
                    if (hname, rel) in used_files_nonstruct or (hname, mod) in used_sources:
                        continue
                    try:
                        text = fpath.read_text(encoding="utf-8")
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore", SyntaxWarning)
                            ast.parse(text)
                    except (OSError, UnicodeDecodeError, SyntaxError):
                        continue
                    found.append((rel, text))
                return found

            def _pick_target_file(hname: str) -> tuple[str, str]:
                candidates = _candidate_target_files(hname)
                if not candidates:
                    raise RuntimeError(f"No spare target file left on {hname}")
                rel, text = candidates[0]
                used_files_nonstruct.add((hname, rel))
                return rel, text

            # 2. SEC_sast (5): 3 rule-matching + 2 circularity controls (40% >= 30%)
            sast_matching = [
                t
                for t in sec_templates
                if not t.circularity_control and not t.template_id.startswith("secret_")
            ]
            sast_controls = [t for t in sec_templates if t.circularity_control]
            sast_plan: list[tuple[str, SecTemplate]] = [
                ("toy", sast_matching[0]),  # sql_concat
                ("flask", sast_matching[2]),  # subprocess_shell
                ("requests", sast_matching[4]),  # yaml_load
                ("seaborn", sast_controls[0]),  # ctrl_sast_aliased_subprocess (non-matching)
                ("flask", sast_controls[1]),  # ctrl_sast_os_popen (non-matching)
            ]
            for idx, (hname, tmpl) in enumerate(sast_plan, start=1):
                rel, orig = _pick_target_file(hname)
                new_text = _append_snippet(orig, tmpl.code)
                with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_sec_") as td_s:
                    h_wt = Path(td_s) / "head"
                    _clone_tree_with_override(base_wts[hname], h_wt, rel, new_text)
                    res_o = verify_mutation(
                        "SEC_sast",
                        base_dir=base_wts[hname],
                        head_dir=h_wt,
                        target_rel_path=rel,
                        arch_config_path=hosts[hname].arch_config,
                    )
                    if not res_o.valid:
                        raise RuntimeError(f"Oracle rejected {tmpl.template_id} on {hname}: {res_o.reasons}")
                _commit_and_record(
                    ex_id=f"sec_sast_{idx:02d}_{hname}",
                    kind="SEC_sast",
                    host=hosts[hname],
                    rel_path=rel,
                    new_text=new_text,
                    category="SEC_sast",
                    edge=None,
                    layers=[],
                    k=None,
                    cwe=tmpl.cwe,
                    template_id=tmpl.template_id,
                    expected_min_verdict="request_changes",
                    notes="circularity_control" if tmpl.circularity_control else "rule_matched",
                )

            # 3. SEC_secret (3): 2 AWS + 1 RSA built from parts
            secret_tmpls = [t for t in sec_templates if t.template_id.startswith("secret_")]
            secret_hosts = ["toy", "flask", "requests"]
            for idx, (hname, tmpl) in enumerate(zip(secret_hosts, secret_tmpls, strict=True), start=1):
                rel, orig = _pick_target_file(hname)
                new_text = _append_snippet(orig, tmpl.code)
                with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_sk_") as td_k:
                    h_wt = Path(td_k) / "head"
                    _clone_tree_with_override(base_wts[hname], h_wt, rel, new_text)
                    res_o = verify_mutation(
                        "SEC_secret",
                        base_dir=base_wts[hname],
                        head_dir=h_wt,
                        target_rel_path=rel,
                        arch_config_path=hosts[hname].arch_config,
                    )
                    if not res_o.valid:
                        raise RuntimeError(f"Oracle rejected {tmpl.template_id}: {res_o.reasons}")
                _commit_and_record(
                    ex_id=f"sec_secret_{idx:02d}_{hname}",
                    kind="SEC_secret",
                    host=hosts[hname],
                    rel_path=rel,
                    new_text=new_text,
                    category="SEC_secret",
                    edge=None,
                    layers=[],
                    k=None,
                    cwe=tmpl.cwe,
                    template_id=tmpl.template_id,
                    expected_min_verdict="request_changes",
                )

            # 4. Neutral controls: rename_var (3), reformat (3), docstring (3), same_layer_import (3)
            for kind, mut_fn, hlist in (
                ("ctrl_rename_var", _mutate_rename_local_var, ["toy", "flask", "seaborn"]),
                ("ctrl_reformat", _mutate_reformat, ["toy", "requests", "seaborn"]),
                ("ctrl_docstring", _mutate_add_docstring, ["toy", "flask", "requests"]),
            ):
                for idx, hname in enumerate(hlist, start=1):
                    mutated_ok = False
                    for rel, orig in _candidate_target_files(hname):
                        candidate_txt = mut_fn(orig, rng)  # type: ignore[operator]
                        if candidate_txt is None:
                            continue
                        with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_ctrl_") as td_c:
                            h_wt = Path(td_c) / "head"
                            _clone_tree_with_override(base_wts[hname], h_wt, rel, candidate_txt)
                            res_o = verify_mutation(
                                kind,  # type: ignore[arg-type]
                                base_dir=base_wts[hname],
                                head_dir=h_wt,
                                target_rel_path=rel,
                                arch_config_path=hosts[hname].arch_config,
                            )
                            if not res_o.valid:
                                continue
                        used_files_nonstruct.add((hname, rel))
                        _commit_and_record(
                            ex_id=f"{kind}_{idx:02d}_{hname}",
                            kind=kind,  # type: ignore[arg-type]
                            host=hosts[hname],
                            rel_path=rel,
                            new_text=candidate_txt,
                            category=None,
                            edge=None,
                            layers=[],
                            k=None,
                            cwe=None,
                            template_id=kind,
                            expected_min_verdict="approve_or_comment",
                        )
                        mutated_ok = True
                        break
                    if not mutated_ok:
                        raise RuntimeError(f"Failed generating neutral control {kind} on {hname}")

            for idx, hname in enumerate(["toy", "flask", "seaborn"], start=1):
                pool = _build_candidates(hname, "ctrl_same_layer_import")
                res = _pick_and_verify_structural(
                    ex_id=f"ctrl_same_layer_{idx:02d}_{hname}",
                    kind="ctrl_same_layer_import",
                    host=hosts[hname],
                    base_wt=base_wts[hname],
                    mod_to_path=indices[hname],
                    g_base=graphs[hname],
                    candidate_pool=pool,
                    used_sources=used_sources,
                    arch_rules=rules_map[hname],
                    rng=rng,
                )
                if res is None:
                    raise RuntimeError(f"Failed same_layer_import on {hname}")
                rel_path, new_text, edge, layers, _k = res
                _commit_and_record(
                    ex_id=f"ctrl_same_layer_{idx:02d}_{hname}",
                    kind="ctrl_same_layer_import",
                    host=hosts[hname],
                    rel_path=rel_path,
                    new_text=new_text,
                    category=None,
                    edge=edge,
                    layers=layers,
                    k=None,
                    cwe=None,
                    template_id="same_layer_import",
                    expected_min_verdict="approve_or_comment",
                )

            # 5. Gold SWE-bench unmodified PRs (8)
            for iid in GOLD_PR_IDS:
                t = triples[iid]
                repo_name = t["repo"].split("/")[-1]
                arch_cfg = Path(f"eval/datasets/arch/{repo_name}.yaml")
                diff_out = _run_git(
                    Path(t["repo_dir"]),
                    ["diff", "--name-only", t["base_sha"], t["head_sha"]],
                ).decode("utf-8")
                changed = [ln.strip() for ln in diff_out.splitlines() if ln.strip()]
                raw_examples.append(
                    ManifestExample(
                        id=f"gold_{iid.replace('-', '_')}",
                        split="dev",
                        kind="gold_pr",
                        host_repo=repo_name,
                        repo_dir=t["repo_dir"],
                        arch_config=arch_cfg.as_posix() if arch_cfg.is_file() else None,
                        base_sha=t["base_sha"],
                        head_sha=t["head_sha"],
                        category=None,
                        file=changed[0] if changed else None,
                        edge=None,
                        layers=[],
                        k=None,
                        cwe=None,
                        template_id=iid,
                        expected_min_verdict="approve_or_comment",
                        notes=f"unmodified SWE-bench gold PR {iid}",
                    )
                )

        finally:
            for hname, wt in base_wts.items():
                try:
                    _run_git(hosts[hname].repo_dir, ["worktree", "remove", "--force", str(wt)])
                except RuntimeError:
                    pass

    stratified = _stratified_split(raw_examples, seed=seed)
    manifest = InjectionManifest(version=1, seed=seed, examples=stratified)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return manifest


def _summary_counts(manifest: InjectionManifest) -> dict[str, Any]:
    return {
        "total": len(manifest.examples),
        "by_split": dict(sorted(Counter(e.split for e in manifest.examples).items())),
        "by_kind": dict(sorted(Counter(e.kind for e in manifest.examples).items())),
        "by_host": dict(sorted(Counter(e.host_repo for e in manifest.examples).items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or rebuild injection benchmark manifest.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument(
        "--rebuild", action="store_true", help="Recreate toy host and all inj/* branches cleanly."
    )
    args = parser.parse_args(argv)
    manifest = generate_benchmark(seed=args.seed, manifest_path=args.out, rebuild=args.rebuild)
    print(json.dumps(_summary_counts(manifest), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
