"""Runtime configuration loaded from `.env` and environment variables."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from dotenv import dotenv_values

SandboxMode = Literal["docker", "none"]
_EXTRA_KEY_RE = re.compile(r"^GEMINI_API_KEY_(\d{1,3})$")


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings for PR review orchestration (invariant 5)."""

    llm_provider: str = "ollama"
    llm_base_url: str = "http://localhost:11434"
    llm_model_small: str = "qwen2.5-coder:7b"
    llm_model_large: str = "qwen2.5-coder:7b"
    llm_temperature: float = 0.0
    llm_num_ctx: int = 4096
    llm_timeout_s: int = 300
    llm_cache_dir: Path = Path(".cache/llm")
    gemini_api_key: str = field(default="", repr=False)
    gemini_extra_keys: tuple[str, ...] = field(default=(), repr=False)
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_s: int = 30
    max_tokens_per_pr: int = 40000
    max_files_per_agent: int = 200
    tool_timeout_s: int = 120
    run_timeout_s: int = 900
    prreview_workdir: Path = field(default_factory=lambda: Path("~/prreview-work").expanduser())
    trace_dir: Path = Path("reports/traces")
    sandbox_mode: SandboxMode = "docker"
    sandbox_image: str = "prreview-sandbox:latest"
    sandbox_timeout_s: int = 180
    sandbox_max_parallel: int = 2
    github_token: str = field(default="", repr=False)

    @property
    def gemini_keys(self) -> tuple[str, ...]:
        """All Gemini keys in the order they are tried, without blanks or repeats."""
        return tuple(dict.fromkeys(k for k in (self.gemini_api_key, *self.gemini_extra_keys) if k))


def _parse_positive_int(raw: str | None, var_name: str, default: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be a positive integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{var_name} must be > 0, got {value}")
    return value


def _parse_non_negative_float(raw: str | None, var_name: str, default: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be a non-negative float, got {raw!r}") from exc
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{var_name} must be finite and >= 0, got {value}")
    return value


def _parse_str(raw: str | None, default: str) -> str:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def _parse_path(raw: str | None, default: str) -> Path:
    text = _parse_str(raw, default)
    return Path(text).expanduser()


def _parse_sandbox_mode(raw: str | None) -> SandboxMode:
    if raw is None or raw.strip() == "":
        return "docker"
    mode = raw.strip().lower()
    if mode not in ("docker", "none"):
        raise ValueError(f"SANDBOX_MODE must be 'docker' or 'none', got {raw!r}")
    return cast(SandboxMode, mode)


def _parse_provider(raw: str | None) -> str:
    provider = _parse_str(raw, "ollama").lower()
    if provider not in ("ollama", "gemini"):
        raise ValueError(f"LLM_PROVIDER must be 'ollama' or 'gemini', got {raw!r}")
    return provider


def _parse_extra_keys(merged: Mapping[str, str | None]) -> tuple[str, ...]:
    """Values of GEMINI_API_KEY_2, GEMINI_API_KEY_3... in the order of their number."""
    found = [(int(m[1]), (merged[name] or "").strip()) for name in merged if (m := _EXTRA_KEY_RE.match(name))]
    return tuple(key for _number, key in sorted(found) if key)


def load_settings(
    env_file: Path | str | None = Path(".env"),
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Load settings from an optional `.env` file and process environment.

    Environment variables in ``environ`` take precedence over ``env_file``, which
    takes precedence over built-in defaults.

    Args:
        env_file: Path to a `.env` file, or ``None`` to skip `.env` loading.
        environ: Mapping of environment variables (defaults to ``os.environ``).

    Returns:
        Frozen ``Settings`` instance with validated numbers and expanded paths.

    Raises:
        ValueError: If any numeric setting or ``SANDBOX_MODE`` is invalid.
    """
    merged: dict[str, str | None] = {}
    if env_file is not None:
        env_path = Path(env_file)
        if env_path.is_file():
            merged.update(dotenv_values(env_path))

    source_env = os.environ if environ is None else environ
    for key, val in source_env.items():
        merged[key] = val

    return Settings(
        llm_provider=_parse_provider(merged.get("LLM_PROVIDER")),
        llm_base_url=_parse_str(merged.get("LLM_BASE_URL"), "http://localhost:11434"),
        llm_model_small=_parse_str(merged.get("LLM_MODEL_SMALL"), "qwen2.5-coder:7b"),
        llm_model_large=_parse_str(merged.get("LLM_MODEL_LARGE"), "qwen2.5-coder:7b"),
        llm_temperature=_parse_non_negative_float(merged.get("LLM_TEMPERATURE"), "LLM_TEMPERATURE", 0.0),
        llm_num_ctx=_parse_positive_int(merged.get("LLM_NUM_CTX"), "LLM_NUM_CTX", 4096),
        llm_timeout_s=_parse_positive_int(merged.get("LLM_TIMEOUT_S"), "LLM_TIMEOUT_S", 300),
        llm_cache_dir=_parse_path(merged.get("LLM_CACHE_DIR"), ".cache/llm"),
        gemini_api_key=(merged.get("GEMINI_API_KEY") or "").strip(),
        gemini_extra_keys=_parse_extra_keys(merged),
        gemini_model=_parse_str(merged.get("GEMINI_MODEL"), "gemini-3.5-flash-lite"),
        gemini_timeout_s=_parse_positive_int(merged.get("GEMINI_TIMEOUT_S"), "GEMINI_TIMEOUT_S", 30),
        max_tokens_per_pr=_parse_positive_int(merged.get("MAX_TOKENS_PER_PR"), "MAX_TOKENS_PER_PR", 40000),
        max_files_per_agent=_parse_positive_int(
            merged.get("MAX_FILES_PER_AGENT"), "MAX_FILES_PER_AGENT", 200
        ),
        tool_timeout_s=_parse_positive_int(merged.get("TOOL_TIMEOUT_S"), "TOOL_TIMEOUT_S", 120),
        run_timeout_s=_parse_positive_int(merged.get("RUN_TIMEOUT_S"), "RUN_TIMEOUT_S", 900),
        prreview_workdir=_parse_path(merged.get("PRREVIEW_WORKDIR"), "~/prreview-work"),
        trace_dir=_parse_path(merged.get("TRACE_DIR"), "reports/traces"),
        sandbox_mode=_parse_sandbox_mode(merged.get("SANDBOX_MODE")),
        sandbox_image=_parse_str(merged.get("SANDBOX_IMAGE"), "prreview-sandbox:latest"),
        sandbox_timeout_s=_parse_positive_int(merged.get("SANDBOX_TIMEOUT_S"), "SANDBOX_TIMEOUT_S", 180),
        sandbox_max_parallel=_parse_positive_int(
            merged.get("SANDBOX_MAX_PARALLEL"), "SANDBOX_MAX_PARALLEL", 2
        ),
        github_token=(merged.get("GITHUB_TOKEN") or "").strip(),
    )
