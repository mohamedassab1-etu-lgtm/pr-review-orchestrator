"""`prreview demo check`: the preflight checklist to run before a live demo.

Each item is green or red, and every red item carries the exact fix. Exit code 1 if anything is red.
`evaluate()` is a pure function (easy to test); `collect_inputs()` does the probing.

Design note: the original prompt asked for "more than 5 GB free with the model warm". On this 9.7 GB
WSL setup the warm 7B model alone takes about 5 GB, so that is impossible; we use the web app's own
run guard instead (3 GB available, `MIN_AVAILABLE_RAM_MB`), which is what a live run actually needs.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prreview.config import Settings
from prreview.demo.scenarios import build_scenarios, demo_root, load_toy_module
from prreview.web.status import MIN_AVAILABLE_RAM_MB, get_system_status

DEFAULT_PORT = 8765


@dataclass(frozen=True)
class CheckItem:
    """One line of the checklist."""

    name: str
    ok: bool
    detail: str
    fix: str = ""


def _loaded_names(ollama: dict[str, Any]) -> list[str]:
    return [
        str(m.get("name", m)) if isinstance(m, dict) else str(m) for m in ollama.get("loaded_models") or []
    ]


def _service_items(status: dict[str, Any], model: str) -> list[CheckItem]:
    docker = status.get("docker") or {}
    ollama = status.get("ollama") or {}
    gemini = status.get("gemini")  # present only when LLM_PROVIDER=gemini
    mem = status.get("memory") or {}
    avail = mem.get("available_mb")
    warm = model in _loaded_names(ollama)
    gemini_items = (
        [
            CheckItem(
                "Gemini API",
                bool(gemini.get("reachable")),
                f"{gemini.get('model')}: {gemini.get('detail')}",
                "Check the internet connection and GEMINI_API_KEY in .env (the local model takes over).",
            )
        ]
        if gemini
        else []
    )
    return [
        *gemini_items,
        CheckItem(
            "Docker daemon",
            bool(docker.get("reachable")),
            str(docker.get("detail", "")),
            "Start Docker Desktop on Windows and wait until it says 'Engine running'.",
        ),
        CheckItem(
            "Sandbox image",
            bool(docker.get("image_present")),
            str(docker.get("image", "")),
            "prreview sandbox build",
        ),
        CheckItem(
            "Ollama service",
            bool(ollama.get("reachable")),
            str(ollama.get("detail", "")),
            "sudo systemctl start ollama   (run it yourself; check with: systemctl is-active ollama)",
        ),
        CheckItem(
            "Model warm",
            warm or bool(gemini and gemini.get("reachable")),
            f"{model} {'loaded' if warm else 'not loaded'}{' (fallback only)' if gemini else ''}",
            f'curl -s localhost:11434/api/generate -d \'{{"model":"{model}","keep_alive":"2h"}}\'',
        ),
        CheckItem(
            "Free memory",
            avail is not None and avail >= MIN_AVAILABLE_RAM_MB,
            f"{avail} MB available (need {MIN_AVAILABLE_RAM_MB} MB)",
            "Close browsers tabs and other programs; never run Docker tests during the demo.",
        ),
    ]


def evaluate(
    status: dict[str, Any],
    *,
    model: str,
    port: int,
    port_free: bool,
    missing_branches: list[str],
    missing_replays: list[str],
) -> list[CheckItem]:
    """Turn probe results into the checklist (pure function)."""
    git = status.get("git") or {}
    items = _service_items(status, model)
    items += [
        CheckItem(
            "Port free",
            port_free,
            f"127.0.0.1:{port}",
            f"Stop the other server (Ctrl+C in its terminal) or use: prreview serve --port {port + 1}",
        ),
        CheckItem(
            "Tag dev-freeze",
            bool(git.get("dev_freeze_tag")),
            "results were produced at this tag",
            "git fetch --tags",
        ),
        CheckItem(
            "Demo repo built",
            not missing_branches,
            "7 demo branches" if not missing_branches else f"missing: {', '.join(missing_branches)}",
            "prreview demo prepare",
        ),
        CheckItem(
            "Replays present",
            not missing_replays,
            "all demo replays" if not missing_replays else f"missing: {', '.join(missing_replays)}",
            "prreview demo prepare",
        ),
    ]
    return items


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    """True if nothing listens on `host:port` (we try to bind, then release at once)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _missing_branches(settings: Settings, repo_root: Path, names: list[str]) -> list[str]:
    from prreview.web.scenarios import _read_heads

    heads = _read_heads(demo_root(settings.prreview_workdir) / "repo")
    return [n for n in names if f"demo/{n}" not in heads]


def collect_inputs(settings: Settings, repo_root: Path, port: int = DEFAULT_PORT) -> list[CheckItem]:
    """Probe the machine and return the checklist."""
    names = [s.name for s in build_scenarios(load_toy_module(repo_root))]
    replays = repo_root / "demo" / "replays"
    return evaluate(
        get_system_status(settings, repo_root=repo_root, cache_ttl_s=0),
        model=settings.llm_model_small,
        port=port,
        port_free=port_is_free(port),
        missing_branches=_missing_branches(settings, repo_root, names),
        missing_replays=[n for n in names if not (replays / n / "final.json").is_file()],
    )
