"""Shared pytest fixtures for the PR review test suite."""

import pytest
from fixtures.toy_repo import ToyRepo, build_toy_repo


@pytest.fixture(scope="session")
def toy_repo(tmp_path_factory: pytest.TempPathFactory) -> ToyRepo:
    """Build the deterministic toy repository once per test session in a temp dir."""
    return build_toy_repo(tmp_path_factory.mktemp("toy_repo"))
