"""Unit tests for Baseline B0 (zero-shot diff) and Phase 6g clean-tree / manifest TEST guards."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.baselines.b0 import (  # noqa: E402
    MAX_DIFF_CHARS,
    B0RawFinding,
    convert_b0_findings,
    run_b0_review,
    truncate_diff,
)
from eval.oracle import InjectionManifest, ManifestExample  # noqa: E402
from eval.run_benchmark import run_benchmark  # noqa: E402
from prreview.llm import FakeLLM, LLMCache  # noqa: E402
from prreview.llm_steps.prompts import DEFENCE_BLOCK  # noqa: E402


def _init_tiny_git_diff_repo(repo_dir: Path) -> tuple[str, str]:
    repo_dir.mkdir(parents=True, exist_ok=True)

    def _git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    _git("init", "-b", "main")
    _git("config", "user.name", "Test")
    _git("config", "user.email", "t@example.invalid")
    (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git("add", "app.py")
    _git("commit", "-m", "base")
    base_sha = _git("rev-parse", "HEAD")

    (repo_dir / "app.py").write_text("import yaml\nyaml.load(data)\n", encoding="utf-8")
    _git("add", "app.py")
    _git("commit", "-m", "head")
    head_sha = _git("rev-parse", "HEAD")
    return base_sha, head_sha


def test_b0_truncation_closed_schema_drops_unknown_files_and_scores(tmp_path: Path) -> None:
    long_diff = "a" * (MAX_DIFF_CHARS + 500)
    capped, trunc = truncate_diff(long_diff, MAX_DIFF_CHARS)
    assert trunc is True
    assert len(capped) <= MAX_DIFF_CHARS
    assert "truncated at 6000 chars" in capped

    raw = [
        B0RawFinding(
            category="SEC_sast",
            file="b/app.py",
            severity="high",
            confidence=0.8,
            reason="unsafe yaml.load",
        ),
        B0RawFinding(
            category="AR2_layer_violation",
            file="hallucinated/other.py",
            severity="high",
            confidence=0.9,
            reason="invented file",
        ),
    ]
    converted, dropped = convert_b0_findings(raw, {"app.py"})
    assert dropped == 1
    assert len(converted) == 1
    assert converted[0].evidence[0].tool == "llm"
    assert converted[0].evidence[0].kind == "llm_claim"

    repo_dir = tmp_path / "repo"
    base_sha, head_sha = _init_tiny_git_diff_repo(repo_dir)

    good_llm = FakeLLM(
        responses=[
            json.dumps(
                {
                    "findings": [
                        {
                            "category": "SEC_sast",
                            "file": "app.py",
                            "severity": "high",
                            "confidence": 0.9,
                            "reason": "Calls yaml.load without SafeLoader.",
                        },
                        {
                            "category": "AR1_cycle",
                            "file": "not_in_diff.py",
                            "severity": "high",
                            "confidence": 0.9,
                            "reason": "Ignored hallucinated file.",
                        },
                    ]
                }
            )
        ]
    )
    out_dir = tmp_path / "b0_out"
    cache = LLMCache(tmp_path / "b0_cache")
    final = run_b0_review(repo_dir, base_sha, head_sha, llm=good_llm, cache=cache, out_dir=out_dir)
    assert final.verdict == "request_changes"
    assert len(final.findings) == 1
    assert final.findings[0].location.path == "app.py"
    assert final.cost["llm_calls"] == 1.0
    assert (out_dir / "final.json").is_file()
    assert DEFENCE_BLOCK in good_llm.calls[0]["system"]
    assert "<untrusted>" in good_llm.calls[0]["user"]

    # Invalid JSON twice -> fallback with empty findings and notice
    bad_llm = FakeLLM(responses=["not-json", '{"findings": [], "extra_bad": 1}'])
    final_fb = run_b0_review(repo_dir, base_sha, head_sha, llm=bad_llm, cache=LLMCache(tmp_path / "bad_c"))
    assert final_fb.findings == []
    assert any("B0 LLM fallback" in n for n in final_fb.notices)


def test_clean_tree_manifest_lock_and_git_commit_ledger(tmp_path: Path) -> None:
    cfg_a = tmp_path / "b1.yaml"
    cfg_a.write_text("run_id: cfg_a\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")
    cfg_b = tmp_path / "a1.yaml"
    cfg_b.write_text("run_id: cfg_b\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")

    manifest_path = tmp_path / "manifest.json"
    ex_test = ManifestExample(
        id="ex_t1",
        split="test",
        kind="ctrl_reformat",
        host_repo="toy",
        repo_dir="data/repos/toy_host/repo",
        base_sha="a" * 40,
        head_sha="b" * 40,
        category=None,
        file="src/a.py",
        expected_min_verdict="approve_or_comment",
    )
    manifest_path.write_text(InjectionManifest(examples=[ex_test]).model_dump_json(), encoding="utf-8")
    ledger = tmp_path / "test_runs.jsonl"
    reports_root = tmp_path / "reports"

    # Dirty git tree refused listing exact files
    with pytest.raises(RuntimeError, match="src/changed.py"):
        run_benchmark(
            config_path=cfg_a,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: ["src/changed.py"],
        )

    # First TEST run succeeds & records git_commit + manifest_hash
    # Use limit=0 so no real git repo needed, testing ledger entry strictly.
    run_benchmark(
        config_path=cfg_a,
        split="test",
        limit=0,
        final_flag=True,
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
        git_dirty_fn=lambda: [],
    )
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [r["status"] for r in rows] == ["started", "completed"]
    assert rows[0]["config_name"] == "cfg_a"
    assert len(rows[0]["git_commit"]) >= 7
    assert len(rows[0]["manifest_hash"]) == 16

    # Changing manifest after first TEST run refuses second TEST config
    manifest_path.write_text(
        InjectionManifest(seed=99, examples=[ex_test]).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="Manifest hash mismatch"):
        run_benchmark(
            config_path=cfg_b,
            split="test",
            limit=0,
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: [],
        )


def test_simulated_crash_resumes_and_mismatch_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated crash ('started' in ledger) resumes remaining examples and refuses commit/config drift."""
    cfg_path = tmp_path / "b1.yaml"
    cfg_path.write_text("run_id: crash_cfg\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")

    e1 = ManifestExample(
        id="t1",
        split="test",
        kind="ctrl_reformat",
        host_repo="toy",
        repo_dir="data/repos/toy_host/repo",
        base_sha="a" * 40,
        head_sha="1" * 40,
        category=None,
        file="src/a.py",
        expected_min_verdict="approve_or_comment",
    )
    e2 = e1.model_copy(update={"id": "t2", "head_sha": "2" * 40})
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(InjectionManifest(examples=[e1, e2]).model_dump_json(), encoding="utf-8")
    ledger = tmp_path / "test_runs.jsonl"
    reports_root = tmp_path / "reports"

    class _FakeFinal:
        verdict = "approve"
        impact_score = 0
        findings: list[object] = []

        def model_dump_json(self) -> str:
            return json.dumps({"verdict": "approve", "impact_score": 0, "findings": [], "cost": {}})

    calls: list[str] = []

    def _crash_on_second(_repo: str, _b: str, head: str, **_kw: object) -> _FakeFinal:
        calls.append(head)
        if head == "2" * 40:
            raise KeyboardInterrupt("simulated mid-run crash")
        return _FakeFinal()

    monkeypatch.setattr("eval.run_benchmark.run_review", _crash_on_second)
    with pytest.raises(KeyboardInterrupt, match="simulated mid-run crash"):
        run_benchmark(
            config_path=cfg_path,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: [],
        )

    started_rows = [
        json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert [r["status"] for r in started_rows] == ["started"]

    # Changing config hash while trying to resume MUST refuse
    bad_cfg = tmp_path / "b1_mod.yaml"
    bad_cfg.write_text(
        "run_id: crash_cfg\nuse_llm: false\nverify: false\nmode: none\nextra: 1\n", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="config hash mismatch"):
        run_benchmark(
            config_path=bad_cfg,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: [],
        )

    # Resume with exact same commit/manifest/config skips t1, runs ONLY t2, marks completed
    calls.clear()

    def _succeed_all(_repo: str, _b: str, head: str, **_kw: object) -> _FakeFinal:
        calls.append(head)
        return _FakeFinal()

    monkeypatch.setattr("eval.run_benchmark.run_review", _succeed_all)
    run_benchmark(
        config_path=cfg_path,
        split="test",
        final_flag=True,
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
        git_dirty_fn=lambda: [],
    )
    assert calls == ["2" * 40]
    done_rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [r["status"] for r in done_rows] == ["started", "completed"]

    # Completed config can NEVER run again
    with pytest.raises(RuntimeError, match="already completed"):
        run_benchmark(
            config_path=cfg_path,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: [],
        )


def test_real_git_repo_ignores_test_artifacts_and_refuses_untracked_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a real temporary git repo, two sequential TEST configs succeed despite outputs of the first."""
    repo = tmp_path / "clone"
    target_repo = tmp_path / "target_pr"
    base_sha, head_sha = _init_tiny_git_diff_repo(target_repo)

    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], check=True, capture_output=True
    )

    (repo / "eval" / "configs").mkdir(parents=True)
    (repo / "eval" / "datasets").mkdir(parents=True)
    cfg1 = repo / "eval" / "configs" / "c1.yaml"
    cfg2 = repo / "eval" / "configs" / "c2.yaml"
    cfg3 = repo / "eval" / "configs" / "c3.yaml"
    cfg1.write_text("run_id: seq_c1\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")
    cfg2.write_text("run_id: seq_c2\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")
    cfg3.write_text("run_id: seq_c3\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")

    ex_test = ManifestExample(
        id="seq_01",
        split="test",
        kind="ctrl_reformat",
        host_repo="tiny",
        repo_dir=str(target_repo),
        base_sha=base_sha,
        head_sha=head_sha,
        category=None,
        file="app.py",
        expected_min_verdict="approve_or_comment",
    )
    manifest_path = repo / "eval" / "datasets" / "injection_manifest.json"
    manifest_path.write_text(InjectionManifest(examples=[ex_test]).model_dump_json(), encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "clean base"], check=True, capture_output=True)

    class _FakeFinal:
        verdict = "approve"
        impact_score = 0
        findings: list[object] = []

        def model_dump_json(self) -> str:
            return json.dumps({"verdict": "approve", "impact_score": 0, "findings": [], "cost": {}})

    monkeypatch.setattr("eval.run_benchmark.run_review", lambda *_a, **_kw: _FakeFinal())

    reports_root = repo / "reports" / "eval"
    ledger = repo / "eval" / "datasets" / "test_runs.jsonl"

    # Config 1 writes reports/ and test_runs.jsonl inside clone; also create eval/results/ artifact.
    run_benchmark(
        config_path=cfg1,
        split="test",
        final_flag=True,
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
        repo_root=repo,
    )
    (repo / "eval" / "results").mkdir(parents=True, exist_ok=True)
    (repo / "eval" / "results" / "summary.md").write_text("# summary\n", encoding="utf-8")

    # Config 2 MUST succeed without clean-tree error despite reports/, eval/results/, and test_runs.jsonl!
    run_benchmark(
        config_path=cfg2,
        split="test",
        final_flag=True,
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
        repo_root=repo,
    )

    # Now add a stray untracked file -> Config 3 MUST be refused listing that exact file!
    (repo / "stray_debug.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="stray_debug.py"):
        run_benchmark(
            config_path=cfg3,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            repo_root=repo,
        )
