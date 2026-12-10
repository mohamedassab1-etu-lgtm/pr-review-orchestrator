"""Tests for Phase 5b independent benchmark oracle, manifest schema, split, and rebuild determinism."""

from __future__ import annotations

import ast
import subprocess
import sys
from collections import Counter
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.make_injections import (  # noqa: E402
    _create_deterministic_branch_commit,
    ensure_toy_host_repo,
    generate_benchmark,
)
from eval.oracle import InjectionManifest, verify_mutation  # noqa: E402


def test_import_independence_guard() -> None:
    forbidden_prefixes = (
        "prreview.agents",
        "prreview.graph",
        "prreview.synthesis",
        "prreview.llm_steps",
    )
    for mod_path in (Path("eval/oracle.py"), Path("eval/make_injections.py")):
        tree = ast.parse(mod_path.read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        for name in imported:
            assert not name.startswith(forbidden_prefixes), (
                f"{mod_path} must stay independent of detectors/orchestrator, found import {name!r}"
            )


def test_oracle_accepts_valid_and_rejects_double_regressions(tmp_path: Path) -> None:
    arch = tmp_path / "arch.yaml"
    arch.write_text(
        """
source_roots: ["src"]
layers:
  - {name: top, modules: ["pkg.top"]}
  - {name: mid, modules: ["pkg.mid", "pkg.mid2"]}
  - {name: low, modules: ["pkg.low"]}
""",
        encoding="utf-8",
    )

    def _setup_pair() -> tuple[Path, Path]:
        b = tmp_path / f"base_{len(list(tmp_path.iterdir()))}"
        h = tmp_path / f"head_{len(list(tmp_path.iterdir()))}"
        for r in (b, h):
            (r / "src" / "pkg").mkdir(parents=True)
            (r / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (r / "src" / "pkg" / "top.py").write_text("from pkg import mid\n", encoding="utf-8")
            (r / "src" / "pkg" / "mid.py").write_text("from pkg import low\n", encoding="utf-8")
            (r / "src" / "pkg" / "mid2.py").write_text("def m2(): return 2\n", encoding="utf-8")
            (r / "src" / "pkg" / "low.py").write_text("def l(): return 1\n", encoding="utf-8")
        return b, h

    # 1. Valid AR2 upward violation (mid2 -> top, no cycle because top does not reach mid2)
    b1, h1 = _setup_pair()
    (h1 / "src" / "pkg" / "mid2.py").write_text("from pkg import top\ndef m2(): return 2\n", encoding="utf-8")
    r_ar2 = verify_mutation(
        "AR2_layer_violation",
        base_dir=b1,
        head_dir=h1,
        target_rel_path="src/pkg/mid2.py",
        arch_config_path=arch,
        expected_edge=("pkg.mid2", "pkg.top"),
    )
    assert r_ar2.valid, r_ar2.reasons

    # 2. Double regression (low -> top creates BOTH AR2 upward AND AR1 cycle low->top->mid->low)
    b2, h2 = _setup_pair()
    (h2 / "src" / "pkg" / "low.py").write_text("from pkg import top\ndef l(): return 1\n", encoding="utf-8")
    r_both_as_ar1 = verify_mutation(
        "AR1_cycle",
        base_dir=b2,
        head_dir=h2,
        target_rel_path="src/pkg/low.py",
        arch_config_path=arch,
        expected_edge=("pkg.low", "pkg.top"),
    )
    assert not r_both_as_ar1.valid
    r_both_as_ar2 = verify_mutation(
        "AR2_layer_violation",
        base_dir=b2,
        head_dir=h2,
        target_rel_path="src/pkg/low.py",
        arch_config_path=arch,
        expected_edge=("pkg.low", "pkg.top"),
    )
    assert not r_both_as_ar2.valid

    # 3. Broken syntax rejected
    b3, h3 = _setup_pair()
    (h3 / "src" / "pkg" / "low.py").write_text("def broken(:\n", encoding="utf-8")
    r_syn = verify_mutation(
        "ctrl_docstring",
        base_dir=b3,
        head_dir=h3,
        target_rel_path="src/pkg/low.py",
        arch_config_path=arch,
    )
    assert not r_syn.valid and not r_syn.parse_ok


def test_manifest_schema_stratification_circularity_and_determinism(tmp_path: Path) -> None:
    manifest_path = Path("eval/datasets/injection_manifest.json")
    raw_bytes = manifest_path.read_bytes()
    manifest = InjectionManifest.model_validate_json(raw_bytes)
    assert manifest.seed == 42
    assert len(manifest.examples) == 48

    splits = Counter(e.split for e in manifest.examples)
    assert splits == {"dev": 24, "test": 24}

    sast_examples = [e for e in manifest.examples if e.kind == "SEC_sast"]
    ctrl_sast = [e for e in sast_examples if e.notes == "circularity_control"]
    assert len(sast_examples) == 5
    assert len(ctrl_sast) / len(sast_examples) >= 0.30
    assert Counter(e.split for e in ctrl_sast) == {"dev": 1, "test": 1}

    # Stratified kind parity (each stratum differs by at most 1 across splits)
    kinds = {e.kind for e in manifest.examples}
    for kind in kinds:
        c = Counter(e.split for e in manifest.examples if e.kind == kind)
        assert abs(c["dev"] - c["test"]) <= 1, f"Unbalanced split for {kind}: {c}"

    # No hardcoded contiguous AWS example secret literal in generator source
    gen_src = Path("eval/make_injections.py").read_text(encoding="utf-8")
    assert "AKIA" + "IOSFODNN7EXAMPLE" not in gen_src

    # Determinism check across fresh run to tmp path
    out2 = tmp_path / "manifest_det.json"
    generate_benchmark(seed=42, manifest_path=out2, rebuild=False)
    assert out2.read_bytes() == raw_bytes


def test_rebuild_recreates_identical_shas_on_3_examples(tmp_path: Path) -> None:
    manifest = InjectionManifest.model_validate_json(
        Path("eval/datasets/injection_manifest.json").read_bytes()
    )
    toy_examples = [e for e in manifest.examples if e.host_repo == "toy" and e.category is not None][:3]
    assert len(toy_examples) == 3

    clean_toy_root = tmp_path / "clean_toy"
    repo_dir, clean_main = ensure_toy_host_repo(clean_toy_root, rebuild=True)
    assert clean_main == toy_examples[0].base_sha

    # Recreate exact same 3 head SHAs from the clean clone using the recorded blob content.
    orig_toy_repo = Path("data/repos/toy_host/repo")
    for ex in toy_examples:
        assert ex.file is not None
        show = subprocess.run(
            ["git", "-C", str(orig_toy_repo), "show", f"{ex.head_sha}:{ex.file}"],
            capture_output=True,
            text=True,
            check=True,
        )
        rebuilt_sha = _create_deterministic_branch_commit(
            repo_dir,
            base_sha=clean_main,
            branch_name=f"inj/{ex.id}",
            rel_path=ex.file,
            new_content=show.stdout,
            message=f"inj({ex.id}): {ex.category or ex.kind}",
        )
        assert rebuilt_sha == ex.head_sha, f"Rebuild SHA mismatch for {ex.id}"
