"""Unit tests (no Docker) and `@pytest.mark.docker` integration tests for the analyser sandbox."""

from __future__ import annotations

import logging
import shutil
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from prreview import sandbox, sandbox_entry
from prreview.cli import app
from prreview.config import load_settings
from prreview.sandbox import (
    DockerUnavailable,
    SandboxError,
    SandboxTimeout,
    SelftestReport,
    _run_container,
    _run_popen_capped,
    build_docker_command,
    cleanup_sandbox_containers,
    ensure_image,
    run_agent_sandboxed,
    run_selftest_sandboxed,
)
from prreview.schemas import AgentReport, PRContext


def _make_pr(workdir: Path) -> PRContext:
    base_dir = workdir / "base"
    head_dir = workdir / "head"
    base_dir.mkdir(parents=True, exist_ok=True)
    head_dir.mkdir(parents=True, exist_ok=True)
    return PRContext(
        repo="/tmp/dummy",
        base_sha="1234567",
        head_sha="abcdef1",
        base_dir=str(base_dir),
        head_dir=str(head_dir),
        changed_files=[],
        languages={},
    )


def test_build_docker_command_hardening_flags_and_mounts(tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    pr = _make_pr(workdir)
    cfg_file = tmp_path / "architecture.yaml"
    cfg_file.write_text("layers: []\n", encoding="utf-8")
    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(workdir)})

    cmd = build_docker_command(
        entry_name="selftest",
        container_name="prreview-selftest-abc123",
        base_mount=Path(pr.base_dir),
        head_mount=Path(pr.head_dir),
        config_mount=cfg_file,
        settings=settings,
    )
    joined = " ".join(cmd)

    assert "--rm" in cmd
    assert "-i" in cmd
    assert "--pull=never" in cmd
    assert "--label" in cmd and "org.prreview.sandbox=1" in cmd
    assert "--network" in cmd and "none" in cmd
    assert "--read-only" in cmd
    assert "--tmpfs" in cmd and "/tmp:rw,size=256m,noexec,nosuid" in cmd
    assert "--cap-drop" in cmd and "ALL" in cmd
    assert "--security-opt" in cmd and "no-new-privileges" in cmd
    assert "--cpus" in cmd and "2" in cmd
    assert "--memory" in cmd and "2g" in cmd
    assert "--memory-swap" in cmd and "2g" in cmd
    assert "--pids-limit" in cmd and "256" in cmd
    assert "--user" in cmd and "10001:10001" in cmd
    assert "-v" not in cmd
    assert "--privileged" not in cmd
    assert "docker.sock" not in joined
    assert ".env" not in joined
    assert ".ssh" not in joined
    assert f"type=bind,source={pr.base_dir},target=/work/base,readonly" in cmd
    assert f"type=bind,source={pr.head_dir},target=/work/head,readonly" in cmd
    assert f"type=bind,source={cfg_file},target=/work/architecture.yaml,readonly" in cmd
    assert "HOME=/tmp" in cmd
    assert "PYTHONDONTWRITEBYTECODE=1" in cmd
    assert "SEMGREP_SEND_METRICS=off" in cmd
    assert "SEMGREP_ENABLE_VERSION_CHECK=0" in cmd


@pytest.mark.parametrize("bad_char", [",", '"', "'", "\n"])
def test_build_docker_command_rejects_unsafe_mount_chars(tmp_path: Path, bad_char: str) -> None:
    workdir = tmp_path / "work"
    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(workdir)})
    bad_path = tmp_path / f"dir{bad_char}evil"
    good_path = tmp_path / "good"
    with pytest.raises(SandboxError, match="Unsafe"):
        build_docker_command(
            entry_name="selftest",
            container_name="test",
            base_mount=bad_path,
            head_mount=good_path,
            config_mount=None,
            settings=settings,
        )


def test_mount_validation_rejects_paths_outside_workdir(tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    pr = PRContext(
        repo="/tmp/dummy",
        base_sha="1234567",
        head_sha="abcdef1",
        base_dir=str(outside),
        head_dir=str(outside),
        changed_files=[],
        languages={},
    )
    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(workdir)})
    with pytest.raises(SandboxError, match="escapes PRREVIEW_WORKDIR"):
        _run_container(
            "selftest",
            pr,
            SelftestReport,
            settings=settings,
            docker_check_fn=lambda: None,
            ensure_image_fn=lambda _s: "abc",
        )


def test_popen_stdout_and_stderr_caps_kill_and_clean_up_container() -> None:
    removed_out: list[str] = []
    cmd_out = [sys.executable, "-c", "import sys; sys.stdout.write('A' * 2048); sys.stdout.flush()"]
    with pytest.raises(SandboxError, match="stdout exceeded"):
        _run_popen_capped(
            cmd_out,
            stdin_bytes=b"{}",
            timeout_s=5,
            max_stdout_bytes=1024,
            max_stderr_bytes=1024,
            container_name="fake-container-out",
            rm_container_fn=removed_out.append,
        )
    assert removed_out == ["fake-container-out"]

    removed_err: list[str] = []
    cmd_err = [sys.executable, "-c", "import sys; sys.stderr.write('E' * 2048); sys.stderr.flush()"]
    with pytest.raises(SandboxError, match="stderr exceeded"):
        _run_popen_capped(
            cmd_err,
            stdin_bytes=b"{}",
            timeout_s=5,
            max_stdout_bytes=1024,
            max_stderr_bytes=1024,
            container_name="fake-container-err",
            rm_container_fn=removed_err.append,
        )
    assert removed_err == ["fake-container-err"]


def test_run_container_invalid_json_raises_sandbox_error(tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    pr = _make_pr(workdir)
    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(workdir)})

    with pytest.raises(SandboxError, match="Invalid"):
        _run_container(
            "selftest",
            pr,
            AgentReport,
            settings=settings,
            docker_check_fn=lambda: None,
            ensure_image_fn=lambda _s: "abc",
            popen_runner_fn=lambda *_a, **_k: (0, b"not valid json", b""),
        )


def test_docker_mode_missing_docker_raises_docker_unavailable_never_falls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workdir = tmp_path / "work"
    pr = _make_pr(workdir)
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "docker", "PRREVIEW_WORKDIR": str(workdir)},
    )

    def missing_docker(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("docker not found")

    monkeypatch.setattr(sandbox.subprocess, "run", missing_docker)
    with pytest.raises(DockerUnavailable):
        run_selftest_sandboxed(pr, settings=settings)


def test_none_mode_runs_selftest_in_process_with_warning_and_cleans_selftest_dir(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    workdir = tmp_path / "work"
    pr = _make_pr(workdir)
    settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    with caplog.at_level(logging.WARNING):
        report = run_selftest_sandboxed(pr, settings=settings)
    assert report.sandboxed is False
    assert report.checks["imports_ok"] is True
    assert "NOT sandboxed" in caplog.text

    runner = CliRunner()
    res = runner.invoke(
        app,
        ["sandbox", "selftest", "--mode", "none"],
        env={"PRREVIEW_WORKDIR": str(workdir)},
    )
    assert res.exit_code == 0
    parsed = SelftestReport.model_validate_json(res.stdout)
    assert parsed.sandboxed is False
    assert list((workdir / "_selftest").iterdir()) == []


def test_cli_selftest_docker_mode_exits_1_when_checks_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workdir = tmp_path / "work"
    failed_report = SelftestReport(
        checks={"uid_10001": False},
        python_version="3.14.4",
        passed=False,
        sandboxed=True,
    )
    monkeypatch.setattr("prreview.cli.run_selftest_sandboxed", lambda _pr, settings: failed_report)
    runner = CliRunner()
    res = runner.invoke(
        app,
        ["sandbox", "selftest", "--mode", "docker"],
        env={"PRREVIEW_WORKDIR": str(workdir)},
    )
    assert res.exit_code == 1
    assert list((workdir / "_selftest").iterdir()) == []


def test_cli_sandbox_cleanup_and_self_destruct_alarm(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[:2] == ["docker", "version"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="29.7.2\n", stderr="")
        if cmd[:2] == ["docker", "ps"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="cid1\ncid2\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="cid1\ncid2\n", stderr="")

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    runner = CliRunner()
    res = runner.invoke(app, ["sandbox", "cleanup"])
    assert res.exit_code == 0
    assert '"cid1"' in res.stdout and '"cid2"' in res.stdout
    assert any(c[:3] == ["docker", "rm", "-f"] and "cid1" in c and "cid2" in c for c in calls)

    # Verify self-destruct alarm schedules SIGALRM with SANDBOX_TIMEOUT_S.
    armed: list[int] = []
    monkeypatch.setenv("SANDBOX_TIMEOUT_S", "42")
    monkeypatch.setattr(signal, "signal", lambda *_a: None)
    monkeypatch.setattr(signal, "alarm", armed.append)
    sandbox_entry._install_self_destruct_alarm()
    assert armed == [42]


def test_dockerfile_layer_order_digest_pin_and_dockerignore() -> None:
    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "@sha256:" in dockerfile.splitlines()[0]
    assert dockerfile.index("pip install") < dockerfile.index("COPY src/")
    assert dockerfile.index("pip install") < dockerfile.index("COPY rules/")
    assert dockerfile.index("COPY rules/") < dockerfile.index("ARG SANDBOX_HASH")

    lines = [
        line.strip()
        for line in (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines[0] == "*"
    assert "!src/" in lines and "!src/**" in lines
    assert "!docker/" in lines and "!docker/**" in lines
    assert "!rules/" in lines and "!rules/**" in lines
    assert "**/__pycache__" in lines
    assert "**/*.pyc" in lines
    assert "**/*.egg-info" in lines
    assert "!.env" not in lines
    assert "!.git" not in lines
    assert "!data/" not in lines


def test_compute_sandbox_hash_changes_when_rules_change(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "rules").mkdir()
    rule = tmp_path / "rules" / "r.yaml"
    rule.write_text("rules: []\n", encoding="utf-8")

    h1 = sandbox.compute_sandbox_hash(tmp_path)
    rule.write_text("rules: [{id: x}]\n", encoding="utf-8")
    h2 = sandbox.compute_sandbox_hash(tmp_path)
    assert h1 != h2


def test_run_agent_sandboxed_sets_sandboxed_metric_for_none_and_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workdir = tmp_path / "work"
    pr = _make_pr(workdir)
    canned = AgentReport(agent="dependency", status="ok", findings=[], metrics={"nodes": 3.0})

    monkeypatch.setitem(sandbox_entry.AGENT_REGISTRY, "dependency", lambda _pr, _cfg: canned)

    none_settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "none", "PRREVIEW_WORKDIR": str(workdir)},
    )
    none_report = run_agent_sandboxed("dependency", pr, settings=none_settings)
    assert none_report.metrics["sandboxed"] == 0.0
    assert none_report.metrics["nodes"] == 3.0

    docker_settings = load_settings(
        env_file=None,
        environ={"SANDBOX_MODE": "docker", "PRREVIEW_WORKDIR": str(workdir)},
    )
    monkeypatch.setattr(sandbox, "_run_container", lambda *_a, **_k: canned)
    docker_report = run_agent_sandboxed("dependency", pr, settings=docker_settings)
    assert docker_report.metrics["sandboxed"] == 1.0
    assert docker_report.metrics["nodes"] == 3.0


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
def test_docker_ensure_image_reuses_without_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(tmp_path)})
    hash1 = ensure_image(settings)
    assert len(hash1) == 12

    seen_cmds: list[list[str]] = []
    real_run = subprocess.run

    def spy_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        seen_cmds.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(sandbox.subprocess, "run", spy_run)
    hash2 = ensure_image(settings)
    assert hash2 == hash1
    assert not any(c[:2] == ["docker", "build"] for c in seen_cmds)


@pytest.mark.docker
def test_docker_selftest_passes_all_isolation_checks(tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(tmp_path)})
    ensure_image(settings)

    selftest_root = tmp_path / "_selftest_int"
    base_dir = selftest_root / "base"
    head_dir = selftest_root / "head"
    base_dir.mkdir(parents=True, exist_ok=True)
    head_dir.mkdir(parents=True, exist_ok=True)
    for folder in (tmp_path, selftest_root, base_dir, head_dir):
        folder.chmod(0o755)

    try:
        pr = PRContext(
            repo="selftest",
            base_sha="0000000",
            head_sha="0000000",
            base_dir=str(base_dir),
            head_dir=str(head_dir),
            changed_files=[],
            languages={},
        )
        report = run_selftest_sandboxed(pr, settings=settings)
        assert report.sandboxed is True
        assert report.passed is True, f"Failed checks: {report.checks}"
        assert all(report.checks.values())
    finally:
        shutil.rmtree(selftest_root, ignore_errors=True)


@pytest.mark.docker
def test_docker_forced_timeout_raises_and_leaves_no_container(tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(tmp_path)})
    ensure_image(settings)
    cleanup_sandbox_containers()

    cname = f"prreview-timeout-{uuid.uuid4().hex[:8]}"
    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--name",
        cname,
        "--label",
        "org.prreview.sandbox=1",
        "--network",
        "none",
        "--read-only",
        "--user",
        "10001:10001",
        settings.sandbox_image,
        "python",
        "-c",
        "import time; time.sleep(30)",
    ]
    with pytest.raises(SandboxTimeout):
        _run_popen_capped(cmd, stdin_bytes=b"", timeout_s=1, container_name=cname)

    assert _sandbox_containers_left() == []


@pytest.mark.docker
def test_docker_output_cap_kill_leaves_no_container(tmp_path: Path) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    settings = load_settings(env_file=None, environ={"PRREVIEW_WORKDIR": str(tmp_path)})
    ensure_image(settings)
    cleanup_sandbox_containers()

    cname = f"prreview-cap-{uuid.uuid4().hex[:8]}"
    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--name",
        cname,
        "--label",
        "org.prreview.sandbox=1",
        "--network",
        "none",
        "--read-only",
        "--user",
        "10001:10001",
        settings.sandbox_image,
        "python",
        "-c",
        "import sys; sys.stdout.write('A' * 6_000_000); sys.stdout.flush()",
    ]
    with pytest.raises(SandboxError, match="stdout exceeded"):
        _run_popen_capped(cmd, stdin_bytes=b"", timeout_s=30, container_name=cname)

    assert _sandbox_containers_left() == []
