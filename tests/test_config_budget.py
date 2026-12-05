"""Unit tests for configuration loading and token/time budget guards."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from prreview.config import Settings, load_settings
from prreview.observability.budget import BudgetExceeded, BudgetGuard


def test_load_settings_defaults_without_env_file() -> None:
    settings = load_settings(env_file=None, environ={})
    assert isinstance(settings, Settings)
    assert settings.llm_provider == "ollama"
    assert settings.llm_base_url == "http://localhost:11434"
    assert settings.llm_model_small == "qwen2.5-coder:7b"
    assert settings.llm_model_large == "qwen2.5-coder:7b"
    assert settings.llm_temperature == 0.0
    assert settings.llm_num_ctx == 4096
    assert settings.llm_timeout_s == 300
    assert settings.max_tokens_per_pr == 40000
    assert settings.max_files_per_agent == 200
    assert settings.tool_timeout_s == 120
    assert settings.run_timeout_s == 900
    assert settings.sandbox_mode == "docker"
    assert settings.sandbox_image == "prreview-sandbox:latest"
    assert settings.sandbox_timeout_s == 180
    assert settings.github_token == ""


def test_settings_is_frozen_and_hides_github_token() -> None:
    settings = load_settings(env_file=None, environ={"GITHUB_TOKEN": "ghp_secret_value"})
    assert settings.github_token == "ghp_secret_value"
    assert "ghp_secret_value" not in repr(settings)
    with pytest.raises(FrozenInstanceError):
        settings.llm_num_ctx = 8192  # type: ignore[misc]


def test_load_settings_reads_dotenv_and_environ_overrides(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "LLM_PROVIDER=ollama",
                "LLM_BASE_URL=http://127.0.0.1:11434",
                "LLM_MODEL_SMALL=small-model",
                "LLM_MODEL_LARGE=large-model",
                "LLM_TEMPERATURE=0.2",
                "LLM_NUM_CTX=2048",
                "LLM_TIMEOUT_S=90",
                "LLM_CACHE_DIR=~/my-cache",
                "MAX_TOKENS_PER_PR=12000",
                "MAX_FILES_PER_AGENT=50",
                "TOOL_TIMEOUT_S=30",
                "RUN_TIMEOUT_S=180",
                "PRREVIEW_WORKDIR=~/work",
                "TRACE_DIR=~/traces",
                "GITHUB_TOKEN=from-dotenv",
            ]
        ),
        encoding="utf-8",
    )

    settings = load_settings(
        env_file=env_file,
        environ={"MAX_TOKENS_PER_PR": "15000", "GITHUB_TOKEN": "from-env"},
    )
    assert settings.llm_base_url == "http://127.0.0.1:11434"
    assert settings.llm_model_small == "small-model"
    assert settings.llm_model_large == "large-model"
    assert settings.llm_temperature == 0.2
    assert settings.llm_num_ctx == 2048
    assert settings.llm_timeout_s == 90
    assert settings.max_tokens_per_pr == 15000
    assert settings.max_files_per_agent == 50
    assert settings.tool_timeout_s == 30
    assert settings.run_timeout_s == 180
    assert settings.github_token == "from-env"
    assert settings.llm_cache_dir == Path("~/my-cache").expanduser()
    assert settings.prreview_workdir == Path("~/work").expanduser()
    assert settings.trace_dir == Path("~/traces").expanduser()


@pytest.mark.parametrize(
    ("var_name", "bad_value"),
    [
        ("LLM_NUM_CTX", "abc"),
        ("LLM_NUM_CTX", "0"),
        ("LLM_NUM_CTX", "-10"),
        ("LLM_TIMEOUT_S", "0"),
        ("MAX_TOKENS_PER_PR", "not-a-number"),
        ("MAX_TOKENS_PER_PR", "-1"),
        ("MAX_FILES_PER_AGENT", "0"),
        ("TOOL_TIMEOUT_S", "-5"),
        ("RUN_TIMEOUT_S", "0"),
        ("SANDBOX_TIMEOUT_S", "0"),
        ("SANDBOX_TIMEOUT_S", "bad"),
        ("SANDBOX_MODE", "podman"),
        ("LLM_TEMPERATURE", "nope"),
        ("LLM_TEMPERATURE", "-0.1"),
    ],
)
def test_load_settings_invalid_numeric_raises_clear_value_error(var_name: str, bad_value: str) -> None:
    with pytest.raises(ValueError, match=var_name):
        load_settings(env_file=None, environ={var_name: bad_value})


def test_budget_guard_record_tokens_never_raises_and_next_call_blocks() -> None:
    now = 100.0
    guard = BudgetGuard(max_tokens=100, max_seconds=60.0, clock=lambda: now)
    assert not guard.is_exceeded()
    guard.check_before_call()

    # Pushing tokens over the limit must not raise inside record_tokens.
    guard.record_tokens(80, 50)
    assert guard.tokens_used == 130
    assert guard.is_exceeded() is True
    assert guard.exceeded_reason() == "token_budget"

    with pytest.raises(BudgetExceeded) as exc_info:
        guard.check_before_call()
    assert exc_info.value.reason == "token_budget"


def test_budget_guard_time_limit_via_fake_clock() -> None:
    now = 0.0
    guard = BudgetGuard(max_tokens=1000, max_seconds=10.0, clock=lambda: now)
    assert not guard.is_exceeded()

    now = 10.5
    assert guard.is_exceeded() is True
    assert guard.exceeded_reason() == "time_budget"

    with pytest.raises(BudgetExceeded) as exc_info:
        guard.check_before_call()
    assert exc_info.value.reason == "time_budget"
