"""Phase 3a exit tests for Debt and Security agents across all 13 toy branches."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fixtures.toy_repo import ToyRepo
from typer.testing import CliRunner

from prreview.agents.debt.agent import analyze_debt
from prreview.agents.security.agent import analyze_security
from prreview.cli import app
from prreview.config import load_settings
from prreview.nodes.ingest import cleanup_worktrees, ingest_local
from prreview.sandbox import cleanup_sandbox_containers, ensure_image, run_agent_sandboxed
from prreview.schemas import AgentReport

_EXPECTED_SECURITY_CATEGORIES: dict[str, set[str]] = {
    "regress/ar1-cycle": set(),
    "regress/ar2-layer-violation": set(),
    "regress/ar6-bypass": set(),
    "regress/ar3-coupling": set(),
    "regress/ar4-blast-radius": set(),
    "regress/ar5-god-module": set(),
    "regress/ar7-api-break": set(),
    "regress/sec-sql-injection": {"SEC_sast"},
    "regress/sec-secret": {"SEC_secret"},
    "harmless/rename-local-var": set(),
    "harmless/reformat": set(),
    "harmless/docstring": set(),
    "harmless/same-layer-import": set(),
}

_EXPECTED_DEBT_CATEGORIES: dict[str, set[str]] = {
    branch: (
        {"DEBT_complexity", "DEBT_untested"} if branch == "regress/ar5-god-module" else {"DEBT_untested"}
    )
    for branch in _EXPECTED_SECURITY_CATEGORIES
}


def test_debt_and_security_exit_tests_all_13_toy_branches(toy_repo: ToyRepo, tmp_path: Path) -> None:
    workdir = tmp_path / "phase3a_inproc"
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    created_worktrees: list[Path] = []
    try:
        assert set(toy_repo.branches.keys()) == set(_EXPECTED_SECURITY_CATEGORIES.keys())
        for branch, branch_sha in sorted(toy_repo.branches.items()):
            pr = ingest_local(toy_repo.repo_path, toy_repo.main_sha, branch_sha, workdir=workdir)
            created_worktrees.extend([Path(pr.base_dir), Path(pr.head_dir)])

            sec_direct = analyze_security(pr)
            sec_wrap = run_agent_sandboxed("security", pr, settings=settings)
            assert sec_direct.status == "ok", f"{branch}: {sec_direct.errors}"
            assert sec_wrap.metrics["sandboxed"] == 0.0
            assert {f.category for f in sec_direct.findings} == _EXPECTED_SECURITY_CATEGORIES[branch], (
                f"Security mismatch on {branch}: {sec_direct.findings}"
            )
            assert {f.category for f in sec_wrap.findings} == _EXPECTED_SECURITY_CATEGORIES[branch]

            debt_direct = analyze_debt(pr)
            debt_wrap = run_agent_sandboxed("debt", pr, settings=settings)
            assert debt_direct.status == "ok", f"{branch}: {debt_direct.errors}"
            assert debt_wrap.metrics["sandboxed"] == 0.0
            assert {f.category for f in debt_direct.findings} == _EXPECTED_DEBT_CATEGORIES[branch], (
                f"Debt mismatch on {branch}: {debt_direct.findings}"
            )
            assert {f.category for f in debt_wrap.findings} == _EXPECTED_DEBT_CATEGORIES[branch]
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))


def test_cli_debt_and_security_commands(toy_repo: ToyRepo, tmp_path: Path) -> None:
    runner = CliRunner()
    workdir = tmp_path / "cli_debt_sec"

    debt_res = runner.invoke(
        app,
        [
            "debt",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            toy_repo.branches["regress/ar5-god-module"],
            "--mode",
            "none",
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert debt_res.exit_code == 0, debt_res.stderr
    debt_report = AgentReport.model_validate_json(debt_res.stdout)
    assert {f.category for f in debt_report.findings} == {"DEBT_complexity", "DEBT_untested"}
    assert "Debt analysis" in debt_res.stderr
    assert "Debt analysis" not in debt_res.stdout

    sec_res = runner.invoke(
        app,
        [
            "security",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            toy_repo.branches["regress/sec-sql-injection"],
            "--mode",
            "none",
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert sec_res.exit_code == 0, sec_res.stderr
    sec_report = AgentReport.model_validate_json(sec_res.stdout)
    assert {f.category for f in sec_report.findings} == {"SEC_sast"}
    assert "Security analysis" in sec_res.stderr
    assert "Security analysis" not in sec_res.stdout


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


_DOCKER_SUBSET_BRANCHES = (
    "regress/sec-sql-injection",
    "regress/sec-secret",
    "regress/ar5-god-module",
    "harmless/reformat",
)


@pytest.mark.docker
def test_docker_debt_and_security_4_toy_branches(toy_repo: ToyRepo, tmp_path: Path) -> None:
    """Run debt + security through Docker vs none on the approved 4-branch subset (cut c)."""
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    workdir = tmp_path / "docker_debt_sec"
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
        for branch in _DOCKER_SUBSET_BRANCHES:
            branch_sha = toy_repo.branches[branch]
            pr = ingest_local(toy_repo.repo_path, toy_repo.main_sha, branch_sha, workdir=workdir)
            created_worktrees.extend([Path(pr.base_dir), Path(pr.head_dir)])

            for agent_name, expected_map in (
                ("debt", _EXPECTED_DEBT_CATEGORIES),
                ("security", _EXPECTED_SECURITY_CATEGORIES),
            ):
                docker_rep = run_agent_sandboxed(agent_name, pr, settings=docker_settings)
                none_rep = run_agent_sandboxed(agent_name, pr, settings=none_settings)

                assert docker_rep.status == "ok", f"{agent_name}/{branch}: {docker_rep.errors}"
                assert docker_rep.metrics["sandboxed"] == 1.0
                assert none_rep.metrics["sandboxed"] == 0.0
                assert {f.category for f in docker_rep.findings} == expected_map[branch]

                docker_norm = docker_rep.model_copy(
                    update={"metrics": {**docker_rep.metrics, "sandboxed": 0.0}}
                )
                assert docker_norm.model_dump_json() == none_rep.model_dump_json()
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))
        assert _sandbox_containers_left() == []
