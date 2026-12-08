"""Command-line interface for prreview."""

from __future__ import annotations

import json
import logging
import shutil
import sys
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from prreview.config import SandboxMode, load_settings
from prreview.nodes.ingest import IngestError, cleanup_worktrees, ingest_local
from prreview.sandbox import (
    SandboxError,
    cleanup_sandbox_containers,
    ensure_image,
    run_agent_sandboxed,
    run_selftest_sandboxed,
)
from prreview.schemas import AgentName, PRContext

logger = logging.getLogger(__name__)

MAX_STDERR_ERROR_CHARS = 300

app = typer.Typer(
    name="prreview",
    help="Multi-agent PR review and architectural regression detection.",
    no_args_is_help=True,
)
sandbox_app = typer.Typer(
    help="Manage and verify the ephemeral analyser Docker sandbox.",
    no_args_is_help=True,
)
app.add_typer(sandbox_app, name="sandbox")


def _configure_stderr_logging() -> None:
    """Send all logging output strictly to STDERR so STDOUT stays valid JSON."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )


def _format_single_line_error(exc: Exception) -> str:
    collapsed = " ".join(str(exc).split())
    return f"Error: {collapsed}"[:MAX_STDERR_ERROR_CHARS]


@app.callback()
def main() -> None:
    """PR Review Orchestrator CLI."""


@app.command()
def ingest(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Path to the local git repository."),
    ],
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="Base commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    head: Annotated[
        str,
        typer.Option(
            "--head",
            help="Head commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    workdir: Annotated[
        Path | None,
        typer.Option(
            "--workdir",
            help="Directory for detached git worktrees (overrides PRREVIEW_WORKDIR).",
        ),
    ] = None,
    cleanup: Annotated[
        bool,
        typer.Option(
            "--cleanup",
            help="Remove base/head worktrees after printing JSON (or on failure).",
        ),
    ] = False,
) -> None:
    """Ingest a local git PR (`--base`..`--head`) and print a validated `PRContext` as JSON."""
    _configure_stderr_logging()
    try:
        ctx = ingest_local(repo, base, head, workdir=workdir, cleanup_on_error=cleanup)
        logger.info(
            "Ingested %d changed file(s) (%d skipped)",
            len(ctx.changed_files),
            len(ctx.skipped_files),
        )
        typer.echo(ctx.model_dump_json(indent=2))
        if cleanup:
            cleanup_worktrees(repo, [Path(ctx.base_dir), Path(ctx.head_dir)])
    except (IngestError, ValidationError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None


_AGENT_LOG_LABELS: dict[AgentName, str] = {
    "dependency": "Dependency",
    "debt": "Debt",
    "security": "Security",
}


def _run_agent_cli(
    agent_name: AgentName,
    *,
    repo: Path,
    base: str,
    head: str,
    config: Path | None,
    mode: str | None,
    workdir: Path | None,
    cleanup: bool,
) -> None:
    _configure_stderr_logging()
    pr: PRContext | None = None
    try:
        settings = load_settings()
        if mode is not None:
            normalized = mode.strip().lower()
            if normalized not in ("docker", "none"):
                raise ValueError(f"Invalid --mode {mode!r}: expected 'docker' or 'none'")
            typed_mode: SandboxMode = normalized  # type: ignore[assignment]
            settings = replace(settings, sandbox_mode=typed_mode)
        if workdir is not None:
            settings = replace(settings, prreview_workdir=workdir.expanduser())

        pr = ingest_local(
            repo,
            base,
            head,
            workdir=settings.prreview_workdir,
            cleanup_on_error=cleanup,
        )
        report = run_agent_sandboxed(agent_name, pr, config_path=config, settings=settings)
        logger.info(
            "%s analysis status=%s findings=%d",
            _AGENT_LOG_LABELS[agent_name],
            report.status,
            len(report.findings),
        )
        typer.echo(report.model_dump_json(indent=2))
    except (IngestError, SandboxError, ValidationError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None
    finally:
        if cleanup and pr is not None:
            try:
                cleanup_worktrees(repo, [Path(pr.base_dir), Path(pr.head_dir)])
            except IngestError as exc:
                logger.warning("Failed cleaning up worktrees: %s", exc)


@app.command()
def deps(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Path to the local git repository."),
    ],
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="Base commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    head: Annotated[
        str,
        typer.Option(
            "--head",
            help="Head commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            help="Optional explicit architecture.yaml path (defaults to <base_dir>/architecture.yaml).",
        ),
    ] = None,
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="Override SANDBOX_MODE ('docker' or 'none')."),
    ] = None,
    workdir: Annotated[
        Path | None,
        typer.Option(
            "--workdir",
            help="Directory for detached git worktrees (overrides PRREVIEW_WORKDIR).",
        ),
    ] = None,
    cleanup: Annotated[
        bool,
        typer.Option("--cleanup", help="Remove base/head worktrees after analysis (or on failure)."),
    ] = False,
) -> None:
    """Run the deterministic Dependency Analyst on a local PR and print `AgentReport` JSON."""
    _run_agent_cli(
        "dependency",
        repo=repo,
        base=base,
        head=head,
        config=config,
        mode=mode,
        workdir=workdir,
        cleanup=cleanup,
    )


@app.command()
def debt(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Path to the local git repository."),
    ],
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="Base commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    head: Annotated[
        str,
        typer.Option(
            "--head",
            help="Head commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            help="Optional configuration path.",
        ),
    ] = None,
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="Override SANDBOX_MODE ('docker' or 'none')."),
    ] = None,
    workdir: Annotated[
        Path | None,
        typer.Option(
            "--workdir",
            help="Directory for detached git worktrees (overrides PRREVIEW_WORKDIR).",
        ),
    ] = None,
    cleanup: Annotated[
        bool,
        typer.Option("--cleanup", help="Remove base/head worktrees after analysis (or on failure)."),
    ] = False,
) -> None:
    """Run the deterministic Technical-Debt Detector on a local PR and print `AgentReport` JSON."""
    _run_agent_cli(
        "debt",
        repo=repo,
        base=base,
        head=head,
        config=config,
        mode=mode,
        workdir=workdir,
        cleanup=cleanup,
    )


@app.command()
def security(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Path to the local git repository."),
    ],
    base: Annotated[
        str,
        typer.Option(
            "--base",
            help="Base commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    head: Annotated[
        str,
        typer.Option(
            "--head",
            help="Head commit SHA (7-40 hex chars; get one via `git rev-parse <branch>`).",
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            help="Optional configuration path.",
        ),
    ] = None,
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="Override SANDBOX_MODE ('docker' or 'none')."),
    ] = None,
    workdir: Annotated[
        Path | None,
        typer.Option(
            "--workdir",
            help="Directory for detached git worktrees (overrides PRREVIEW_WORKDIR).",
        ),
    ] = None,
    cleanup: Annotated[
        bool,
        typer.Option("--cleanup", help="Remove base/head worktrees after analysis (or on failure)."),
    ] = False,
) -> None:
    """Run the deterministic Security Reviewer on a local PR and print `AgentReport` JSON."""
    _run_agent_cli(
        "security",
        repo=repo,
        base=base,
        head=head,
        config=config,
        mode=mode,
        workdir=workdir,
        cleanup=cleanup,
    )


@sandbox_app.command("build")
def sandbox_build(
    force: Annotated[
        bool,
        typer.Option("--force", help="Force rebuild even if the source/deps hash matches."),
    ] = False,
) -> None:
    """Build or verify the analyser Docker sandbox image."""
    _configure_stderr_logging()
    try:
        settings = load_settings()
        sandbox_hash = ensure_image(settings, force=force)
        typer.echo(json.dumps({"image": settings.sandbox_image, "sandbox_hash": sandbox_hash}, indent=2))
    except (SandboxError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None


@sandbox_app.command("selftest")
def sandbox_selftest(
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="Override SANDBOX_MODE ('docker' or 'none')."),
    ] = None,
) -> None:
    """Run isolation self-checks inside the analyser sandbox and print JSON."""
    _configure_stderr_logging()
    selftest_root: Path | None = None
    try:
        settings = load_settings()
        if mode is not None:
            normalized = mode.strip().lower()
            if normalized not in ("docker", "none"):
                raise ValueError(f"Invalid --mode {mode!r}: expected 'docker' or 'none'")
            typed_mode: SandboxMode = normalized  # type: ignore[assignment]
            settings = replace(settings, sandbox_mode=typed_mode)

        selftest_base = settings.prreview_workdir / "_selftest"
        selftest_base.mkdir(parents=True, exist_ok=True)
        selftest_base.chmod(0o755)

        selftest_root = selftest_base / uuid.uuid4().hex[:12]
        base_dir = selftest_root / "base"
        head_dir = selftest_root / "head"
        base_dir.mkdir(parents=True, exist_ok=True)
        head_dir.mkdir(parents=True, exist_ok=True)
        # Ensure uid 10001 inside the container can read/list the empty mount points.
        for folder in (selftest_root, base_dir, head_dir):
            folder.chmod(0o755)

        dummy_pr = PRContext(
            repo="selftest",
            base_sha="0000000",
            head_sha="0000000",
            base_dir=str(base_dir),
            head_dir=str(head_dir),
            changed_files=[],
            languages={},
        )
        report = run_selftest_sandboxed(dummy_pr, settings=settings)
        typer.echo(report.model_dump_json(indent=2))
        if settings.sandbox_mode == "docker" and not report.passed:
            raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except (SandboxError, ValidationError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None
    finally:
        if selftest_root is not None and selftest_root.exists():
            shutil.rmtree(selftest_root, ignore_errors=True)


@sandbox_app.command("cleanup")
def sandbox_cleanup() -> None:
    """Force-remove any leftover containers labeled `org.prreview.sandbox=1`."""
    _configure_stderr_logging()
    try:
        removed = cleanup_sandbox_containers()
        typer.echo(json.dumps({"removed": removed}, indent=2))
    except (SandboxError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None
