"""Command-line interface for prreview (commands added in Step 6)."""

import typer

app = typer.Typer(
    name="prreview",
    help="Multi-agent PR review and architectural regression detection.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """PR Review Orchestrator CLI."""
