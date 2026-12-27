"""Old sandbox images are deleted; the image in use and other projects' images never are."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from fixtures.toy_repo import ToyRepo
from typer.testing import CliRunner

from prreview import sandbox_images
from prreview.cli import app
from prreview.config import Settings
from prreview.sandbox import SANDBOX_LABEL, check_docker_available
from prreview.sandbox_images import remove_old_images
from prreview.schemas import AgentReport

_LISTING = "\n".join(
    [
        "prreview-sandbox\tlatest\tid-new",
        "prreview-sandbox\t9ec12987e90a\tid-new",
        "prreview-sandbox\t9b123ba0f6d9\tid-old",
        "prreview-sandbox\taaaaaaaaaaaa\tid-busy",
        "prreview-sandbox\tmy-own-tag\tid-mine",
        "other-project\tbbbbbbbbbbbb\tid-other",
        "<none>\t<none>\tid-replaced",
    ]
)


def _fake_docker(monkeypatch: pytest.MonkeyPatch, *, has_current: bool = True) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        code = 0
        if cmd[1:3] == ["image", "inspect"]:
            code = 0 if has_current else 1
        elif cmd[1:3] == ["image", "rm"]:
            code = 1 if cmd[3].endswith("aaaaaaaaaaaa") else 0  # still used by a container
        return subprocess.CompletedProcess(
            cmd, code, stdout=_LISTING if cmd[1] == "images" else "", stderr=""
        )

    monkeypatch.setattr(sandbox_images.subprocess, "run", fake_run)
    return calls


def test_only_old_sandbox_images_are_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_docker(monkeypatch)
    removed = remove_old_images(Settings())
    assert removed == ["id-replaced", "prreview-sandbox:9b123ba0f6d9", "prreview-sandbox:9ec12987e90a"]
    asked = [c[3] for c in calls if c[1:3] == ["image", "rm"]]
    assert "prreview-sandbox:latest" not in asked
    assert not any("my-own-tag" in name or "other" in name for name in asked)
    assert not any("-f" in c or "--force" in c for c in calls)
    assert any(f"label={SANDBOX_LABEL}" in c for c in calls)


def test_nothing_is_removed_without_a_current_image(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_docker(monkeypatch, has_current=False)
    assert remove_old_images(Settings()) == []
    assert len(calls) == 1


def test_docker_problem_never_stops_a_review(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise FileNotFoundError("docker")

    monkeypatch.setattr(sandbox_images.subprocess, "run", broken)
    assert remove_old_images(Settings()) == []


@pytest.mark.docker
def test_docker_really_removes_old_images_of_a_test_repository() -> None:
    """Uses its own repository name, so the real sandbox images are not touched."""
    try:
        check_docker_available()
    except Exception:
        pytest.skip("Docker daemon not available")
    repo = "prreview-cleanup-test"

    def docker(*args: str, stdin: str | None = None) -> str:
        proc = subprocess.run(
            ["docker", *args], input=stdin, capture_output=True, text=True, timeout=60, check=True
        )
        return proc.stdout

    def tags() -> set[str]:
        return set(docker("images", repo, "--format", "{{.Tag}}").split())

    try:
        for number, tag in enumerate(("111111111111", "222222222222")):
            text = f"FROM scratch\nLABEL {SANDBOX_LABEL} test_number={number}\n"
            docker("build", "-q", "-t", f"{repo}:{tag}", "-t", f"{repo}:latest", "-", stdin=text)
        assert tags() == {"111111111111", "222222222222", "latest"}
        # Untagged images are shared by all repositories, so this test only checks the named ones.
        old = [t for t in tags() if sandbox_images._is_old(repo, t, repo)]
        assert sorted(old) == ["111111111111", "222222222222"]
        for tag in old:
            assert sandbox_images._docker("image", "rm", f"{repo}:{tag}").returncode == 0
        assert tags() == {"latest"}
    finally:
        for tag in tags():
            docker("image", "rm", f"{repo}:{tag}")


def test_cleanup_command_reports_removed_images(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("prreview.cli.cleanup_sandbox_containers", lambda: [])
    monkeypatch.setattr("prreview.cli.remove_old_images", lambda _settings: ["prreview-sandbox:9b123ba0f6d9"])
    result = CliRunner().invoke(app, ["sandbox", "cleanup"])
    assert result.exit_code == 0
    assert "prreview-sandbox:9b123ba0f6d9" in result.stdout


@pytest.mark.parametrize(("mode", "cleaned"), [("docker", 1), ("none", 0)])
def test_agent_command_cleans_only_after_using_docker(
    monkeypatch: pytest.MonkeyPatch, toy_repo: ToyRepo, tmp_path: Path, mode: str, cleaned: int
) -> None:
    seen: list[Settings] = []
    monkeypatch.setattr("prreview.cli.remove_old_images", lambda settings: seen.append(settings) or [])
    monkeypatch.setattr(
        "prreview.cli.run_agent_sandboxed",
        lambda *_a, **_k: AgentReport(agent="debt", status="ok", findings=[]),
    )
    base, head = toy_repo.main_sha, toy_repo.branches["regress/ar1-cycle"]
    args = ["debt", "--repo", str(toy_repo.repo_path), "--base", base, "--head", head, "--mode", mode]
    result = CliRunner().invoke(app, [*args, "--workdir", str(tmp_path / "wt")])
    assert result.exit_code == 0, result.output
    assert len(seen) == cleaned
