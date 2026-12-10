"""Host-side Docker sandbox wrapper, image builder, and isolation contracts (D8)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import selectors
import subprocess
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, Field, ValidationError

from prreview.config import Settings, load_settings
from prreview.schemas import AgentName, AgentReport, Finding, PRContext
from prreview.verifier import (
    MAX_VERIFY_PAYLOAD_BYTES,
    SandboxEnvelope,
    VerifyPayload,
    VerifyReport,
    verify_findings_pure,
)

logger = logging.getLogger(__name__)

MAX_STDOUT_BYTES = 5 * 1024 * 1024
MAX_STDERR_BYTES = 256 * 1024
SANDBOX_BUILD_TIMEOUT_S = 900
SANDBOX_UID_GID = "10001:10001"
SANDBOX_LABEL = "org.prreview.sandbox=1"

_UNSAFE_MOUNT_CHARS = (",", '"', "'", "\n", "\r", "\x00")
_FORBIDDEN_CONFIG_NAMES = frozenset({".env", "docker.sock"})

TModel = TypeVar("TModel", bound=BaseModel)


class SandboxError(Exception):
    """Raised when sandbox validation, execution, or output parsing fails."""


class DockerUnavailable(SandboxError):
    """Raised when `SANDBOX_MODE=docker` cannot reach a working Docker daemon."""


class SandboxTimeout(SandboxError):
    """Raised when a sandboxed container exceeds `SANDBOX_TIMEOUT_S`."""


class SelftestReport(BaseModel):
    """Structured isolation verification output returned by the sandbox selftest."""

    checks: dict[str, bool]
    python_version: str
    passed: bool
    sandboxed: bool = True
    warnings: list[str] = Field(default_factory=list)


def _minimal_docker_env() -> dict[str, str]:
    """Build a minimal host environment for invoking the `docker` CLI without `.env` secrets."""
    env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"}
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "HOME"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def _validate_no_unsafe_mount_chars(raw: str, label: str) -> None:
    if not raw or any(ch in raw for ch in _UNSAFE_MOUNT_CHARS):
        raise SandboxError(f"Unsafe {label} mount path rejected: {raw!r}")


def _validate_worktree_mount(dir_str: str, workdir: Path, label: str) -> Path:
    _validate_no_unsafe_mount_chars(dir_str, label)
    raw = Path(dir_str)
    if raw.is_symlink():
        raise SandboxError(f"Symlink mount path rejected for {label}: {dir_str!r}")
    if not raw.exists() or not raw.is_dir():
        raise SandboxError(f"Missing {label} directory for mount: {dir_str!r}")

    resolved = raw.resolve()
    workdir_resolved = workdir.resolve()
    if not resolved.is_relative_to(workdir_resolved):
        raise SandboxError(f"{label} mount escapes PRREVIEW_WORKDIR: {resolved}")
    _validate_no_unsafe_mount_chars(str(resolved), label)
    return resolved


def _validate_config_mount(config_path: Path) -> Path:
    _validate_no_unsafe_mount_chars(str(config_path), "config_path")
    if config_path.is_symlink():
        raise SandboxError(f"Symlink config mount rejected: {config_path}")
    if config_path.name in _FORBIDDEN_CONFIG_NAMES or ".ssh" in config_path.parts:
        raise SandboxError(f"Sensitive config mount rejected: {config_path}")
    if not config_path.exists() or not config_path.is_file():
        raise SandboxError(f"Config file does not exist: {config_path}")
    resolved = config_path.resolve()
    _validate_no_unsafe_mount_chars(str(resolved), "config_path")
    return resolved


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def compute_sandbox_hash(project_root: Path | None = None) -> str:
    """Compute a 12-char SHA-256 hash of `src/`, `Dockerfile.sandbox`, and `requirements.sandbox.txt`."""
    root = project_root or _project_root()
    hasher = hashlib.sha256()

    src_dir = root / "src"
    files: list[Path] = []
    if src_dir.is_dir():
        for path in sorted(src_dir.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(root).parts
            if "__pycache__" in rel_parts or any(p.endswith(".egg-info") for p in rel_parts):
                continue
            if path.suffix == ".pyc":
                continue
            files.append(path)

    rules_path = root / "rules"
    if rules_path.is_dir():
        for path in sorted(rules_path.rglob("*")):
            if path.is_file():
                files.append(path)

    for fixed in (root / "docker" / "Dockerfile.sandbox", root / "docker" / "requirements.sandbox.txt"):
        if fixed.is_file():
            files.append(fixed)

    for file_path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        rel = file_path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(file_path.read_bytes())
        hasher.update(b"\x00")

    return hasher.hexdigest()[:12]


def check_docker_available() -> None:
    """Verify the local Docker daemon answers without sudo."""
    try:
        proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            env=_minimal_docker_env(),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        raise DockerUnavailable(f"Docker is unavailable: {exc}") from exc

    if proc.returncode != 0:
        detail = " ".join((proc.stderr or proc.stdout or "").split())[:200]
        raise DockerUnavailable(f"Docker daemon unreachable: {detail or f'exit {proc.returncode}'}")


def ensure_image(
    settings: Settings | None = None,
    *,
    force: bool = False,
    project_root: Path | None = None,
) -> str:
    """Build the sandbox Docker image if missing or when its `src/`+deps hash changed."""
    cfg = settings or load_settings()
    root = project_root or _project_root()
    sandbox_hash = compute_sandbox_hash(root)

    check_docker_available()

    if not force:
        inspect_proc = subprocess.run(
            [
                "docker",
                "image",
                "inspect",
                "--format",
                '{{index .Config.Labels "org.prreview.sandbox_hash"}}',
                cfg.sandbox_image,
            ],
            env=_minimal_docker_env(),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            check=False,
        )
        if inspect_proc.returncode == 0 and inspect_proc.stdout.strip() == sandbox_hash:
            return sandbox_hash

    repo_name = cfg.sandbox_image.rsplit(":", 1)[0]
    tags = list(dict.fromkeys([cfg.sandbox_image, f"{repo_name}:{sandbox_hash}", f"{repo_name}:latest"]))
    cmd = [
        "docker",
        "build",
        "--build-arg",
        f"SANDBOX_HASH={sandbox_hash}",
        "-f",
        str(root / "docker" / "Dockerfile.sandbox"),
    ]
    for tag in tags:
        cmd.extend(["-t", tag])
    cmd.append(str(root))

    try:
        build_proc = subprocess.run(
            cmd,
            cwd=root,
            env=_minimal_docker_env(),
            capture_output=True,
            text=True,
            timeout=SANDBOX_BUILD_TIMEOUT_S,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxTimeout(f"Docker build timed out after {SANDBOX_BUILD_TIMEOUT_S}s") from exc
    except OSError as exc:
        raise SandboxError(f"Docker build failed to start: {exc}") from exc

    if build_proc.returncode != 0:
        tail = " ".join((build_proc.stderr or build_proc.stdout).split())[-400:]
        raise SandboxError(f"Docker build failed (exit {build_proc.returncode}): {tail}")

    return sandbox_hash


def build_docker_command(
    *,
    entry_name: str,
    container_name: str,
    base_mount: Path,
    head_mount: Path,
    config_mount: Path | None,
    settings: Settings,
) -> list[str]:
    """Build the hardened `docker run` argument list (never uses `-v` or shell)."""
    _validate_no_unsafe_mount_chars(str(base_mount), "base_dir")
    _validate_no_unsafe_mount_chars(str(head_mount), "head_dir")

    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--name",
        container_name,
        "--label",
        SANDBOX_LABEL,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,size=256m,noexec,nosuid",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--cpus",
        "2",
        "--memory",
        "2g",
        "--memory-swap",
        "2g",
        "--pids-limit",
        "256",
        "--user",
        SANDBOX_UID_GID,
        "-e",
        "HOME=/tmp",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTHONUNBUFFERED=1",
        "-e",
        "PYTHONPATH=/app/src",
        "-e",
        f"SANDBOX_TIMEOUT_S={settings.sandbox_timeout_s}",
        "-e",
        "SEMGREP_SEND_METRICS=off",
        "-e",
        "SEMGREP_ENABLE_VERSION_CHECK=0",
        "-e",
        "OTEL_SDK_DISABLED=true",
        "-e",
        "DO_NOT_TRACK=1",
        "--mount",
        f"type=bind,source={base_mount},target=/work/base,readonly",
        "--mount",
        f"type=bind,source={head_mount},target=/work/head,readonly",
    ]
    if config_mount is not None:
        _validate_no_unsafe_mount_chars(str(config_mount), "config_path")
        cmd.extend(["--mount", f"type=bind,source={config_mount},target=/work/architecture.yaml,readonly"])

    cmd.extend([settings.sandbox_image, "python", "-m", "prreview.sandbox_entry", entry_name])
    return cmd


def _remove_container(container_name: str) -> None:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            rm_proc = subprocess.run(
                ["docker", "rm", "-f", container_name],
                env=_minimal_docker_env(),
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
                check=False,
            )
            if rm_proc.returncode == 0 or "No such container" in rm_proc.stderr:
                return
            # Wait briefly if `--rm` already triggered asynchronous removal on the daemon.
            ps_proc = subprocess.run(
                ["docker", "ps", "-aq", "--filter", f"name=^/{container_name}$"],
                env=_minimal_docker_env(),
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
                check=False,
            )
            if ps_proc.returncode == 0 and not ps_proc.stdout.strip():
                return
            time.sleep(0.2)
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("Failed to force-remove container %s", container_name)
            return


def _run_popen_capped(
    cmd: Sequence[str],
    *,
    stdin_bytes: bytes,
    timeout_s: int,
    max_stdout_bytes: int = MAX_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
    container_name: str | None = None,
    rm_container_fn: Callable[[str], None] = _remove_container,
) -> tuple[int, bytes, bytes]:
    """Run subprocess with Popen, incremental byte-capped reads, timeout, and container cleanup."""
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_minimal_docker_env(),
        shell=False,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    stdout_len = 0
    stderr_len = 0
    needs_rm = False

    sel = selectors.DefaultSelector()
    try:
        try:
            proc.stdin.write(stdin_bytes)
            proc.stdin.close()
        except BrokenPipeError:
            pass

        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)
        sel.register(proc.stdout, selectors.EVENT_READ, data="stdout")
        sel.register(proc.stderr, selectors.EVENT_READ, data="stderr")

        deadline = time.monotonic() + timeout_s
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                needs_rm = True
                raise SandboxTimeout(f"Sandbox exceeded timeout of {timeout_s}s")

            events = sel.select(timeout=remaining)
            if not events:
                needs_rm = True
                raise SandboxTimeout(f"Sandbox exceeded timeout of {timeout_s}s")

            for key, _ in events:
                fd = key.fileobj.fileno()  # type: ignore[union-attr]
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                if key.data == "stdout":
                    stdout_len += len(chunk)
                    if stdout_len > max_stdout_bytes:
                        needs_rm = True
                        raise SandboxError(f"Sandbox stdout exceeded {max_stdout_bytes} byte cap")
                    stdout_chunks.append(chunk)
                else:
                    stderr_len += len(chunk)
                    if stderr_len > max_stderr_bytes:
                        needs_rm = True
                        raise SandboxError(f"Sandbox stderr exceeded {max_stderr_bytes} byte cap")
                    stderr_chunks.append(chunk)

        remaining = max(0.1, deadline - time.monotonic())
        try:
            returncode = proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired as exc:
            needs_rm = True
            raise SandboxTimeout(f"Sandbox exceeded timeout of {timeout_s}s") from exc

        if returncode != 0:
            needs_rm = True
        return returncode, b"".join(stdout_chunks), b"".join(stderr_chunks)
    except Exception:
        needs_rm = True
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        raise
    finally:
        sel.close()
        for pipe in (proc.stdout, proc.stderr):
            try:
                pipe.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if needs_rm and container_name:
            rm_container_fn(container_name)


def _run_container(
    entry_name: str,
    pr: PRContext,
    output_model: type[TModel],
    *,
    config_path: Path | None = None,
    payload: dict[str, Any] | None = None,
    settings: Settings | None = None,
    docker_check_fn: Callable[[], None] = check_docker_available,
    ensure_image_fn: Callable[[Settings], str] | None = None,
    popen_runner_fn: Callable[..., tuple[int, bytes, bytes]] = _run_popen_capped,
) -> TModel:
    """Execute a registered sandbox entrypoint in Docker and validate its JSON output."""
    cfg = settings or load_settings()
    docker_check_fn()
    if ensure_image_fn is not None:
        ensure_image_fn(cfg)
    else:
        ensure_image(cfg)

    base_mount = _validate_worktree_mount(pr.base_dir, cfg.prreview_workdir, "base_dir")
    head_mount = _validate_worktree_mount(pr.head_dir, cfg.prreview_workdir, "head_dir")
    config_mount = _validate_config_mount(config_path) if config_path is not None else None

    container_name = f"prreview-{entry_name}-{uuid.uuid4().hex[:12]}"
    cmd = build_docker_command(
        entry_name=entry_name,
        container_name=container_name,
        base_mount=base_mount,
        head_mount=head_mount,
        config_mount=config_mount,
        settings=cfg,
    )

    pr_in = pr.model_copy(update={"base_dir": "/work/base", "head_dir": "/work/head"})
    if payload is not None:
        payload_bytes = json.dumps(payload).encode("utf-8")
        if len(payload_bytes) > MAX_VERIFY_PAYLOAD_BYTES:
            raise SandboxError(
                f"Sandbox payload exceeds {MAX_VERIFY_PAYLOAD_BYTES} bytes ({len(payload_bytes)} bytes)"
            )
        stdin_bytes = SandboxEnvelope(pr=pr_in, payload=payload).model_dump_json().encode("utf-8")
    else:
        stdin_bytes = pr_in.model_dump_json().encode("utf-8")

    returncode, stdout_bytes, stderr_bytes = popen_runner_fn(
        cmd,
        stdin_bytes=stdin_bytes,
        timeout_s=cfg.sandbox_timeout_s,
        container_name=container_name,
    )

    stderr_text = " ".join(stderr_bytes.decode("utf-8", errors="replace").split())[:300]
    if stderr_text:
        logger.info("sandbox[%s] stderr: %s", entry_name, stderr_text)

    if returncode != 0:
        raise SandboxError(f"Sandbox exited with code {returncode}: {stderr_text or 'no stderr'}")

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    try:
        return output_model.model_validate_json(stdout_text)
    except ValidationError as exc:
        raise SandboxError(f"Invalid {output_model.__name__} JSON from sandbox: {exc}") from exc


def run_agent_sandboxed(
    agent_name: AgentName,
    pr: PRContext,
    config_path: Path | None = None,
    *,
    payload: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> AgentReport:
    """Run a registered PR analyser either inside Docker (`docker`) or in-process (`none`)."""
    from prreview.sandbox_entry import AGENT_REGISTRY

    if agent_name not in AGENT_REGISTRY:
        raise SandboxError(f"Unknown sandbox agent: {agent_name!r}")

    cfg = settings or load_settings()
    if cfg.sandbox_mode == "none":
        logger.warning("Running agent %s WITHOUT Docker sandbox (SANDBOX_MODE=none)", agent_name)
        report = AGENT_REGISTRY[agent_name](pr, config_path)
        metrics = dict(report.metrics)
        metrics["sandboxed"] = 0.0
        return report.model_copy(update={"metrics": metrics})

    report = _run_container(
        agent_name,
        pr,
        AgentReport,
        config_path=config_path,
        payload=payload,
        settings=cfg,
    )
    metrics = dict(report.metrics)
    metrics["sandboxed"] = 1.0
    return report.model_copy(update={"metrics": metrics})


def run_verify_sandboxed(
    pr: PRContext,
    findings: Sequence[Finding],
    *,
    config_path: Path | None = None,
    settings: Settings | None = None,
) -> VerifyReport:
    """Run deterministic Verifier re-checks inside Docker (`docker`) or in-process (`none`)."""
    try:
        validated = VerifyPayload(findings=list(findings))
    except ValidationError as exc:
        raise SandboxError(f"Invalid verify payload: {exc}") from exc

    cfg = settings or load_settings()
    if cfg.sandbox_mode == "none":
        logger.warning("Running verifier WITHOUT Docker sandbox (SANDBOX_MODE=none)")
        return verify_findings_pure(pr, validated.findings, config_path=config_path)

    payload_dict = validated.model_dump(mode="json")
    return _run_container(
        "verify",
        pr,
        VerifyReport,
        config_path=config_path,
        payload=payload_dict,
        settings=cfg,
    )


def run_selftest_sandboxed(
    pr: PRContext,
    *,
    settings: Settings | None = None,
) -> SelftestReport:
    """Run the sandbox isolation selftest in `docker` or explicit `none` mode."""
    from prreview.sandbox_entry import run_selftest_handler

    cfg = settings or load_settings()
    if cfg.sandbox_mode == "none":
        logger.warning("NOT sandboxed: running selftest in-process (SANDBOX_MODE=none)")
        report = run_selftest_handler(pr)
        warnings = [*report.warnings, "NOT sandboxed (SANDBOX_MODE=none)"]
        return report.model_copy(update={"sandboxed": False, "warnings": warnings})

    report = _run_container("selftest", pr, SelftestReport, settings=cfg)
    return report.model_copy(update={"sandboxed": True})


def cleanup_sandbox_containers() -> list[str]:
    """Find and force-remove any leftover containers labeled `org.prreview.sandbox=1`."""
    check_docker_available()
    ps_proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label={SANDBOX_LABEL}"],
        env=_minimal_docker_env(),
        capture_output=True,
        text=True,
        timeout=15,
        shell=False,
        check=False,
    )
    if ps_proc.returncode != 0:
        detail = " ".join((ps_proc.stderr or "").split())[:200]
        raise SandboxError(f"Failed listing sandbox containers: {detail}")

    ids = [line.strip() for line in ps_proc.stdout.splitlines() if line.strip()]
    if not ids:
        return []

    rm_proc = subprocess.run(
        ["docker", "rm", "-f", *ids],
        env=_minimal_docker_env(),
        capture_output=True,
        text=True,
        timeout=30,
        shell=False,
        check=False,
    )
    if rm_proc.returncode != 0:
        detail = " ".join((rm_proc.stderr or "").split())[:200]
        raise SandboxError(f"Failed removing sandbox containers: {detail}")
    return ids


def parse_env_sensitive_keys(env: dict[str, str] | os._Environ[str] | Any) -> list[str]:
    """Return any environment variable names containing KEY, TOKEN, SECRET, or PASSWORD."""
    needles = ("KEY", "TOKEN", "SECRET", "PASSWORD")
    return sorted(k for k in env if any(word in k.upper() for word in needles))
