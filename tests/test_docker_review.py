"""Dedicated `@pytest.mark.docker` integration tests for `run_review` through the sandbox."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fixtures.toy_repo import ToyRepo

from prreview.config import load_settings
from prreview.graph import ReviewOptions, run_review
from prreview.sandbox import cleanup_sandbox_containers, ensure_image


def _docker_ready() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=20,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _sandbox_containers_left() -> list[str]:
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=org.prreview.sandbox=1"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


@pytest.mark.docker
def test_docker_run_review_toy_subset(
    toy_repo: ToyRepo,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not _docker_ready():
        pytest.skip("Docker daemon not available")

    workdir = tmp_path / "docker_rev_work"
    workdir.mkdir(parents=True, exist_ok=True)
    settings = load_settings(
        env_file=None,
        environ={
            "SANDBOX_MODE": "docker",
            "PRREVIEW_WORKDIR": str(workdir),
            "TRACE_DIR": str(tmp_path / "traces"),
        },
    )
    ensure_image(settings)
    cleanup_sandbox_containers()

    expectations = [
        ("regress/ar1-cycle", "comment"),
        ("regress/sec-secret", "block"),
        ("harmless/docstring", "approve"),
    ]
    timings: dict[str, float] = {}
    try:
        for branch, expected_verdict in expectations:
            out_dir = tmp_path / "out" / branch.replace("/", "_")
            t0 = time.perf_counter()
            final = run_review(
                toy_repo.repo_path,
                toy_repo.main_sha,
                toy_repo.branches[branch],
                options=ReviewOptions(
                    use_llm=False,
                    sandbox_mode="docker",
                    out_dir=out_dir,
                    cleanup=True,
                ),
                settings=settings,
            )
            elapsed = time.perf_counter() - t0
            timings[branch] = round(elapsed, 2)

            assert final.verdict == expected_verdict, f"{branch}: got {final.verdict}"
            assert all(st == "ok" for st in final.analysts.values())
            assert not any("NOT SANDBOXED" in n for n in final.notices)
            assert (out_dir / "final.json").is_file()
            assert (out_dir / "report.md").is_file()
            assert (out_dir / "trace.jsonl").is_file()
            assert "AKIA" + "IOSFODNN7EXAMPLE" not in (out_dir / "report.md").read_text(encoding="utf-8")

        with capsys.disabled():
            print(f"\nDOCKER_REVIEW_TIMINGS={timings}")
    finally:
        cleanup_sandbox_containers()
        assert _sandbox_containers_left() == []
