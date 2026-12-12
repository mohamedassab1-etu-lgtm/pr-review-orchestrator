"""Unit and lightweight E2E tests for Phase 7a local web backend (`src/prreview/web/`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from prreview.cli import app as cli_app
from prreview.config import Settings
from prreview.web.app import create_app
from prreview.web.runs import RunManager
from prreview.web.security import WebSecurityConfig, WebValidationError, build_child_env, validate_bind_host
from prreview.web.status import reset_status_cache

_BASE_URL = "http://127.0.0.1:8765"
_TOKEN = "test-secret-launch-token-123456"
_REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "prreview_workdir": tmp_path / "workdir",
        "trace_dir": tmp_path / "traces",
        "llm_cache_dir": tmp_path / "llm_cache",
        "sandbox_mode": "none",
        "run_timeout_s": 120,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _init_tiny_git_repo(repo_dir: Path) -> tuple[str, str]:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(repo_dir.parent),
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "tester@example.com",
        "GIT_COMMITTER_NAME": "Tester",
        "GIT_COMMITTER_EMAIL": "tester@example.com",
    }

    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return proc.stdout.strip()

    git("init", "-b", "main")
    (repo_dir / "app.py").write_text("def hello():\n    return 'a'\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "base")
    base_sha = git("rev-parse", "HEAD")

    (repo_dir / "app.py").write_text("def hello():\n    return 'b'\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "head")
    head_sha = git("rev-parse", "HEAD")
    return base_sha, head_sha


def _build_test_client(
    tmp_path: Path,
    *,
    settings: Settings | None = None,
    repo_root: Path | None = None,
    manager: RunManager | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
    max_body_bytes: int = 64 * 1024,
) -> tuple[TestClient, RunManager]:
    cfg = settings or _make_settings(tmp_path)
    root = repo_root or _REPO_ROOT
    sec = WebSecurityConfig(
        host="127.0.0.1",
        port=8765,
        token=_TOKEN,
        allowed_roots=allowed_roots
        or ((tmp_path / "workdir").resolve(), (root / "data" / "repos").resolve()),
        max_body_bytes=max_body_bytes,
    )
    mgr = manager or RunManager(
        runs_dir=tmp_path / "ui_runs",
        settings=cfg,
        repo_root=root,
        security=sec,
    )
    web_app = create_app(cfg, security=sec, repo_root=root, runs_dir=tmp_path / "ui_runs", manager=mgr)
    return TestClient(web_app, base_url=_BASE_URL), mgr


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    out = {"X-Prreview-Token": _TOKEN}
    if extra:
        out.update(extra)
    return out


def test_web_auth_token_required_and_security_headers(tmp_path: Path) -> None:
    reset_status_cache()
    client, _ = _build_test_client(tmp_path)
    with client:
        # Static root is allowed without API token and carries CSP + hardening headers.
        r_index = client.get("/")
        assert r_index.status_code == 200
        csp = r_index.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert r_index.headers.get("X-Content-Type-Options") == "nosniff"
        assert r_index.headers.get("Referrer-Policy") == "no-referrer"

        # Every /api call strictly requires X-Prreview-Token (no query-string fallback).
        assert client.get("/api/about").status_code == 401
        assert client.get("/api/about", headers={"X-Prreview-Token": "wrong"}).status_code == 401
        assert client.get(f"/api/about?token={_TOKEN}").status_code == 401

        r_ok = client.get("/api/about", headers=_headers())
        assert r_ok.status_code == 200
        assert r_ok.headers.get("Cache-Control") == "no-store"
        assert "default-src 'self'" in r_ok.headers.get("Content-Security-Policy", "")


def test_web_host_rebinding_origin_csrf_and_body_cap(tmp_path: Path) -> None:
    client, _ = _build_test_client(tmp_path, max_body_bytes=256)
    with client:
        assert client.get("/api/about", headers=_headers({"Host": "evil.example:8765"})).status_code == 403
        assert client.get("/api/about", headers=_headers({"Host": "127.0.0.1:9999"})).status_code == 403
        assert client.get("/api/about", headers=_headers({"Host": "testserver"})).status_code == 403

        r_csrf = client.post(
            "/api/runs",
            json={"repo": "x", "base": "1234567", "head": "89abcdef"},
            headers=_headers({"Origin": "http://evil.example"}),
        )
        assert r_csrf.status_code == 403

        r_null_origin = client.post(
            "/api/runs",
            json={"repo": "x", "base": "1234567", "head": "89abcdef"},
            headers=_headers({"Origin": "null"}),
        )
        assert r_null_origin.status_code == 403

        huge_payload = {"repo": "a" * 400, "base": "1234567", "head": "89abcdef"}
        r_big = client.post("/api/runs", json=huge_payload, headers=_headers())
        assert r_big.status_code == 413

    with pytest.raises(WebValidationError):
        validate_bind_host("0.0.0.0", unsafe_bind=False)
    assert validate_bind_host("0.0.0.0", unsafe_bind=True) == "0.0.0.0"
    assert validate_bind_host("127.0.0.1", unsafe_bind=False) == "127.0.0.1"


def test_web_path_traversal_repo_roots_and_sha_validation(tmp_path: Path) -> None:
    allowed_git = tmp_path / "workdir" / "allowed_repo"
    base_sha, head_sha = _init_tiny_git_repo(allowed_git)
    outside_git = tmp_path / "outside_repo"
    _init_tiny_git_repo(outside_git)
    non_git = tmp_path / "workdir" / "not_git"
    non_git.mkdir(parents=True)

    client, _ = _build_test_client(tmp_path)
    with client:
        assert client.get("/api/runs/not_hex_id", headers=_headers()).status_code == 400
        assert client.get("/api/runs/%2e%2e", headers=_headers()).status_code in {400, 404}
        assert client.get("/api/runs/..a", headers=_headers()).status_code == 400
        assert client.get("/api/runs/..%2fbad", headers=_headers()).status_code in {400, 404}
        assert client.get("/api/replays/..a", headers=_headers()).status_code == 400
        assert client.get("/static/..%2f..%2fpyproject.toml").status_code == 400

        r_outside = client.post(
            "/api/runs",
            json={"repo": str(outside_git), "base": base_sha, "head": head_sha},
            headers=_headers({"Origin": _BASE_URL}),
        )
        assert r_outside.status_code == 403

        r_nongit = client.post(
            "/api/runs",
            json={"repo": str(non_git), "base": base_sha, "head": head_sha},
            headers=_headers(),
        )
        assert r_nongit.status_code == 400

        r_bad_sha = client.post(
            "/api/runs",
            json={"repo": str(allowed_git), "base": "main;rm", "head": head_sha},
            headers=_headers(),
        )
        assert r_bad_sha.status_code == 400


def _write_fake_child_script(script_path: Path) -> None:
    script_path.write_text(
        """
import json, os, subprocess, sys, time
from pathlib import Path

mode = sys.argv[1]
out_dir = Path(sys.argv[2])
out_dir.mkdir(parents=True, exist_ok=True)
trace = out_dir / "trace.jsonl"

def emit(node: str, status: str = "ok") -> None:
    line = json.dumps({
        "ts": "2026-12-11T00:00:00+00:00",
        "run_id": "fake1234",
        "node": node,
        "status": status,
        "seconds": 0.01,
        "tokens_in": 0,
        "tokens_out": 0,
        "error": None,
    })
    with trace.open("a", encoding="utf-8") as fh:
        fh.write(line + "\\n")

if mode == "sleep_with_grandchild":
    pid_file = Path(sys.argv[3])
    gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pid_file.write_text(str(gc.pid), encoding="utf-8")
    emit("ingest")
    time.sleep(60)
elif mode == "sse_complete":
    emit("ingest")
    time.sleep(0.15)
    emit("dependency")
    final_obj = {"verdict": "comment", "impact_score": 20, "summary": "ok", "findings": []}
    (out_dir / "final.json").write_text(json.dumps(final_obj), encoding="utf-8")
    (out_dir / "report.md").write_text("# Fake Report\\n", encoding="utf-8")
    print(json.dumps(final_obj))
elif mode == "slow_timeout":
    emit("ingest")
    time.sleep(10)
elif mode == "heartbeat":
    emit("ingest")
    time.sleep(0.35)
    final_obj = {"verdict": "approve", "impact_score": 0, "summary": "ok", "findings": []}
    (out_dir / "final.json").write_text(json.dumps(final_obj), encoding="utf-8")
    (out_dir / "report.md").write_text("# Heartbeat OK\\n", encoding="utf-8")
""",
        encoding="utf-8",
    )


def _assert_pid_dead(pid: int, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail(f"Process {pid} survived cancel/timeout killpg")


def test_web_queue_cap_cancel_process_group_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "workdir" / "toy"
    base_sha, head_sha = _init_tiny_git_repo(repo)
    fake_script = tmp_path / "fake_child.py"
    _write_fake_child_script(fake_script)
    gc_pid_file = tmp_path / "grandchild.pid"

    def fake_cmd_builder(*, run_dir: Path, **_: Any) -> list[str]:
        return [sys.executable, str(fake_script), "sleep_with_grandchild", str(run_dir), str(gc_pid_file)]

    cfg = _make_settings(tmp_path, run_timeout_s=30)
    sec = WebSecurityConfig(host="127.0.0.1", port=8765, token=_TOKEN, allowed_roots=(repo.parent.resolve(),))
    mgr = RunManager(
        runs_dir=tmp_path / "ui_runs",
        settings=cfg,
        repo_root=_REPO_ROOT,
        security=sec,
        cmd_builder=fake_cmd_builder,
        mem_reader=lambda: 8000,
    )
    client, _ = _build_test_client(
        tmp_path, settings=cfg, manager=mgr, allowed_roots=(repo.parent.resolve(),)
    )

    monkeypatch.setenv("PRREVIEW_UI_TOKEN", "must_never_leak_to_child")
    assert "PRREVIEW_UI_TOKEN" not in build_child_env()

    payload = {
        "repo": str(repo),
        "base": base_sha,
        "head": head_sha,
        "options": {"llm": False, "mode": "none"},
    }
    with client:
        r1 = client.post("/api/runs", json=payload, headers=_headers())
        r2 = client.post("/api/runs", json=payload, headers=_headers())
        r3 = client.post("/api/runs", json=payload, headers=_headers())
        r4 = client.post("/api/runs", json=payload, headers=_headers())
        assert r1.status_code == 200
        assert r2.status_code == 200 and r2.json()["status"] == "queued"
        assert r3.status_code == 200 and r3.json()["status"] == "queued"
        assert r4.status_code == 409

        # Wait until grandchild pidfile appears from run 1, then cancel r1 and queued r2/r3.
        deadline = time.monotonic() + 5.0
        while not gc_pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert gc_pid_file.is_file()
        gc_pid = int(gc_pid_file.read_text(encoding="utf-8").strip())

        rc2 = client.post(f"/api/runs/{r2.json()['run_id']}/cancel", headers=_headers())
        rc3 = client.post(f"/api/runs/{r3.json()['run_id']}/cancel", headers=_headers())
        rc1 = client.post(f"/api/runs/{r1.json()['run_id']}/cancel", headers=_headers())
        assert rc1.status_code == 200 and rc1.json()["status"] == "cancelled"
        assert rc2.json()["status"] == "cancelled"
        assert rc3.json()["status"] == "cancelled"
        _assert_pid_dead(gc_pid)

    # Verify timeout handling kills slow child cleanly.
    timeout_cfg = replace(cfg, run_timeout_s=1)
    mgr_timeout = RunManager(
        runs_dir=tmp_path / "ui_runs_timeout",
        settings=timeout_cfg,
        repo_root=_REPO_ROOT,
        security=sec,
        cmd_builder=lambda *, run_dir, **_: [sys.executable, str(fake_script), "slow_timeout", str(run_dir)],
        mem_reader=lambda: 8000,
    )
    client_t, _ = _build_test_client(
        tmp_path, settings=timeout_cfg, manager=mgr_timeout, allowed_roots=(repo.parent.resolve(),)
    )
    with client_t:
        rt = client_t.post("/api/runs", json=payload, headers=_headers())
        run_id = rt.json()["run_id"]
        deadline = time.monotonic() + 5.0
        state = "queued"
        while time.monotonic() < deadline:
            info = client_t.get(f"/api/runs/{run_id}", headers=_headers()).json()
            state = info["status"]
            if state in {"done", "failed", "cancelled"}:
                assert "timed out" in (info.get("error") or "").lower()
                break
            time.sleep(0.05)
        assert state == "failed"


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_obj: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_obj = json.loads(line.split(":", 1)[1].strip())
        events.append((ev_name, data_obj))
    return events


def test_web_sse_events_order_reconnect_and_heartbeat(tmp_path: Path) -> None:
    repo = tmp_path / "workdir" / "toy_sse"
    base_sha, head_sha = _init_tiny_git_repo(repo)
    fake_script = tmp_path / "fake_sse.py"
    _write_fake_child_script(fake_script)

    cfg = _make_settings(tmp_path)
    sec = WebSecurityConfig(host="127.0.0.1", port=8765, token=_TOKEN, allowed_roots=(repo.parent.resolve(),))
    mgr = RunManager(
        runs_dir=tmp_path / "ui_runs_sse",
        settings=cfg,
        repo_root=_REPO_ROOT,
        security=sec,
        cmd_builder=lambda *, run_dir, **_: [sys.executable, str(fake_script), "sse_complete", str(run_dir)],
        mem_reader=lambda: 8000,
    )
    client, _ = _build_test_client(
        tmp_path, settings=cfg, manager=mgr, allowed_roots=(repo.parent.resolve(),)
    )
    payload = {
        "repo": str(repo),
        "base": base_sha,
        "head": head_sha,
        "options": {"llm": False, "mode": "none"},
    }

    with client:
        res = client.post("/api/runs", json=payload, headers=_headers())
        run_id = res.json()["run_id"]
        sse_resp = client.get(f"/api/runs/{run_id}/events", headers=_headers())
        assert sse_resp.status_code == 200
        events = _parse_sse(sse_resp.text)
        stage_nodes = [d["node"] for ev, d in events if ev == "stage"]
        assert stage_nodes == ["ingest", "dependency"]
        assert events[-1][0] == "done"
        assert events[-1][1]["status"] == "done"

        # Reconnecting after completion still replays already-written stage events + done.
        replay_resp = client.get(f"/api/runs/{run_id}/events", headers=_headers())
        replay_events = _parse_sse(replay_resp.text)
        assert [d["node"] for ev, d in replay_events if ev == "stage"] == ["ingest", "dependency"]
        assert replay_events[-1][0] == "done"

        # Heartbeat check with short interval.
        mgr.heartbeat_interval_s = 0.05
        mgr.poll_interval_s = 0.02
        mgr._cmd_builder = lambda *, run_dir, **_: [
            sys.executable,
            str(fake_script),
            "heartbeat",
            str(run_dir),
        ]
        hb_run = client.post("/api/runs", json=payload, headers=_headers()).json()["run_id"]
        hb_events = _parse_sse(client.get(f"/api/runs/{hb_run}/events", headers=_headers()).text)
        assert any(ev == "heartbeat" for ev, _ in hb_events)


def test_web_memory_guard_and_orphan_cleanup(tmp_path: Path) -> None:
    repo = tmp_path / "workdir" / "toy_mem"
    base_sha, head_sha = _init_tiny_git_repo(repo)
    runs_dir = tmp_path / "ui_runs_mem"
    stale_dir = runs_dir / "abcdef1234567890"
    stale_dir.mkdir(parents=True)
    (stale_dir / "meta.json").write_text(
        json.dumps({"run_id": "abcdef1234567890", "status": "running", "created_at": "2026-12-11T00:00:00Z"}),
        encoding="utf-8",
    )

    cfg = _make_settings(tmp_path, sandbox_mode="docker")
    sec = WebSecurityConfig(host="127.0.0.1", port=8765, token=_TOKEN, allowed_roots=(repo.parent.resolve(),))
    mgr = RunManager(
        runs_dir=runs_dir,
        settings=cfg,
        repo_root=_REPO_ROOT,
        security=sec,
        cmd_builder=lambda *, run_dir, **_: [sys.executable, "-c", "pass"],
        mem_reader=lambda: 1500,
    )
    client, _ = _build_test_client(
        tmp_path, settings=cfg, manager=mgr, allowed_roots=(repo.parent.resolve(),)
    )
    with client:
        stale = client.get("/api/runs/abcdef1234567890", headers=_headers()).json()
        assert stale["status"] == "failed"
        assert "orphan" in (stale.get("error") or "").lower()

        r_blocked = client.post(
            "/api/runs",
            json={
                "repo": str(repo),
                "base": base_sha,
                "head": head_sha,
                "options": {"llm": True, "mode": "docker"},
            },
            headers=_headers(),
        )
        assert r_blocked.status_code == 409
        assert "memory" in r_blocked.json()["detail"].lower()


def test_web_status_degraded_and_no_secret_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reset_status_cache()
    fake_secret = "ghp_FakeSecretValueMustNeverLeak987654"
    monkeypatch.setenv("GITHUB_TOKEN", fake_secret)
    cfg = _make_settings(tmp_path, github_token=fake_secret)

    def broken_run(*_args: Any, **_kwargs: Any) -> Any:
        raise FileNotFoundError("docker binary missing")

    class BrokenHttpxClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> BrokenHttpxClient:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def get(self, *_args: Any, **_kwargs: Any) -> Any:
            raise httpx.ConnectError("ollama down")

    monkeypatch.setattr("prreview.web.status.subprocess.run", broken_run)
    monkeypatch.setattr("prreview.web.status.httpx.Client", BrokenHttpxClient)

    client, _ = _build_test_client(tmp_path, settings=cfg)
    with client:
        r = client.get("/api/status?refresh=true", headers=_headers())
        assert r.status_code == 200
        body = r.json()
        assert body["docker"]["reachable"] is False
        assert body["docker"]["status"] == "red"
        assert body["ollama"]["reachable"] is False
        assert body["ollama"]["status"] == "red"
        assert body["github_token_configured"] is True
        assert fake_secret not in r.text


def _assert_no_abs_paths(obj: Any, repo_root: Path) -> None:
    root_str = str(repo_root.resolve())
    if isinstance(obj, dict):
        for v in obj.values():
            _assert_no_abs_paths(v, repo_root)
    elif isinstance(obj, list):
        for v in obj:
            _assert_no_abs_paths(v, repo_root)
    elif isinstance(obj, str):
        assert root_str not in obj
        assert not obj.startswith("/")


def test_web_eval_endpoints_real_and_missing(tmp_path: Path) -> None:
    # Missing files return graceful available=False payloads (never 500).
    empty_root = tmp_path / "empty_proj"
    empty_root.mkdir()
    c_missing, _ = _build_test_client(tmp_path, repo_root=empty_root)
    with c_missing:
        assert c_missing.get("/api/eval/summary", headers=_headers()).json()["available"] is False
        assert c_missing.get("/api/eval/final", headers=_headers()).json()["available"] is False
        assert c_missing.get("/api/eval/stress", headers=_headers()).json()["available"] is False
        assert c_missing.get("/api/eval/manifest", headers=_headers()).json()["available"] is False
        assert c_missing.get("/api/eval/runs/b3_full_test", headers=_headers()).status_code == 404

    # Real committed TEST results at test-results-final.
    c_real, _ = _build_test_client(tmp_path, repo_root=_REPO_ROOT)
    with c_real:
        final_res = c_real.get("/api/eval/final", headers=_headers())
        assert final_res.status_code == 200
        final_data = final_res.json()
        assert final_data["available"] is True
        _assert_no_abs_paths(final_data, _REPO_ROOT)

        b3_test = final_data["summaries"]["b3_full_test"]
        assert "bootstrap_95ci" in b3_test
        assert b3_test["cache_note"] is not None
        assert "cache" in b3_test["cache_note"].lower()
        assert final_data["ledger"]["dev_freeze_commit"] is not None
        assert final_data["ledger"]["manifest_hash"] is not None
        assert final_data["ledger"]["configs"]["b3_full"]["status"] == "completed"
        assert "b3_full_test_minus_b0_diff_llm_test" in final_data["paired"]

        sum_res = c_real.get("/api/eval/summary", headers=_headers())
        assert sum_res.status_code == 200
        _assert_no_abs_paths(sum_res.json(), _REPO_ROOT)

        stress_res = c_real.get("/api/eval/stress", headers=_headers())
        assert stress_res.status_code == 200
        assert stress_res.json()["overall"]["wrongly_confirmed"] == 0

        man_res = c_real.get("/api/eval/manifest?split=test&page=1&page_size=5", headers=_headers())
        assert man_res.status_code == 200
        man_data = man_res.json()
        assert man_data["available"] is True
        assert len(man_data["items"]) == 5
        _assert_no_abs_paths(man_data, _REPO_ROOT)


def test_web_scenarios_replays_github_and_cli_serve_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # CLI guard refuses non-loopback host without --unsafe-bind.
    runner = CliRunner()
    bad_cli = runner.invoke(cli_app, ["serve", "--host", "0.0.0.0"])
    assert bad_cli.exit_code == 1
    assert "non-loopback" in (bad_cli.stderr or bad_cli.stdout).lower()

    # Empty replays dir + scenarios built once + mocked GitHub preview.
    def mock_transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/octo/demo/pulls/42":
            return httpx.Response(
                200,
                json={
                    "title": "Demo PR",
                    "state": "open",
                    "base": {"sha": "1111111"},
                    "head": {"sha": "2222222"},
                    "changed_files": 3,
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        "prreview.web.app.fetch_github_pr_preview",
        lambda url, cfg: __import__(
            "prreview.web.github", fromlist=["fetch_github_pr_preview"]
        ).fetch_github_pr_preview(url, cfg, transport=httpx.MockTransport(mock_transport)),
    )

    client, _ = _build_test_client(tmp_path)
    with client:
        replays = client.get("/api/replays", headers=_headers()).json()
        # Phase 7c commits recorded replays under demo/replays, so check the shape, not emptiness.
        assert isinstance(replays["replays"], list)
        for entry in replays["replays"]:
            assert {"name", "verdict", "findings_count"} <= set(entry)

        scen = client.get("/api/scenarios", headers=_headers())
        assert scen.status_code == 200
        toy_list = scen.json()["toy"]["scenarios"]
        assert len(toy_list) == 13
        ar1 = next(item for item in toy_list if item["branch"] == "regress/ar1-cycle")
        assert ar1["expected_verdict"] == "comment"

        gh_ok = client.post(
            "/api/github/preview",
            json={"url": "https://github.com/octo/demo/pull/42"},
            headers=_headers(),
        )
        assert gh_ok.status_code == 200
        assert gh_ok.json()["base_sha"] == "1111111"
        assert gh_ok.json()["posting_disabled"] is True

        gh_bad = client.post(
            "/api/github/preview",
            json={"url": "https://evil.example/octo/demo/pull/42"},
            headers=_headers(),
        )
        assert gh_bad.status_code == 400


def test_web_real_e2e_review_ar1_cycle(tmp_path: Path) -> None:
    """Real subprocess review E2E via FastAPI + RunManager on `regress/ar1-cycle` (--no-llm)."""
    client, _ = _build_test_client(tmp_path)
    with client:
        scen = client.get("/api/scenarios", headers=_headers()).json()
        ar1 = next(item for item in scen["toy"]["scenarios"] if item["branch"] == "regress/ar1-cycle")

        create_res = client.post(
            "/api/runs",
            json={
                "repo": ar1["repo"],
                "base": ar1["base_sha"],
                "head": ar1["head_sha"],
                "options": {
                    "llm": False,
                    "explain": False,
                    "triage": False,
                    "verify": True,
                    "mode": "none",
                    "config": ar1["arch_config"],
                    "cleanup": True,
                },
            },
            headers=_headers(),
        )
        assert create_res.status_code == 200
        run_id = create_res.json()["run_id"]

        deadline = time.monotonic() + 30.0
        run_info: dict[str, Any] = {}
        while time.monotonic() < deadline:
            run_info = client.get(f"/api/runs/{run_id}", headers=_headers()).json()
            if run_info["status"] in {"done", "failed", "cancelled"}:
                break
            time.sleep(0.2)

        assert run_info["status"] == "done", run_info
        assert run_info["final"] is not None
        assert run_info["final"]["verdict"] == "comment"

        md_res = client.get(f"/api/runs/{run_id}/report.md", headers=_headers())
        assert md_res.status_code == 200
        assert "comment" in md_res.text.lower()


def test_sandbox_entry_never_imports_web() -> None:
    """Ensure the analyser container entrypoint never imports web/FastAPI/uvicorn modules."""
    code = (
        "import sys, prreview.sandbox_entry; "
        "bad = [m for m in sys.modules if m.startswith(('prreview.web', 'fastapi', 'uvicorn'))]; "
        "assert not bad, bad"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
