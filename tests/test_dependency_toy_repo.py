"""Phase 2 exit tests on all 13 toy branches (in-process, CLI, and Docker sandbox)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fixtures.toy_repo import ToyRepo
from typer.testing import CliRunner

from prreview.agents.dependency.agent import analyze_dependencies
from prreview.cli import app
from prreview.config import load_settings
from prreview.nodes.ingest import cleanup_worktrees, ingest_local
from prreview.sandbox import cleanup_sandbox_containers, ensure_image, run_agent_sandboxed
from prreview.schemas import AgentReport

_EXPECTED_DEPENDENCY_CATEGORIES: dict[str, set[str]] = {
    "regress/ar1-cycle": {"AR1_cycle"},
    "regress/ar2-layer-violation": {"AR2_layer_violation"},
    "regress/ar6-bypass": {"AR6_bypass"},
    "regress/ar3-coupling": {"AR3_coupling"},
    "regress/ar4-blast-radius": {"AR4_blast_radius"},
    "regress/ar5-god-module": set(),
    "regress/ar7-api-break": set(),
    "regress/sec-sql-injection": set(),
    "regress/sec-secret": set(),
    "harmless/rename-local-var": set(),
    "harmless/reformat": set(),
    "harmless/docstring": set(),
    "harmless/same-layer-import": set(),
}


def test_dependency_analyst_exit_test_all_13_toy_branches(toy_repo: ToyRepo, tmp_path: Path) -> None:
    workdir = tmp_path / "deps_inproc"
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    created_worktrees: list[Path] = []
    try:
        assert set(toy_repo.branches.keys()) == set(_EXPECTED_DEPENDENCY_CATEGORIES.keys())
        for branch, branch_sha in toy_repo.branches.items():
            pr = ingest_local(toy_repo.repo_path, toy_repo.main_sha, branch_sha, workdir=workdir)
            created_worktrees.extend([Path(pr.base_dir), Path(pr.head_dir)])

            direct = analyze_dependencies(pr)
            via_wrapper = run_agent_sandboxed("dependency", pr, settings=settings)

            assert direct.status == "ok", f"{branch}: {direct.errors}"
            assert via_wrapper.metrics["sandboxed"] == 0.0
            got_categories = {f.category for f in direct.findings}
            assert got_categories == _EXPECTED_DEPENDENCY_CATEGORIES[branch], (
                f"Branch {branch}: expected {_EXPECTED_DEPENDENCY_CATEGORIES[branch]}, got {got_categories}"
            )
            assert {f.category for f in via_wrapper.findings} == got_categories
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))


def test_cli_deps_json_output_and_error_handling(toy_repo: ToyRepo, tmp_path: Path) -> None:
    runner = CliRunner()
    workdir = tmp_path / "cli_deps"
    ar1_sha = toy_repo.branches["regress/ar1-cycle"]

    ok = runner.invoke(
        app,
        [
            "deps",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            ar1_sha,
            "--mode",
            "none",
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert ok.exit_code == 0, ok.stderr
    report = AgentReport.model_validate_json(ok.stdout)
    assert {f.category for f in report.findings} == {"AR1_cycle"}
    assert report.metrics["sandboxed"] == 0.0
    assert "Dependency analysis" in ok.stderr
    assert "Dependency analysis" not in ok.stdout

    bad = runner.invoke(
        app,
        [
            "deps",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            "--output=x",
            "--head",
            ar1_sha,
            "--mode",
            "none",
            "--workdir",
            str(workdir),
        ],
    )
    assert bad.exit_code == 1
    assert bad.stdout == ""
    assert bad.stderr.strip().startswith("Error: ")
    assert "Traceback" not in bad.stderr


def _docker_ready() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            timeout=20,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _sandbox_containers_left() -> list[str]:
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=org.prreview.sandbox=1"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


@pytest.mark.docker
def test_docker_dependency_analyst_all_13_toy_branches(toy_repo: ToyRepo, tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    workdir = tmp_path / "docker_deps"
    workdir.mkdir(parents=True, exist_ok=True)
    docker_settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "docker", "PRREVIEW_WORKDIR": str(workdir)},
    )
    none_settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    ensure_image(docker_settings)
    cleanup_sandbox_containers()

    created_worktrees: list[Path] = []
    try:
        for branch, branch_sha in toy_repo.branches.items():
            pr = ingest_local(toy_repo.repo_path, toy_repo.main_sha, branch_sha, workdir=workdir)
            created_worktrees.extend([Path(pr.base_dir), Path(pr.head_dir)])

            docker_report = run_agent_sandboxed("dependency", pr, settings=docker_settings)
            none_report = run_agent_sandboxed("dependency", pr, settings=none_settings)

            assert docker_report.status == "ok", f"{branch}: {docker_report.errors}"
            assert docker_report.metrics["sandboxed"] == 1.0
            assert none_report.metrics["sandboxed"] == 0.0

            got_categories = {f.category for f in docker_report.findings}
            assert got_categories == _EXPECTED_DEPENDENCY_CATEGORIES[branch], (
                f"Branch {branch}: expected {_EXPECTED_DEPENDENCY_CATEGORIES[branch]}, got {got_categories}"
            )

            # Docker and none reports must be identical except metrics["sandboxed"].
            docker_norm = docker_report.model_copy(
                update={"metrics": {**docker_report.metrics, "sandboxed": 0.0}}
            )
            assert docker_norm.model_dump_json() == none_report.model_dump_json()
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))
        assert _sandbox_containers_left() == []
