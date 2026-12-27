"""Shared pytest fixtures for the PR review test suite."""

from collections.abc import Iterator

import pytest
from fixtures.toy_repo import ToyRepo, build_toy_repo


@pytest.fixture(autouse=True, scope="session")
def _no_remote_llm() -> Iterator[None]:
    """Unit tests must never use the network: ignore a developer `.env` with LLM_PROVIDER=gemini."""
    patch = pytest.MonkeyPatch()
    patch.setenv("LLM_PROVIDER", "ollama")
    patch.setenv("GEMINI_API_KEY", "")
    yield
    patch.undo()


@pytest.fixture(scope="session")
def toy_repo(tmp_path_factory: pytest.TempPathFactory) -> ToyRepo:
    """Build the deterministic toy repository once per test session in a temp dir."""
    return build_toy_repo(tmp_path_factory.mktemp("toy_repo"))


@pytest.fixture(autouse=True, scope="session")
def _keep_real_images() -> Iterator[None]:
    """Commands started by tests must never delete the developer's real Docker images.

    It has its own MonkeyPatch: a test that calls `monkeypatch.undo()` would cancel a shared one.
    """
    patch = pytest.MonkeyPatch()
    patch.setattr("prreview.cli.remove_old_images", lambda _settings: [])
    yield
    patch.undo()
