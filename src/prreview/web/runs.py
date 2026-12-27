"""Subprocess-isolated PR review runner, queue manager, and SSE event tailer."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from prreview.config import Settings
from prreview.web.github import prepare_github_pr_repo
from prreview.web.security import (
    WebSecurityConfig,
    WebValidationError,
    build_child_env,
    safe_join_under,
    scrub_sensitive_text,
    validate_config_path,
    validate_git_sha,
    validate_repo_path,
    validate_run_id,
)
from prreview.web.status import MIN_AVAILABLE_RAM_MB, read_meminfo_mb

logger = logging.getLogger(__name__)

# Design note: 1 active subprocess + up to 2 pending runs = max 3 total in-flight jobs (4th -> 409).
MAX_IN_FLIGHT_JOBS = 3
STDOUT_LOG_CAP_BYTES = 5 * 1024 * 1024
STDERR_LOG_CAP_BYTES = 1 * 1024 * 1024
SSE_HEARTBEAT_INTERVAL_S = 15.0
SSE_POLL_INTERVAL_S = 0.15


class RunConflictError(Exception):
    """Raised when queue capacity or available RAM prevents starting/queueing a run."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.status_code = 409


class RunOptionsPayload(BaseModel):
    """Validated review execution options sent by the web UI."""

    model_config = ConfigDict(extra="forbid")

    llm: bool = True
    explain: bool = True
    triage: bool = True
    verify: bool = True
    synthesize: bool = True
    agents: bool = True  # LLM agents decide within limits; False = default rules
    mode: Literal["docker", "none"] | None = None
    config: str | None = None
    cleanup: bool = True


class CreateRunRequest(BaseModel):
    """Validated `POST /api/runs` JSON body (local repo+SHAs or read-only GitHub PR URL)."""

    model_config = ConfigDict(extra="forbid")

    repo: str | None = Field(default=None, min_length=1, max_length=1000)
    base: str | None = Field(default=None, min_length=7, max_length=40)
    head: str | None = Field(default=None, min_length=7, max_length=40)
    github_url: str | None = Field(default=None, min_length=10, max_length=500)
    options: RunOptionsPayload = Field(default_factory=RunOptionsPayload)


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _one_line(text: str, settings: Settings, limit: int = 300) -> str:
    collapsed = " ".join(text.split())
    return scrub_sensitive_text(collapsed, settings)[:limit]


def _default_cmd_builder(
    *,
    repo: Path,
    base: str,
    head: str,
    run_dir: Path,
    options: RunOptionsPayload,
    config_path: Path | None,
    settings: Settings,
) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "prreview",
        "review",
        "--repo",
        str(repo),
        "--base",
        base,
        "--head",
        head,
        "--out",
        str(run_dir),
        "--workdir",
        str(settings.prreview_workdir),
        "--json",
    ]
    if not options.llm:
        cmd.append("--no-llm")
    if not options.triage:
        cmd.append("--no-triage")
    if not options.explain:
        cmd.append("--no-explain")
    cmd.append("--agents" if options.agents else "--default-rules")
    cmd.append("--verify" if options.verify else "--no-verify")
    if options.mode is not None:
        cmd.extend(["--mode", options.mode])
    if config_path is not None:
        cmd.extend(["--config", str(config_path)])
    if options.cleanup:
        cmd.append("--cleanup")
    return cmd


def _drain_stream_capped(stream: Any, log_path: Path, cap_bytes: int) -> None:
    """Read subprocess stream incrementally, writing up to `cap_bytes` to disk without unbounded RAM."""
    written = 0
    truncated = False
    try:
        with log_path.open("wb") as fh:
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                if written < cap_bytes:
                    allowed = chunk[: cap_bytes - written]
                    fh.write(allowed)
                    written += len(allowed)
                    if len(allowed) < len(chunk) and not truncated:
                        fh.write(b"\n[OUTPUT TRUNCATED]\n")
                        truncated = True
                elif not truncated:
                    fh.write(b"\n[OUTPUT TRUNCATED]\n")
                    truncated = True
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    """Send SIGTERM then SIGKILL to the subprocess process group so grandchildren also exit."""
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None

    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
    else:
        try:
            proc.terminate()
        except OSError:
            pass

    try:
        proc.wait(timeout=2.0)
        return
    except subprocess.TimeoutExpired:
        pass

    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    else:
        try:
            proc.kill()
        except OSError:
            pass

    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


class RunManager:
    """Thread-backed subprocess queue manager for `prreview serve`."""

    def __init__(
        self,
        *,
        runs_dir: Path,
        settings: Settings,
        repo_root: Path,
        security: WebSecurityConfig,
        cmd_builder: Callable[..., list[str]] | None = None,
        mem_reader: Callable[[], int | None] | None = None,
        max_in_flight: int = MAX_IN_FLIGHT_JOBS,
        heartbeat_interval_s: float = SSE_HEARTBEAT_INTERVAL_S,
        poll_interval_s: float = SSE_POLL_INTERVAL_S,
    ) -> None:
        self.runs_dir = runs_dir.resolve()
        self.settings = settings
        self.repo_root = repo_root.resolve()
        self.security = security
        self._cmd_builder = cmd_builder or _default_cmd_builder
        self._mem_reader = mem_reader or (lambda: read_meminfo_mb()[0])
        self._max_in_flight = max_in_flight
        self.heartbeat_interval_s = heartbeat_interval_s
        self.poll_interval_s = poll_interval_s

        self._lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._cancel_flags: dict[str, threading.Event] = {}
        self._active_run_id: str | None = None
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._shutdown_event = threading.Event()
        self._worker_started = False
        self._worker: threading.Thread | None = None

    def startup(self) -> None:
        """Mark stale `running`/`queued` runs from prior crashes as failed and start the worker."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        for entry in sorted(self.runs_dir.iterdir()):
            if not entry.is_dir():
                continue
            meta_path = entry / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("status") in {"running", "queued"}:
                meta["status"] = "failed"
                meta["finished_at"] = _now_iso()
                meta["error"] = "Server restarted before run completed (orphan cleanup)."
                self._save_meta(meta_path, meta)

        with self._lock:
            if not self._worker_started:
                self._shutdown_event.clear()
                self._worker = threading.Thread(
                    target=self._worker_loop,
                    name="prreview-web-worker",
                    daemon=True,
                )
                self._worker.start()
                self._worker_started = True

    def shutdown(self) -> None:
        """Cancel any active subprocess and stop the worker cleanly."""
        self._shutdown_event.set()
        with self._lock:
            active_id = self._active_run_id
            proc = self._active_proc
            if active_id and active_id in self._cancel_flags:
                self._cancel_flags[active_id].set()
        if proc is not None and proc.poll() is None:
            _kill_process_group(proc)
        self._queue.put(None)
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=5.0)
        with self._lock:
            self._worker_started = False

    def _run_dir_for(self, run_id: str) -> Path:
        safe_id = validate_run_id(run_id)
        return safe_join_under(self.runs_dir, safe_id)

    def _read_meta(self, run_id: str) -> dict[str, Any]:
        run_dir = self._run_dir_for(run_id)
        meta_path = safe_join_under(run_dir, "meta.json")
        if not meta_path.is_file():
            raise WebValidationError(f"Run {run_id!r} not found", status_code=404)
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise WebValidationError(f"Corrupt run metadata: {exc}", status_code=500) from exc
        if not isinstance(data, dict):
            raise WebValidationError("Invalid run metadata format", status_code=500)
        return data

    @staticmethod
    def _save_meta(path: Path, meta: dict[str, Any]) -> None:
        """Replace the file in one step: the page polls it and must never read a half-written one."""
        temporary = path.with_name("meta.json.tmp")
        temporary.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)

    def _write_meta(self, run_dir: Path, meta: dict[str, Any]) -> None:
        with self._lock:
            self._save_meta(run_dir / "meta.json", meta)

    def _update_meta(self, run_id: str, **updates: Any) -> dict[str, Any]:
        run_dir = self._run_dir_for(run_id)
        with self._lock:
            meta_path = safe_join_under(run_dir, "meta.json")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.update(updates)
            self._save_meta(meta_path, meta)
            return dict(meta)

    def _count_in_flight_locked(self) -> int:
        if not self.runs_dir.is_dir():
            return 0
        count = 0
        for entry in self.runs_dir.iterdir():
            meta_path = entry / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("status") in {"queued", "running"}:
                count += 1
        return count

    def _check_memory_if_heavy(self, options: RunOptionsPayload) -> None:
        effective_mode = options.mode or self.settings.sandbox_mode
        needs_heavy = bool(options.llm) or effective_mode == "docker"
        if not needs_heavy:
            return
        avail_mb = self._mem_reader()
        if avail_mb is not None and avail_mb < MIN_AVAILABLE_RAM_MB:
            raise RunConflictError(
                f"Insufficient available memory: {avail_mb} MB < {MIN_AVAILABLE_RAM_MB} MB "
                "required for LLM/Docker review."
            )

    def submit(self, req: CreateRunRequest) -> dict[str, Any]:
        """Validate inputs, enforce RAM/queue guards, persist metadata, and enqueue subprocess job."""
        if req.github_url:
            gh_repo, gh_base, gh_head = prepare_github_pr_repo(req.github_url, self.settings)
            repo_str = str(gh_repo)
            raw_base = gh_base
            raw_head = gh_head
        elif req.repo and req.base and req.head:
            repo_str = req.repo
            raw_base = req.base
            raw_head = req.head
        else:
            raise WebValidationError(
                "Provide either (repo, base, head) or github_url",
                status_code=400,
            )

        repo_path = validate_repo_path(
            repo_str,
            self.security.allowed_roots,
            timeout_s=min(self.settings.tool_timeout_s, 15),
        )
        base_sha = validate_git_sha(raw_base, label="base")
        head_sha = validate_git_sha(raw_head, label="head")
        config_path = validate_config_path(
            req.options.config,
            repo_root=self.repo_root,
            allowed_roots=self.security.allowed_roots,
        )
        self._check_memory_if_heavy(req.options)

        with self._lock:
            if not self._worker_started:
                self._shutdown_event.clear()
                self._worker = threading.Thread(
                    target=self._worker_loop,
                    name="prreview-web-worker",
                    daemon=True,
                )
                self._worker.start()
                self._worker_started = True

            in_flight = self._count_in_flight_locked()
            if in_flight >= self._max_in_flight:
                raise RunConflictError(
                    f"Review queue limit reached ({in_flight}/{self._max_in_flight} active or queued)."
                )

            run_id = uuid.uuid4().hex[:16]
            run_dir = safe_join_under(self.runs_dir, run_id)
            run_dir.mkdir(parents=True, exist_ok=True)
            cmd = self._cmd_builder(
                repo=repo_path,
                base=base_sha,
                head=head_sha,
                run_dir=run_dir,
                options=req.options,
                config_path=config_path,
                settings=self.settings,
            )
            meta: dict[str, Any] = {
                "run_id": run_id,
                "status": "queued",
                "created_at": _now_iso(),
                "started_at": None,
                "finished_at": None,
                "exit_code": None,
                "error": None,
                "params": {
                    "repo": str(repo_path),
                    "base": base_sha,
                    "head": head_sha,
                    "options": req.options.model_dump(),
                    "config_resolved": str(config_path) if config_path is not None else None,
                },
                "cmd": cmd,
                "verdict": None,
                "impact_score": None,
                "findings_count": None,
            }
            self._save_meta(run_dir / "meta.json", meta)
            self._cancel_flags[run_id] = threading.Event()

        self._queue.put(run_id)
        return self._public_meta(meta)

    def _public_meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        """Strip internal command array and scrub any sensitive values from run metadata."""
        out = {k: v for k, v in meta.items() if k != "cmd"}
        if isinstance(out.get("error"), str):
            out["error"] = scrub_sensitive_text(out["error"], self.settings)
        return out

    def list_runs(self) -> list[dict[str, Any]]:
        """List all runs ordered newest-first."""
        if not self.runs_dir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for entry in self.runs_dir.iterdir():
            if not entry.is_dir():
                continue
            meta_path = entry / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta, dict) and meta.get("run_id"):
                    rows.append(self._public_meta(meta))
            except (OSError, ValueError):
                continue
        rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return rows

    def get_run(self, run_id: str) -> dict[str, Any]:
        """Return metadata plus `final.json` (if available) and whether `report.md` exists."""
        meta = self._read_meta(run_id)
        run_dir = self._run_dir_for(run_id)
        final_data: dict[str, Any] | None = None
        final_path = safe_join_under(run_dir, "final.json")
        if final_path.is_file():
            try:
                loaded = json.loads(final_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    final_data = loaded
            except (OSError, ValueError):
                final_data = None
        has_report = safe_join_under(run_dir, "report.md").is_file()
        trace_count = 0
        trace_path = safe_join_under(run_dir, "trace.jsonl")
        if trace_path.is_file():
            try:
                trace_count = sum(
                    1 for ln in trace_path.read_text(encoding="utf-8").splitlines() if ln.strip()
                )
            except OSError:
                trace_count = 0
        payload = self._public_meta(meta)
        payload["has_report"] = has_report
        payload["trace_events_count"] = trace_count
        payload["final"] = final_data
        payload["agents"] = self._read_agent_log(run_dir)
        return payload

    def _read_agent_log(self, run_dir: Path) -> dict[str, Any] | None:
        """Return the scrubbed `agents.json` of a run in agent mode, or None."""
        try:
            text = safe_join_under(run_dir, "agents.json").read_text(encoding="utf-8")
            loaded = json.loads(scrub_sensitive_text(text, self.settings))
        except (OSError, ValueError):
            return None
        return loaded if isinstance(loaded, dict) else None

    def get_report_markdown(self, run_id: str) -> str:
        """Return scrubbed `report.md` text for a finished run."""
        self._read_meta(run_id)
        run_dir = self._run_dir_for(run_id)
        report_path = safe_join_under(run_dir, "report.md")
        if not report_path.is_file():
            raise WebValidationError(f"Markdown report not ready for run {run_id!r}", status_code=404)
        return scrub_sensitive_text(report_path.read_text(encoding="utf-8"), self.settings)

    def cancel(self, run_id: str) -> dict[str, Any]:
        """Request cancellation for a queued or running review, killing its process group."""
        meta = self._read_meta(run_id)
        status = str(meta.get("status") or "")
        if status in {"done", "failed", "cancelled"}:
            return self._public_meta(meta)

        with self._lock:
            flag = self._cancel_flags.setdefault(run_id, threading.Event())
            flag.set()
            is_active = self._active_run_id == run_id
            proc = self._active_proc if is_active else None

        if status == "queued" and not is_active:
            updated = self._update_meta(
                run_id,
                status="cancelled",
                finished_at=_now_iso(),
                error="Cancelled before execution.",
            )
            return self._public_meta(updated)

        if proc is not None and proc.poll() is None:
            _kill_process_group(proc)

        updated = self._update_meta(
            run_id,
            status="cancelled",
            finished_at=_now_iso(),
            error="Cancelled by user.",
        )
        return self._public_meta(updated)

    def _worker_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            try:
                self._execute_run(item)
            except Exception as exc:  # pragma: no cover - defensive worker boundary
                logger.exception("Unexpected worker error for run %s: %s", item, exc)
                try:
                    self._update_meta(
                        item,
                        status="failed",
                        finished_at=_now_iso(),
                        error=_one_line(str(exc), self.settings),
                    )
                except WebValidationError:
                    pass
            finally:
                self._queue.task_done()

    def _execute_run(self, run_id: str) -> None:
        meta = self._read_meta(run_id)
        if meta.get("status") == "cancelled":
            return

        with self._lock:
            cancel_flag = self._cancel_flags.setdefault(run_id, threading.Event())
        if cancel_flag.is_set() or self._shutdown_event.is_set():
            self._update_meta(
                run_id,
                status="cancelled",
                finished_at=_now_iso(),
                error="Cancelled before execution.",
            )
            return

        opts = RunOptionsPayload.model_validate(meta.get("params", {}).get("options", {}))
        try:
            self._check_memory_if_heavy(opts)
        except RunConflictError as exc:
            self._update_meta(
                run_id,
                status="failed",
                finished_at=_now_iso(),
                error=_one_line(str(exc), self.settings),
            )
            return

        run_dir = self._run_dir_for(run_id)
        cmd = meta.get("cmd")
        if not isinstance(cmd, list) or not cmd:
            self._update_meta(
                run_id,
                status="failed",
                finished_at=_now_iso(),
                error="Missing subprocess command.",
            )
            return

        self._update_meta(run_id, status="running", started_at=_now_iso())

        stdout_log = run_dir / "stdout.log"
        stderr_log = run_dir / "stderr.log"
        proc = subprocess.Popen(
            [str(part) for part in cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=build_child_env(),
            cwd=str(self.repo_root),
            start_new_session=True,
        )
        with self._lock:
            self._active_run_id = run_id
            self._active_proc = proc

        t_out = threading.Thread(
            target=_drain_stream_capped,
            args=(proc.stdout, stdout_log, STDOUT_LOG_CAP_BYTES),
            daemon=True,
        )
        t_err = threading.Thread(
            target=_drain_stream_capped,
            args=(proc.stderr, stderr_log, STDERR_LOG_CAP_BYTES),
            daemon=True,
        )
        t_out.start()
        t_err.start()

        deadline = time.monotonic() + float(self.settings.run_timeout_s)
        timed_out = False
        try:
            while proc.poll() is None:
                if cancel_flag.is_set() or self._shutdown_event.is_set():
                    _kill_process_group(proc)
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    _kill_process_group(proc)
                    break
                time.sleep(0.05)
        finally:
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            with self._lock:
                self._active_run_id = None
                self._active_proc = None

        rc = proc.returncode
        if cancel_flag.is_set() or self._shutdown_event.is_set():
            self._update_meta(
                run_id,
                status="cancelled",
                finished_at=_now_iso(),
                exit_code=rc,
                error="Cancelled by user.",
            )
            return

        if timed_out:
            self._update_meta(
                run_id,
                status="failed",
                finished_at=_now_iso(),
                exit_code=rc,
                error=f"Review subprocess timed out after {self.settings.run_timeout_s}s.",
            )
            return

        final_path = run_dir / "final.json"
        if rc == 0 and final_path.is_file():
            verdict = None
            impact = None
            findings_count = None
            try:
                final_data = json.loads(final_path.read_text(encoding="utf-8"))
                if isinstance(final_data, dict):
                    verdict = final_data.get("verdict")
                    impact = final_data.get("impact_score")
                    findings_count = len(final_data.get("findings", []))
            except (OSError, ValueError):
                pass
            self._update_meta(
                run_id,
                status="done",
                finished_at=_now_iso(),
                exit_code=0,
                error=None,
                verdict=verdict,
                impact_score=impact,
                findings_count=findings_count,
            )
            return

        err_msg = f"Review exited with code {rc}"
        if stderr_log.is_file():
            try:
                lines = [
                    ln.strip()
                    for ln in stderr_log.read_text(encoding="utf-8", errors="replace").splitlines()
                    if ln.strip()
                ]
                if lines:
                    err_msg = lines[-1]
            except OSError:
                pass
        self._update_meta(
            run_id,
            status="failed",
            finished_at=_now_iso(),
            exit_code=rc,
            error=_one_line(err_msg, self.settings),
        )

    async def stream_events(self, run_id: str, is_disconnected: Callable[[], Any]) -> AsyncIterator[str]:
        """Yield Server-Sent Events tailing `trace.jsonl` plus status, heartbeat, and final `done`."""
        meta = self._read_meta(run_id)
        run_dir = self._run_dir_for(run_id)
        trace_path = safe_join_under(run_dir, "trace.jsonl")

        sent_lines = 0
        last_status: str | None = None
        last_heartbeat = time.monotonic()

        while True:
            if await is_disconnected():
                return

            meta = self._read_meta(run_id)
            cur_status = str(meta.get("status") or "")

            if trace_path.is_file():
                try:
                    raw_lines = trace_path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    raw_lines = []
                while sent_lines < len(raw_lines):
                    line = raw_lines[sent_lines].strip()
                    sent_lines += 1
                    if not line:
                        continue
                    if '"agent_step"' in line:  # free text written by the model
                        line = scrub_sensitive_text(line, self.settings)
                    try:
                        parsed = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("error"), str):
                            parsed["error"] = scrub_sensitive_text(parsed["error"], self.settings)
                        yield f"event: stage\ndata: {json.dumps(parsed)}\n\n"
                        last_heartbeat = time.monotonic()

            if cur_status != last_status:
                last_status = cur_status
                status_payload = {
                    "run_id": run_id,
                    "status": cur_status,
                    "error": _one_line(str(meta.get("error") or ""), self.settings)
                    if meta.get("error")
                    else None,
                }
                yield f"event: status\ndata: {json.dumps(status_payload)}\n\n"
                last_heartbeat = time.monotonic()

            if cur_status in {"done", "failed", "cancelled"}:
                done_payload = self._public_meta(meta)
                yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
                return

            if (time.monotonic() - last_heartbeat) >= self.heartbeat_interval_s:
                yield f"event: heartbeat\ndata: {json.dumps({'ts': _now_iso()})}\n\n"
                last_heartbeat = time.monotonic()

            await asyncio.sleep(self.poll_interval_s)
