"""Workflow, concurrency, failure-policy, CLI, 13-branch exit, and integration tests (Phase 4e)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fixtures.toy_repo import ToyRepo
from typer.testing import CliRunner

from prreview.cli import app
from prreview.config import load_settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import FakeLLM, OllamaLLM
from prreview.nodes.ingest import cleanup_worktrees
from prreview.observability.budget import BudgetGuard
from prreview.sandbox import DockerUnavailable
from prreview.schemas import AgentName, AgentReport, FinalReview, PRContext

_EXPECTED_13_BRANCH_VERDICTS: dict[str, tuple[str, set[str]]] = {
    "harmless/rename-local-var": ("approve", {"DEBT_untested"}),
    "harmless/reformat": ("approve", {"DEBT_untested"}),
    "harmless/docstring": ("approve", {"DEBT_untested"}),
    "harmless/same-layer-import": ("approve", {"DEBT_untested"}),
    "regress/ar1-cycle": ("comment", {"AR1_cycle", "DEBT_untested"}),
    "regress/ar2-layer-violation": ("request_changes", {"AR2_layer_violation", "DEBT_untested"}),
    "regress/ar6-bypass": ("request_changes", {"AR6_bypass", "DEBT_untested"}),
    "regress/ar3-coupling": ("comment", {"AR3_coupling", "DEBT_untested"}),
    "regress/ar4-blast-radius": ("comment", {"AR4_blast_radius", "DEBT_untested"}),
    "regress/ar5-god-module": ("approve", {"DEBT_complexity", "DEBT_untested"}),
    "regress/ar7-api-break": ("approve", {"DEBT_untested"}),
    "regress/sec-sql-injection": ("request_changes", {"SEC_sast", "DEBT_untested"}),
    "regress/sec-secret": ("block", {"SEC_secret", "DEBT_untested"}),
}


def test_parallel_analysts_and_deterministic_json(toy_repo: ToyRepo, tmp_path: Path) -> None:
    workdir = tmp_path / "par_work"
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"

    settings = load_settings(
        env_file=None,
        environ={
            "SANDBOX_MODE": "none",
            "SANDBOX_MAX_PARALLEL": "3",
            "PRREVIEW_WORKDIR": str(workdir),
        },
    )

    barrier = threading.Barrier(3, timeout=3.0)
    entered: list[str] = []
    lock = threading.Lock()

    def concurrent_runner(
        agent_name: AgentName,
        _pr: PRContext,
        _cfg: Path | None,
        _settings: Any,
    ) -> AgentReport:
        with lock:
            entered.append(agent_name)
        barrier.wait()
        return AgentReport(agent=agent_name, status="ok", findings=[], metrics={"sandboxed": 0.0})

    final_bar = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["harmless/docstring"],
        options=ReviewOptions(use_llm=False, sandbox_mode="none", out_dir=out1, cleanup=True),
        settings=settings,
        agent_runner=concurrent_runner,
    )
    assert sorted(entered) == ["debt", "dependency", "security"]
    assert final_bar.verdict == "approve"

    # Two deterministic --no-llm runs give byte-identical final.json once cost.seconds is stripped.
    opts1 = ReviewOptions(use_llm=False, sandbox_mode="none", out_dir=out1, cleanup=True)
    opts2 = ReviewOptions(use_llm=False, sandbox_mode="none", out_dir=out2, cleanup=True)
    run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=opts1,
        settings=settings,
    )
    run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=opts2,
        settings=settings,
    )
    d1 = json.loads((out1 / "final.json").read_text(encoding="utf-8"))
    d2 = json.loads((out2 / "final.json").read_text(encoding="utf-8"))
    d1["cost"]["seconds"] = 0.0
    d2["cost"]["seconds"] = 0.0
    assert json.dumps(d1, sort_keys=True) == json.dumps(d2, sort_keys=True)


def test_failure_policies_and_trace_and_zero_token_clean(
    toy_repo: ToyRepo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workdir = tmp_path / "fail_work"
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )

    # (1) One analyser raises -> status "failed", others present, verdict computed, notice + trace present
    def crash_debt_runner(
        agent_name: AgentName,
        pr: PRContext,
        cfg: Path | None,
        st: Any,
    ) -> AgentReport:
        if agent_name == "debt":
            raise RuntimeError("boom in debt analyser")
        from prreview.sandbox import run_agent_sandboxed

        return run_agent_sandboxed(agent_name, pr, config_path=cfg, settings=st)

    out_crash = tmp_path / "out_crash"
    res_crash = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=ReviewOptions(use_llm=False, sandbox_mode="none", out_dir=out_crash, cleanup=True),
        settings=settings,
        agent_runner=crash_debt_runner,
    )
    assert res_crash.analysts["debt"] == "failed"
    assert res_crash.analysts["dependency"] == "ok"
    assert res_crash.analysts["security"] == "ok"
    assert res_crash.verdict == "comment"
    assert any("debt" in n and "failed" in n for n in res_crash.notices)

    # (6) trace.jsonl has one line per node with its status
    trace_lines = [
        json.loads(line)
        for line in (out_crash / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    nodes_seen = {row["node"]: row["status"] for row in trace_lines}
    assert len(trace_lines) == 9
    assert set(nodes_seen.keys()) == {
        "ingest",
        "plan",
        "dependency",
        "debt",
        "security",
        "join",
        "enrich",
        "verify",
        "synthesize",
    }
    assert nodes_seen["debt"] == "failed"
    assert nodes_seen["synthesize"] == "ok"

    # (2) Invalid LLM JSON twice -> template fallbacks, review complete
    out_bad_llm = tmp_path / "out_bad_llm"
    bad_small = FakeLLM(responses=["not-json-1", "not-json-2"])
    bad_large = FakeLLM(responses=["not-json-3", "not-json-4"])
    res_bad_llm = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=ReviewOptions(use_llm=True, sandbox_mode="none", out_dir=out_bad_llm, cleanup=True),
        settings=settings,
        llm_small=bad_small,
        llm_large=bad_large,
    )
    assert res_bad_llm.verdict == "comment"
    assert res_bad_llm.findings[0].explanation != ""

    # (3) Budget exceeded before enrich -> tools-only with banner and zero LLM calls
    exhausted = BudgetGuard(max_tokens=1, max_seconds=60.0)
    exhausted.record_tokens(1, 0)
    spy_small = FakeLLM(responses=["{}"])
    spy_large = FakeLLM(responses=["{}"])
    out_budget = tmp_path / "out_budget"
    res_budget = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=ReviewOptions(use_llm=True, sandbox_mode="none", out_dir=out_budget, cleanup=True),
        settings=settings,
        llm_small=spy_small,
        llm_large=spy_large,
        budget=exhausted,
    )
    assert spy_small.calls == [] and spy_large.calls == []
    assert res_budget.cost["llm_calls"] == 0.0
    assert any("LLM budget reached" in n for n in res_budget.notices)

    # (4) Oversized PR (> MAX_CHANGED_FILES) -> caps respected with notice
    monkeypatch.setattr("prreview.nodes.ingest.MAX_CHANGED_FILES", 0)
    res_oversized = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/ar1-cycle"],
        options=ReviewOptions(use_llm=False, sandbox_mode="none", cleanup=True),
        settings=settings,
    )
    assert res_oversized.findings == []
    assert any("Ingestion skipped" in n for n in res_oversized.notices)
    monkeypatch.undo()

    # (5) DockerUnavailable in docker mode -> analysts failed, CLI exits 0, never falls back to none
    called_none = False

    def raise_docker_down(*_args: object, **_kwargs: object) -> AgentReport:
        raise DockerUnavailable("Docker daemon offline in test")

    def forbid_none(*_args: object, **_kwargs: object) -> Any:
        nonlocal called_none
        called_none = True
        raise AssertionError("Should never fall back to SANDBOX_MODE=none")

    monkeypatch.setattr("prreview.sandbox._run_container", raise_docker_down)
    monkeypatch.setattr(
        "prreview.sandbox_entry.AGENT_REGISTRY",
        {"dependency": forbid_none, "debt": forbid_none, "security": forbid_none},
    )

    out_cli_docker_down = tmp_path / "cli_docker_down"
    runner = CliRunner()
    cli_down = runner.invoke(
        app,
        [
            "review",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            toy_repo.branches["regress/ar1-cycle"],
            "--mode",
            "docker",
            "--no-llm",
            "--out",
            str(out_cli_docker_down),
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert cli_down.exit_code == 0, cli_down.stderr
    assert called_none is False
    parsed_down = FinalReview.model_validate_json(
        (out_cli_docker_down / "final.json").read_text(encoding="utf-8")
    )
    assert all(st == "failed" for st in parsed_down.analysts.values())
    assert any("failed" in n for n in parsed_down.notices)
    monkeypatch.undo()

    # (7) Clean zero-candidate branch (docs-only commit) -> zero FakeLLM calls
    import subprocess

    clean_repo = tmp_path / "clean_repo"
    subprocess.run(["git", "init", "-b", "main", str(clean_repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(clean_repo), "config", "user.email", "t@e.com"], check=True)
    subprocess.run(["git", "-C", str(clean_repo), "config", "user.name", "Test"], check=True)
    (clean_repo / "README.md").write_text("# v1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(clean_repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(clean_repo), "commit", "-m", "init"], check=True, capture_output=True)
    c_base = subprocess.check_output(["git", "-C", str(clean_repo), "rev-parse", "HEAD"], text=True).strip()
    (clean_repo / "README.md").write_text("# v2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(clean_repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(clean_repo), "commit", "-m", "docs"], check=True, capture_output=True)
    c_head = subprocess.check_output(["git", "-C", str(clean_repo), "rev-parse", "HEAD"], text=True).strip()

    zero_small = FakeLLM(responses=[])
    zero_large = FakeLLM(responses=[])
    res_clean = run_review(
        clean_repo,
        c_base,
        c_head,
        options=ReviewOptions(use_llm=True, sandbox_mode="none", cleanup=True),
        settings=settings,
        llm_small=zero_small,
        llm_large=zero_large,
    )
    assert res_clean.findings == []
    assert res_clean.verdict == "approve"
    assert zero_small.calls == [] and zero_large.calls == []


def test_review_cli_outputs_and_error_handling(toy_repo: ToyRepo, tmp_path: Path) -> None:
    runner = CliRunner()
    workdir = tmp_path / "cli_rev_work"
    out_dir = tmp_path / "cli_rev_out"

    res_block = runner.invoke(
        app,
        [
            "review",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            toy_repo.branches["regress/sec-secret"],
            "--mode",
            "none",
            "--no-llm",
            "--out",
            str(out_dir),
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert res_block.exit_code == 0, res_block.stderr
    assert "# PR Review: BLOCK" in res_block.stdout
    assert (out_dir / "final.json").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "trace.jsonl").is_file()
    assert "AKIA" + "IOSFODNN7EXAMPLE" not in res_block.stdout

    # --json outputs FinalReview JSON
    out_json = tmp_path / "cli_rev_json"
    res_json = runner.invoke(
        app,
        [
            "review",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            toy_repo.branches["regress/ar1-cycle"],
            "--mode",
            "none",
            "--no-llm",
            "--json",
            "--out",
            str(out_json),
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert res_json.exit_code == 0, res_json.stderr
    parsed = FinalReview.model_validate_json(res_json.stdout)
    assert parsed.verdict == "comment"

    # Bad SHA exits 1 with one single-line Error on stderr
    bad = runner.invoke(
        app,
        [
            "review",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            "--badsha",
            "--head",
            toy_repo.branches["regress/ar1-cycle"],
            "--mode",
            "none",
            "--workdir",
            str(workdir),
        ],
    )
    assert bad.exit_code == 1
    assert bad.stdout == ""
    assert bad.stderr.strip().startswith("Error: ")
    assert len(bad.stderr.strip().splitlines()) == 1


def test_run_review_exit_test_all_13_toy_branches(toy_repo: ToyRepo, tmp_path: Path) -> None:
    workdir = tmp_path / "rev_13_work"
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    assert set(toy_repo.branches.keys()) == set(_EXPECTED_13_BRANCH_VERDICTS.keys())

    for branch, branch_sha in sorted(toy_repo.branches.items()):
        expected_verdict, expected_cats = _EXPECTED_13_BRANCH_VERDICTS[branch]
        out_dir = tmp_path / "outs" / branch.replace("/", "_")
        final = run_review(
            toy_repo.repo_path,
            toy_repo.main_sha,
            branch_sha,
            options=ReviewOptions(use_llm=False, sandbox_mode="none", out_dir=out_dir, cleanup=True),
            settings=settings,
        )
        got_cats = {f.category for f in final.findings}
        assert got_cats == expected_cats, f"{branch}: expected {expected_cats}, got {got_cats}"
        assert final.verdict == expected_verdict, (
            f"{branch}: expected {expected_verdict}, got {final.verdict} (impact={final.impact_score})"
        )


def _ollama_up(base_url: str) -> bool:
    try:
        return httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=3.0).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.mark.integration
def test_integration_full_review_ollama_sec_sql(
    toy_repo: ToyRepo,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = load_settings(env_file=None)
    if not _ollama_up(settings.llm_base_url):
        pytest.skip(f"Ollama server not reachable at {settings.llm_base_url}")

    workdir = tmp_path / "int_rev_work"
    out_dir = tmp_path / "int_rev_out"
    scoped_settings = load_settings(
        env_file=None,
        environ={
            "LLM_BASE_URL": settings.llm_base_url,
            "LLM_MODEL_SMALL": settings.llm_model_small,
            "LLM_MODEL_LARGE": settings.llm_model_large,
            "SANDBOX_MODE": "none",
            "PRREVIEW_WORKDIR": str(workdir),
            "LLM_CACHE_DIR": str(tmp_path / "llm_cache"),
        },
    )
    t0 = time.perf_counter()
    final = run_review(
        toy_repo.repo_path,
        toy_repo.main_sha,
        toy_repo.branches["regress/sec-sql-injection"],
        options=ReviewOptions(use_llm=True, sandbox_mode="none", out_dir=out_dir, cleanup=True),
        settings=scoped_settings,
        llm_small=OllamaLLM.from_settings(scoped_settings, use_large=False),
        llm_large=OllamaLLM.from_settings(scoped_settings, use_large=True),
    )
    total_s = time.perf_counter() - t0
    trace_rows = [
        json.loads(line)
        for line in (out_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    stage_latencies = {row["node"]: row["seconds"] for row in trace_rows}

    assert final.verdict == "request_changes"
    assert final.cost["llm_calls"] <= 8.0
    assert (out_dir / "final.json").is_file()
    assert (out_dir / "report.md").is_file()

    with capsys.disabled():
        print("\n=== FULL_REVIEW_INTEGRATION_OUTPUT ===")
        print(
            json.dumps(
                {
                    "verdict": final.verdict,
                    "impact_score": final.impact_score,
                    "llm_calls": final.cost["llm_calls"],
                    "tokens_in": final.cost["tokens_in"],
                    "tokens_out": final.cost["tokens_out"],
                    "total_seconds": round(total_s, 3),
                    "stage_latencies": stage_latencies,
                    "summary": final.summary,
                },
                indent=2,
            )
        )
    _ = cleanup_worktrees
