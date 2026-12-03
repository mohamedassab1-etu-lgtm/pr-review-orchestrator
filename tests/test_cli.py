"""CLI tests for `prreview ingest` and `python -m prreview` (Phase 1 exit test)."""

import subprocess
import sys
from pathlib import Path

import pytest
from fixtures.toy_repo import ToyRepo
from typer.testing import CliRunner

from prreview.cli import MAX_STDERR_ERROR_CHARS, app
from prreview.nodes import ingest as ingest_mod
from prreview.nodes.ingest import IngestError, cleanup_worktrees
from prreview.schemas import PRContext


def test_cli_ingest_all_13_toy_branches_exit_test(toy_repo: ToyRepo, tmp_path: Path) -> None:
    runner = CliRunner()
    workdir = tmp_path / "cli_work"
    created_worktrees: list[Path] = []
    try:
        for branch, branch_sha in toy_repo.branches.items():
            result = runner.invoke(
                app,
                [
                    "ingest",
                    "--repo",
                    str(toy_repo.repo_path),
                    "--base",
                    toy_repo.main_sha,
                    "--head",
                    branch_sha,
                    "--workdir",
                    str(workdir),
                ],
            )
            assert result.exit_code == 0, f"{branch} failed: {result.stderr}"
            ctx = PRContext.model_validate_json(result.stdout)
            created_worktrees.extend([Path(ctx.base_dir), Path(ctx.head_dir)])
            assert ctx.changed_files == [toy_repo.expected[branch]["changed_file"]]
            assert "Ingested" in result.stderr
    finally:
        cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))


def test_cli_stdout_is_pure_json_while_warnings_go_to_stderr(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    workdir = tmp_path / "work"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "tester@example.invalid"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()

    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "extra.js").write_text("console.log(1);\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add js"], cwd=repo, check=True, capture_output=True)
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(repo),
            "--base",
            base_sha,
            "--head",
            head_sha,
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert result.exit_code == 0
    ctx = PRContext.model_validate_json(result.stdout)
    assert ctx.changed_files == ["app.py"]
    assert "Skipping unsupported language file extra.js" not in result.stdout
    assert "WARNING " not in result.stdout
    assert "INFO " not in result.stdout
    assert "Skipping unsupported language file extra.js" in result.stderr
    assert "Ingested" in result.stderr


def test_cli_errors_exit_1_with_single_line_stderr_and_no_traceback(
    toy_repo: ToyRepo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    workdir = tmp_path / "err_work"

    # Malicious SHA
    bad_sha = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            "--output=x",
            "--head",
            toy_repo.main_sha,
            "--workdir",
            str(workdir),
        ],
    )
    assert bad_sha.exit_code == 1
    assert bad_sha.stdout == ""
    assert bad_sha.stderr.strip().startswith("Error: ")
    assert len(bad_sha.stderr.strip().splitlines()) == 1
    assert "Traceback" not in bad_sha.stderr

    # Non-ancestor pair
    ar1_sha = toy_repo.branches["regress/ar1-cycle"]
    non_anc = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            ar1_sha,
            "--head",
            toy_repo.main_sha,
            "--workdir",
            str(workdir),
        ],
    )
    assert non_anc.exit_code == 1
    assert non_anc.stdout == ""
    assert non_anc.stderr.strip().startswith("Error: ")
    assert "Traceback" not in non_anc.stderr

    # Multi-line long error collapsed to one line <= 300 chars
    def multiline_boom(*_args: object, **_kwargs: object) -> object:
        raise IngestError("first line\n\tsecond line\n" + "Z" * 400)

    monkeypatch.setattr("prreview.cli.ingest_local", multiline_boom)
    multi = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            ar1_sha,
            "--workdir",
            str(workdir),
        ],
    )
    assert multi.exit_code == 1
    assert multi.stdout == ""
    err_line = multi.stderr.rstrip("\n")
    assert err_line.startswith("Error: first line second line ")
    assert "\n" not in err_line
    assert len(err_line) <= MAX_STDERR_ERROR_CHARS
    assert "Traceback" not in multi.stderr


def test_cli_cleanup_removes_worktrees_on_success_and_on_failure(
    toy_repo: ToyRepo,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    workdir = tmp_path / "cleanup_work"
    ar1_sha = toy_repo.branches["regress/ar1-cycle"]

    ok = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            ar1_sha,
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert ok.exit_code == 0
    ctx = PRContext.model_validate_json(ok.stdout)
    assert not Path(ctx.base_dir).exists()
    assert not Path(ctx.head_dir).exists()

    # Now fail AFTER ensure_worktree has created base/head worktrees.
    def fail_during_diff(_raw: bytes) -> dict[str, list[tuple[int, int]]]:
        raise IngestError("simulated\ndiff failure")

    monkeypatch.setattr(ingest_mod, "_parse_changed_ranges_u0", fail_during_diff)
    failed = runner.invoke(
        app,
        [
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            ar1_sha,
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
    )
    assert failed.exit_code == 1
    assert not Path(ctx.base_dir).exists()
    assert not Path(ctx.head_dir).exists()


def test_cli_help_lists_options_and_git_rev_parse() -> None:
    runner = CliRunner()
    top = runner.invoke(app, ["--help"])
    assert top.exit_code == 0
    assert "ingest" in top.stdout

    sub = runner.invoke(app, ["ingest", "--help"])
    assert sub.exit_code == 0
    for flag in ("--repo", "--base", "--head", "--workdir", "--cleanup", "git rev-parse"):
        assert flag in sub.stdout


def test_module_subprocess_stdout_stderr_separated(toy_repo: ToyRepo, tmp_path: Path) -> None:
    workdir = tmp_path / "subproc_work"
    ar1_sha = toy_repo.branches["regress/ar1-cycle"]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "prreview",
            "ingest",
            "--repo",
            str(toy_repo.repo_path),
            "--base",
            toy_repo.main_sha,
            "--head",
            ar1_sha,
            "--workdir",
            str(workdir),
            "--cleanup",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0
    ctx = PRContext.model_validate_json(proc.stdout)
    assert ctx.changed_files == [toy_repo.expected["regress/ar1-cycle"]["changed_file"]]
    assert "Ingested" not in proc.stdout
    assert "Ingested" in proc.stderr
