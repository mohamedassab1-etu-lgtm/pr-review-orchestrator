"""Offline tests of the automatic start of Ollama (with a fake `ollama` program)."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

from prreview.config import Settings
from prreview.llm import FakeLLM, LLMError
from prreview.llm_providers.local_server import LocalOllamaServer, find_models_dir
from prreview.llm_providers.router import build_route

MODEL = "qwen-test:7b"
FAKE_OLLAMA = """#!{python}
import http.server, os
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{{}}")
    def log_message(self, *a): pass
host, port = os.environ["OLLAMA_HOST"].split(":")
assert os.environ["OLLAMA_NOPRUNE"] == "1" and "GEMINI_API_KEY" not in os.environ
http.server.HTTPServer((host, int(port)), H).serve_forever()
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _models(tmp_path: Path) -> Path:
    manifest = tmp_path / "models" / "manifests" / "registry.ollama.ai" / "library" / "qwen-test" / "7b"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    return tmp_path / "models"


def _program(tmp_path: Path, text: str) -> str:
    path = tmp_path / "ollama"
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _server(tmp_path: Path, program: str) -> LocalOllamaServer:
    return LocalOllamaServer(
        f"http://127.0.0.1:{_free_port()}",
        MODEL,
        binary=program,
        model_dirs=(_models(tmp_path),),
        start_timeout_s=15,
    )


def test_starts_when_off_and_stops_at_the_end(tmp_path: Path) -> None:
    server = _server(tmp_path, _program(tmp_path, FAKE_OLLAMA.format(python=sys.executable)))
    assert not server.is_up()
    server.ensure_running()
    assert server.started and server.is_up()
    server.stop()
    assert not server.is_up()


def test_running_server_is_neither_restarted_nor_stopped(tmp_path: Path) -> None:
    first = _server(tmp_path, _program(tmp_path, FAKE_OLLAMA.format(python=sys.executable)))
    first.ensure_running()
    try:
        second = LocalOllamaServer(first._base_url, MODEL, binary="/does/not/exist")
        second.ensure_running()
        second.stop()
        assert not second.started
        assert first.is_up()
    finally:
        first.stop()


def test_program_that_exits_at_once_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(LLMError, match="stopped right after"):
        _server(tmp_path, _program(tmp_path, "#!/bin/sh\nexit 1\n")).ensure_running()


def test_remote_host_and_missing_model_are_never_started(tmp_path: Path) -> None:
    with pytest.raises(LLMError, match="does not answer"):
        LocalOllamaServer("http://ollama.invalid:11434", MODEL).ensure_running()
    url = f"http://127.0.0.1:{_free_port()}"
    with pytest.raises(LLMError, match="not found"):
        LocalOllamaServer(url, MODEL, binary="x", model_dirs=(tmp_path,)).ensure_running()
    assert find_models_dir(MODEL, (tmp_path / "none", _models(tmp_path))) == tmp_path / "models"


def test_route_starts_the_server_only_after_gemini_fails(tmp_path: Path) -> None:
    server = _server(tmp_path, _program(tmp_path, FAKE_OLLAMA.format(python=sys.executable)))
    qwen = FakeLLM(["{}"], model=MODEL)
    route = build_route(
        Settings(llm_provider="gemini", llm_cache_dir=tmp_path / "cache"),
        primary=FakeLLM(["{}"], model="gemini-test"),  # one good answer, then failure
        fallback_small=qwen,
        fallback_large=qwen,
        server=server,
    )
    assert route is not None
    try:
        route.small.chat("s", "first")
        assert not server.started
        route.small.chat("s", "second")
        assert server.started and len(qwen.calls) == 1
        assert "Ollama was off, so it was started" in route.notices()[1]
    finally:
        route.close()
    assert not server.is_up()


def test_failed_local_model_is_not_tried_again_in_the_same_review(tmp_path: Path) -> None:
    qwen = FakeLLM([], model=MODEL)
    route = build_route(
        Settings(llm_provider="gemini", llm_cache_dir=tmp_path / "cache"),
        primary=FakeLLM([], model="gemini-test"),
        fallback_small=qwen,
        fallback_large=qwen,
    )
    assert route is not None
    for user in ("a", "b"):
        with pytest.raises(LLMError):
            route.small.chat("s", user)
    assert len(qwen.calls) == 1
