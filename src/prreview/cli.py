"""Command-line interface for prreview."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from prreview.nodes.ingest import IngestError, cleanup_worktrees, ingest_local

logger = logging.getLogger(__name__)

MAX_STDERR_ERROR_CHARS = 300

app = typer.Typer(
    name="prreview",
    help="Multi-agent PR review and architectural regression detection.",
    no_args_is_help=True,
)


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
