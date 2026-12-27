"""System preflight checks (`GET /api/status`) with short timeouts and 5 s cache."""

from __future__ import annotations

import importlib.metadata
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from prreview.config import Settings
from prreview.llm_providers.gemini import GEMINI_BASE_URL, describe_http_error
from prreview.llm_providers.keys import KEY_FILE, KeyBook

DEFAULT_STATUS_CACHE_TTL_S = 5.0
MIN_AVAILABLE_RAM_MB = 3072
_SUBCHECK_TIMEOUT_S = 2.0
_GEMINI_CHECK_TIMEOUT_S = 5.0  # over the internet, so slower than the local checks

_cache_lock = threading.Lock()
_cached_key: tuple[str, str, str, str, str, str] | None = None
_cached_at: float = 0.0
_cached_payload: dict[str, Any] | None = None
_gemini_cached: tuple[tuple[object, ...], float, dict[str, Any]] | None = None


def reset_status_cache() -> None:
    """Clear the cached status payload (mainly for tests)."""
    global _cached_key, _cached_at, _cached_payload, _gemini_cached
    with _cache_lock:
        _gemini_cached = None
        _cached_key = None
        _cached_at = 0.0
        _cached_payload = None


def read_meminfo_mb() -> tuple[int | None, int | None]:
    """Return `(available_mb, total_mb)` parsed from `/proc/meminfo`, or `(None, None)`."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None, None
    avail_kb: int | None = None
    total_kb: int | None = None
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
            elif line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None, None
    avail_mb = avail_kb // 1024 if avail_kb is not None else None
    total_mb = total_kb // 1024 if total_kb is not None else None
    return avail_mb, total_mb


def _minimal_subprocess_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
    }


def _check_docker(image_name: str) -> dict[str, Any]:
    env = _minimal_subprocess_env()
    try:
        ver_proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=_SUBCHECK_TIMEOUT_S,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "red",
            "reachable": False,
            "version": None,
            "image": image_name,
            "image_present": False,
            "detail": f"Docker unavailable: {exc}",
        }

    if ver_proc.returncode != 0:
        err = " ".join((ver_proc.stderr or ver_proc.stdout or "daemon unreachable").split())[:200]
        return {
            "status": "red",
            "reachable": False,
            "version": None,
            "image": image_name,
            "image_present": False,
            "detail": err or "Docker daemon unreachable",
        }

    server_ver = ver_proc.stdout.strip() or "unknown"
    image_present = False
    detail = f"Docker {server_ver} reachable"
    try:
        img_proc = subprocess.run(
            ["docker", "image", "inspect", image_name, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            timeout=_SUBCHECK_TIMEOUT_S,
            check=False,
            env=env,
        )
        image_present = img_proc.returncode == 0 and bool(img_proc.stdout.strip())
        if not image_present:
            detail = f"Docker {server_ver} reachable; sandbox image {image_name!r} missing"
    except (OSError, subprocess.TimeoutExpired) as exc:
        detail = f"Docker reachable; image check timed out: {exc}"

    return {
        "status": "green" if image_present else "amber",
        "reachable": True,
        "version": server_ver,
        "image": image_name,
        "image_present": image_present,
        "detail": detail,
    }


def _check_ollama(base_url: str, configured_small: str, configured_large: str) -> dict[str, Any]:
    url = base_url.rstrip("/")
    available_models: list[str] = []
    loaded_models: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=_SUBCHECK_TIMEOUT_S) as client:
            tags_resp = client.get(f"{url}/api/tags")
            tags_resp.raise_for_status()
            tags_data = tags_resp.json()
            for item in tags_data.get("models", []):
                if isinstance(item, dict) and item.get("name"):
                    available_models.append(str(item["name"]))

            ps_resp = client.get(f"{url}/api/ps")
            if ps_resp.status_code == 200:
                ps_data = ps_resp.json()
                for item in ps_data.get("models", []):
                    if isinstance(item, dict) and item.get("name"):
                        loaded_models.append(
                            {
                                "name": str(item["name"]),
                                "size_vram": item.get("size_vram"),
                                "expires_at": item.get("expires_at"),
                            }
                        )
    except (httpx.HTTPError, ValueError, OSError) as exc:
        return {
            "status": "red",
            "reachable": False,
            "base_url": url,
            "configured_small": configured_small,
            "configured_large": configured_large,
            "available_models": [],
            "loaded_models": [],
            "detail": f"Ollama unreachable: {exc}",
        }

    has_small = any(m == configured_small or m.startswith(configured_small) for m in available_models)
    loaded_names = [m["name"] for m in loaded_models]
    if has_small:
        detail = (
            f"Ollama reachable; loaded={loaded_names}"
            if loaded_names
            else "Ollama reachable (model idle/unloaded)"
        )
        status = "green"
    else:
        detail = f"Ollama reachable, but configured model {configured_small!r} not in /api/tags"
        status = "amber"

    return {
        "status": status,
        "reachable": True,
        "base_url": url,
        "configured_small": configured_small,
        "configured_large": configured_large,
        "available_models": sorted(available_models),
        "loaded_models": loaded_models,
        "detail": detail,
    }


def _check_gemini(settings: Settings) -> dict[str, Any]:
    """Check keys and network by reading the model description (free: no generation, no quota used).

    Keys known to be stopped (`KeyBook`) are skipped, because this free request cannot see a used-up quota.

    A problem is only amber: the local model answers instead. The result is kept for 60 s because the
    page asks for the status every 15 s.
    """
    global _gemini_cached
    keys, model = settings.gemini_keys, settings.gemini_model
    book = KeyBook(settings.llm_cache_dir / KEY_FILE)
    usable = [k for k in keys if book.stop_of(k, model) is None]
    key = (*usable, len(keys), model)
    now = time.monotonic()
    if _gemini_cached is not None and _gemini_cached[0] == key and now - _gemini_cached[1] < 60.0:
        return dict(_gemini_cached[2])
    reachable = False
    detail = "GEMINI_API_KEY is empty"
    if keys and not usable:
        release = book.next_release(keys, model)
        when = f", next one at {release.astimezone():%Y-%m-%d %H:%M}" if release else ""
        detail = f"all {len(keys)} key(s) stopped{when}"
    for candidate in usable:
        try:
            with httpx.Client(timeout=_GEMINI_CHECK_TIMEOUT_S) as client:
                resp = client.get(
                    f"{GEMINI_BASE_URL}/models/{settings.gemini_model}",
                    headers={"x-goog-api-key": candidate},
                )
            reachable = resp.status_code == 200
            detail = "key accepted, model available" if reachable else describe_http_error(resp)
        except (httpx.HTTPError, OSError, UnicodeEncodeError):
            detail = "cannot reach the Gemini API"
        if reachable:
            if len(keys) > 1:
                detail += f" (key {keys.index(candidate) + 1} of {len(keys)})"
            break
    result = {
        "status": "green" if reachable else "amber",
        "reachable": reachable,
        "model": settings.gemini_model,
        "detail": detail if reachable else f"{detail}; reviews use the local model",
    }
    _gemini_cached = (key, now, result)
    return dict(result)


def _check_git(repo_root: Path) -> dict[str, Any]:
    env = _minimal_subprocess_env()
    commit: str | None = None
    has_dev_freeze = False
    has_test_final = False
    try:
        head_proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=_SUBCHECK_TIMEOUT_S,
            check=False,
            env=env,
        )
        if head_proc.returncode == 0:
            commit = head_proc.stdout.strip() or None
        tag_proc = subprocess.run(
            ["git", "-C", str(repo_root), "tag", "-l", "dev-freeze", "test-results-final"],
            capture_output=True,
            text=True,
            timeout=_SUBCHECK_TIMEOUT_S,
            check=False,
            env=env,
        )
        if tag_proc.returncode == 0:
            tags = set(tag_proc.stdout.splitlines())
            has_dev_freeze = "dev-freeze" in tags
            has_test_final = "test-results-final" in tags
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {
        "commit": commit,
        "dev_freeze_tag": has_dev_freeze,
        "test_results_final_tag": has_test_final,
    }


def _package_version() -> str:
    try:
        return importlib.metadata.version("prreview")
    except importlib.metadata.PackageNotFoundError:
        return "0.1.0"


def get_system_status(
    settings: Settings,
    *,
    repo_root: Path,
    cache_ttl_s: float = DEFAULT_STATUS_CACHE_TTL_S,
) -> dict[str, Any]:
    """Collect preflight health info with short timeouts and a 5 s cache (never raises)."""
    global _cached_key, _cached_at, _cached_payload
    key = (
        str(repo_root.resolve()),
        settings.sandbox_mode,
        settings.sandbox_image,
        settings.llm_base_url,
        settings.llm_model_small,
        settings.llm_provider,
    )
    now = time.monotonic()
    with _cache_lock:
        if cache_ttl_s > 0 and _cached_key == key and _cached_payload is not None:
            if (now - _cached_at) < cache_ttl_s:
                return dict(_cached_payload)

    avail_mb, total_mb = read_meminfo_mb()
    if avail_mb is None:
        mem_status = "unknown"
    elif avail_mb >= MIN_AVAILABLE_RAM_MB:
        mem_status = "green"
    else:
        mem_status = "red"

    payload: dict[str, Any] = {
        "version": _package_version(),
        "sandbox_mode": settings.sandbox_mode,
        "docker": _check_docker(settings.sandbox_image),
        "ollama": _check_ollama(
            settings.llm_base_url,
            settings.llm_model_small,
            settings.llm_model_large,
        ),
        "memory": {
            "status": mem_status,
            "available_mb": avail_mb,
            "total_mb": total_mb,
            "min_required_mb": MIN_AVAILABLE_RAM_MB,
        },
        "git": _check_git(repo_root),
        "github_token_configured": bool(settings.github_token),
        "checked_at": time.time(),
    }

    if settings.llm_provider == "gemini":
        payload["gemini"] = _check_gemini(settings)

    with _cache_lock:
        _cached_key = key
        _cached_at = time.monotonic()
        _cached_payload = dict(payload)
    return payload
