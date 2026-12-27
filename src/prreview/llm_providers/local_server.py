"""Start the local Ollama server when the fallback needs it and nobody started it.

Design note: `systemctl start ollama` needs sudo, which this program must never use. Running
`ollama serve` as the current user does not, as long as the user can read the installed models.
The server is started only when Gemini has failed AND Ollama does not answer, and it is stopped at the
end of the review: no orphan process, memory freed, port free again for the system service. It stays in
our process group, so cancelling a review from the web UI also stops it.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from prreview.config import Settings
from prreview.llm import LLMError

logger = logging.getLogger(__name__)

START_TIMEOUT_S = 30.0
POLL_INTERVAL_S = 0.3
# Folder of a user install, then folder of the Linux system service (readable by group `ollama`).
MODEL_DIRS = (Path("~/.ollama/models"), Path("/usr/share/ollama/.ollama/models"))


def find_models_dir(model: str, candidates: tuple[Path, ...] = MODEL_DIRS) -> Path | None:
    """Return the first models folder that contains `model` (for example `qwen2.5-coder:7b`)."""
    name, _, tag = model.partition(":")
    for candidate in candidates:
        root = candidate.expanduser()
        manifest = root / "manifests" / "registry.ollama.ai" / "library" / name / (tag or "latest")
        try:
            if manifest.is_file():
                return root
        except OSError:  # folder not readable by this user
            continue
    return None


class LocalOllamaServer:
    """Makes sure Ollama answers at `base_url`, starting it if needed; `stop()` ends what we started."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        binary: str | None = None,
        model_dirs: tuple[Path, ...] = MODEL_DIRS,
        start_timeout_s: float = START_TIMEOUT_S,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._binary = binary
        self._model_dirs = model_dirs
        self._start_timeout_s = start_timeout_s
        self._proc: subprocess.Popen[bytes] | None = None
        self.started = False

    @classmethod
    def from_settings(cls, settings: Settings) -> LocalOllamaServer:
        """Construct from `Settings`."""
        return cls(settings.llm_base_url, settings.llm_model_small)

    def is_up(self) -> bool:
        """True if an Ollama server answers."""
        try:
            with httpx.Client(timeout=2.0) as client:
                return client.get(f"{self._base_url}/api/version").status_code == 200
        except httpx.HTTPError:
            return False

    def ensure_running(self) -> None:
        """Start `ollama serve` if nothing answers. Raises `LLMError` when that is impossible."""
        if self.is_up():
            return
        parts = urlsplit(self._base_url)
        if parts.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise LLMError(f"Ollama does not answer at {parts.hostname}")
        binary = self._binary or shutil.which("ollama")
        if binary is None:
            raise LLMError("Ollama is not installed")
        models = find_models_dir(self._model, self._model_dirs)
        if models is None:
            raise LLMError(f"Ollama is off and model {self._model} was not found on this machine")
        logger.warning("Ollama is off; starting it for this review")
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "OLLAMA_HOST": f"127.0.0.1:{parts.port or 11434}",
            "OLLAMA_MODELS": str(models),
            "OLLAMA_NOPRUNE": "1",  # never touch the model files of the system service
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1",
        }
        try:
            self._proc = subprocess.Popen(
                [binary, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except OSError as exc:
            raise LLMError("Ollama could not be started") from exc
        self._wait_until_up()
        self.started = True

    def _wait_until_up(self) -> None:
        assert self._proc is not None
        deadline = time.monotonic() + self._start_timeout_s
        while time.monotonic() < deadline:
            if self.is_up():
                return
            if self._proc.poll() is not None:
                raise LLMError("Ollama stopped right after it was started")
            time.sleep(POLL_INTERVAL_S)
        self.stop()
        raise LLMError(f"Ollama did not start within {self._start_timeout_s:.0f} s")

    def stop(self) -> None:
        """Stop the server if this object started it (a server started by someone else is left alone)."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()  # Ollama also stops its model runner on SIGTERM
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
