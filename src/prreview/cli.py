"""Command-line interface for prreview."""

from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import typer
from dotenv import dotenv_values, set_key
from pydantic import ValidationError

from prreview.agentic.graph import run_agentic_review
from prreview.agentic.llm import build_agent_route, local_agent_llm
from prreview.config import SandboxMode, Settings, load_settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import LLM, LLMCache, LLMError, OllamaLLM
from prreview.llm_providers.gemini import GeminiLLM
from prreview.llm_providers.keys import KEY_FILE, KeyBook
from prreview.llm_providers.router import LLMRoute, add_route_notices, build_route
from prreview.llm_steps.explain import explain_dependency_findings
from prreview.llm_steps.triage import triage_security_findings
from prreview.nodes.ingest import (
    IngestError,
    _resolve_commit,
    _verify_git_repo,
    cleanup_worktrees,
    ingest_local,
    validate_sha,
)
from prreview.observability.budget import BudgetGuard
from prreview.sandbox import (
    SandboxError,
    cleanup_sandbox_containers,
    ensure_image,
    run_agent_sandboxed,
    run_selftest_sandboxed,
)
from prreview.sandbox_images import remove_old_images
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
keys_app = typer.Typer(help="Add and check the Gemini API keys.", no_args_is_help=True)
app.add_typer(keys_app, name="keys")


class _DynamicStderr:
    """Delegate writes to the active `sys.stderr` so CliRunner never leaves a closed stream."""

    def write(self, text: str) -> int:
        return sys.stderr.write(text)

    def flush(self) -> None:
        sys.stderr.flush()


def _configure_stderr_logging() -> None:
    """Send all logging output strictly to STDERR so STDOUT stays valid JSON."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=_DynamicStderr(),  # type: ignore[arg-type]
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
    explain: bool = False,
    triage: bool = False,
) -> None:
    _configure_stderr_logging()
    pr: PRContext | None = None
    route: LLMRoute | None = None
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
        if settings.sandbox_mode == "docker":
            remove_old_images(settings)

        # Host-side optional LLM enrichment runs after sandboxed analysis (and before cleanup).
        if (explain and agent_name == "dependency") or (triage and agent_name == "security"):
            route = build_route(settings)
            llm: LLM = route.small if route else OllamaLLM.from_settings(settings, use_large=False)
            budget = BudgetGuard(settings.max_tokens_per_pr, float(settings.run_timeout_s))
            cache = route.cache if route else LLMCache(settings.llm_cache_dir)
            if explain and agent_name == "dependency":
                report = explain_dependency_findings(report, llm, budget=budget, cache=cache)
            elif triage and agent_name == "security":
                report = triage_security_findings(report, pr, llm, budget=budget, cache=cache)
            for line in route.notices() if route else []:
                logger.info("%s", line)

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
        if route is not None:
            route.close()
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
    explain: Annotated[
        bool,
        typer.Option("--explain", help="Run host-side LLM dependency explainer on findings."),
    ] = False,
) -> None:
    """Run the Dependency Analyst on a local PR (optionally with `--explain`) and print JSON."""
    _run_agent_cli(
        "dependency",
        repo=repo,
        base=base,
        head=head,
        config=config,
        mode=mode,
        workdir=workdir,
        cleanup=cleanup,
        explain=explain,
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
def review(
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
        typer.Option("--config", help="Optional explicit architecture.yaml path."),
    ] = None,
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="Override SANDBOX_MODE ('docker' or 'none')."),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output directory for final.json, report.md, and trace.jsonl."),
    ] = None,
    json_out: Annotated[
        bool,
        typer.Option("--json", help="Print FinalReview JSON instead of Markdown on stdout."),
    ] = False,
    no_llm: Annotated[
        bool,
        typer.Option("--no-llm", help="Disable all host LLM calls (tools-only baseline B1)."),
    ] = False,
    no_triage: Annotated[
        bool,
        typer.Option("--no-triage", help="Disable LLM security triage step (ablation A2)."),
    ] = False,
    no_explain: Annotated[
        bool,
        typer.Option("--no-explain", help="Disable LLM dependency explainer step."),
    ] = False,
    agents: Annotated[
        bool,
        typer.Option(
            "--agents/--default-rules",
            help="Let LLM agents investigate and decide within limits, or use only the default rules.",
        ),
    ] = True,
    verify: Annotated[
        bool,
        typer.Option("--verify/--no-verify", help="Run independent sandbox Verifier (A1 uses --no-verify)."),
    ] = True,
    cleanup: Annotated[
        bool,
        typer.Option("--cleanup", help="Remove base/head worktrees after review (or on failure)."),
    ] = False,
    workdir: Annotated[
        Path | None,
        typer.Option("--workdir", help="Directory for detached git worktrees (overrides PRREVIEW_WORKDIR)."),
    ] = None,
) -> None:
    """Run the full PR review LangGraph workflow and write final.json, report.md, and trace.jsonl."""
    _configure_stderr_logging()
    route: LLMRoute | None = None
    try:
        settings = load_settings()
        typed_mode: SandboxMode | None = None
        if mode is not None:
            normalized = mode.strip().lower()
            if normalized not in ("docker", "none"):
                raise ValueError(f"Invalid --mode {mode!r}: expected 'docker' or 'none'")
            typed_mode = normalized  # type: ignore[assignment]

        validate_sha(base)
        resolved_repo = _verify_git_repo(repo, settings.tool_timeout_s)
        resolved_head = _resolve_commit(resolved_repo, head, settings.tool_timeout_s)
        effective_out = out if out is not None else Path("reports") / resolved_head[:12]

        opts = ReviewOptions(
            use_llm=not no_llm,
            explain=not no_explain,
            triage=not no_triage,
            verify=verify,
            sandbox_mode=typed_mode,
            config_path=config,
            out_dir=effective_out,
            cleanup=cleanup,
            workdir=workdir,
        )
        # Gemini with local fallback when LLM_PROVIDER=gemini; None keeps the Ollama-only default.
        # Agents need an LLM: with --no-llm the default rules do the whole review.
        if agents and opts.use_llm:
            route = build_agent_route(settings)
            final = run_agentic_review(
                repo,
                base,
                head,
                opts,
                settings=settings,
                llm=route.small if route else local_agent_llm(settings),
                cache=route.cache if route else LLMCache(settings.llm_cache_dir),
            )
        else:
            route = build_route(settings) if opts.use_llm else None
            final = run_review(
                repo,
                base,
                head,
                options=opts,
                settings=settings,
                llm_small=route.small if route else None,
                llm_large=route.large if route else None,
                cache=route.cache if route else None,
            )
        if route is not None:
            final = add_route_notices(final, route.notices(), effective_out)
        if (typed_mode or settings.sandbox_mode) == "docker":
            remove_old_images(settings)
        logger.info(
            "Review complete verdict=%s impact=%d findings=%d out=%s",
            final.verdict,
            final.impact_score,
            len(final.findings),
            effective_out,
        )
        if json_out:
            typer.echo(final.model_dump_json(indent=2))
        else:
            report_text = (effective_out / "report.md").read_text(encoding="utf-8")
            typer.echo(report_text, nl=False)
    except (IngestError, SandboxError, ValidationError, ValueError, OSError, RuntimeError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None
    finally:
        if route is not None:
            route.close()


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
    triage: Annotated[
        bool,
        typer.Option("--triage", help="Run host-side LLM triage on SEC_sast findings (downgrade-only)."),
    ] = False,
) -> None:
    """Run the Security Reviewer on a local PR (optionally with `--triage`) and print JSON."""
    _run_agent_cli(
        "security",
        repo=repo,
        base=base,
        head=head,
        config=config,
        mode=mode,
        workdir=workdir,
        cleanup=cleanup,
        triage=triage,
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
        remove_old_images(settings)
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
    """Remove leftover sandbox containers and the sandbox images of older code versions."""
    _configure_stderr_logging()
    try:
        removed = cleanup_sandbox_containers()
        images = remove_old_images(load_settings())
        typer.echo(json.dumps({"removed": removed, "removed_images": images}, indent=2))
    except (SandboxError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None


@app.command()
def serve(
    port: Annotated[
        int,
        typer.Option("--port", min=1, max=65535, help="Local TCP port for the web UI server."),
    ] = 8765,
    host: Annotated[
        str,
        typer.Option("--host", help="Bind host (must be loopback unless --unsafe-bind is set)."),
    ] = "127.0.0.1",
    allow_root: Annotated[
        list[Path] | None,
        typer.Option(
            "--allow-root",
            help="Additional local directory root(s) allowed for repository paths (repeatable).",
        ),
    ] = None,
    open_browser: Annotated[
        bool,
        typer.Option("--open", help="Try opening the launch URL in the default browser."),
    ] = False,
    unsafe_bind: Annotated[
        bool,
        typer.Option("--unsafe-bind", help="Allow binding a non-loopback host (unsafe on shared networks)."),
    ] = False,
) -> None:
    """Start the local single-user FastAPI web UI (`prreview serve`)."""
    _configure_stderr_logging()
    try:
        import secrets
        import webbrowser

        import uvicorn

        from prreview.web.app import create_app
        from prreview.web.security import (
            WebSecurityConfig,
            WebValidationError,
            compute_allowed_roots,
            validate_bind_host,
        )

        settings = load_settings()
        bound_host = validate_bind_host(host, unsafe_bind=unsafe_bind)
        repo_root = Path(__file__).resolve().parents[2]
        allowed_roots = compute_allowed_roots(settings, repo_root, allow_root or [])
        token = secrets.token_urlsafe(32)
        security = WebSecurityConfig(
            host=bound_host,
            port=port,
            unsafe_bind=unsafe_bind,
            token=token,
            allowed_roots=allowed_roots,
        )
        web_app = create_app(settings=settings, security=security, repo_root=repo_root)
        url_host = f"[{bound_host}]" if ":" in bound_host and not bound_host.startswith("[") else bound_host
        launch_url = f"http://{url_host}:{port}/?token={token}"
        typer.echo(f"PR Review Web UI listening on {launch_url}")
        typer.echo(f"API header: X-Prreview-Token: {token}", err=True)

        if open_browser:
            try:
                webbrowser.open(launch_url)
            except Exception:
                pass

        uvicorn.run(web_app, host=bound_host, port=port, log_level="warning")
    except (WebValidationError, ImportError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None


demo_app = typer.Typer(
    help="Demo kit: build and record the demo scenarios, then check the machine before a live demo.",
    no_args_is_help=True,
)
app.add_typer(demo_app, name="demo")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@demo_app.command("prepare")
def demo_prepare(
    mode: Annotated[
        str | None,
        typer.Option("--mode", help="'docker' or 'none' (default: docker if the sandbox image exists)."),
    ] = None,
    no_benchmark: Annotated[
        bool,
        typer.Option("--no-benchmark", help="Skip the three tools-only benchmark replays."),
    ] = False,
    only: Annotated[
        list[str] | None,
        typer.Option("--only", help="Record only these scenario names (repeatable)."),
    ] = None,
) -> None:
    """Build the demo repo, run every scenario in full mode, and save replays to demo/replays/."""
    from prreview.demo.prepare import PrepareError, format_table, prepare_demo

    _configure_stderr_logging()
    try:
        if mode is not None and mode not in ("docker", "none"):
            raise ValueError(f"Invalid --mode {mode!r}: expected 'docker' or 'none'")
        rows = prepare_demo(
            load_settings(),
            _PROJECT_ROOT,
            mode=mode,
            benchmark=not no_benchmark,
            only=set(only) if only else None,
        )
        typer.echo(format_table(rows))
    except (
        PrepareError,
        IngestError,
        SandboxError,
        ValidationError,
        ValueError,
        OSError,
        RuntimeError,
    ) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None


def _gemini_client() -> tuple[Settings, GeminiLLM]:
    settings = load_settings()
    return settings, GeminiLLM.from_settings(settings)


@keys_app.command("check")
def keys_check() -> None:
    """Test every Gemini key with one tiny request; keys that wait for their daily reset are not called."""
    settings, client = _gemini_client()
    book = KeyBook(settings.llm_cache_dir / KEY_FILE)
    if not settings.gemini_keys:
        typer.echo("No Gemini key in .env. Add one with: prreview keys add")
        raise typer.Exit(code=1)
    working = 0
    for number, key in enumerate(settings.gemini_keys, start=1):
        known = book.stop_of(key, settings.gemini_model)
        try:
            stop = known if known and known.kind == "daily_limit" else client.check_key(key)
            text = stop.describe() if stop else "works"
        except LLMError as exc:
            stop, text = None, f"not checked: {exc}"
        ok = text == "works"
        working += ok
        typer.secho(f"key {number}: {text}", fg="green" if ok else "yellow")
    if not working:
        typer.echo("No key works now: reviews use the local model.")
        raise typer.Exit(code=1)


@keys_app.command("add")
def keys_add() -> None:
    """Ask for a Gemini key (hidden typing), check it, and save it in .env."""
    settings, client = _gemini_client()
    key = typer.prompt("Paste the Gemini key (nothing is shown)", hide_input=True).strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,300}", key):
        typer.echo("This does not look like a Gemini key. Nothing was saved.", err=True)
        raise typer.Exit(code=1)
    if key in settings.gemini_keys:
        typer.echo("This key is already saved.")
        return
    try:
        stop = client.check_key(key)
    except LLMError as exc:
        typer.echo(f"The key could not be checked: {exc}. Nothing was saved.", err=True)
        raise typer.Exit(code=1) from None
    if stop is not None and stop.kind == "refused":
        typer.echo("Google refuses this key. Nothing was saved.", err=True)
        raise typer.Exit(code=1)
    env_file = Path(".env")
    saved = dotenv_values(env_file) if env_file.is_file() else {}
    names = ["GEMINI_API_KEY", *(f"GEMINI_API_KEY_{n}" for n in range(2, 100))]
    name = next(n for n in names if not (saved.get(n) or "").strip())
    set_key(env_file, name, key, quote_mode="never")
    env_file.chmod(0o600)  # only this user may read the keys
    typer.secho(f"Saved in .env as {name}: {stop.describe() if stop else 'it works'}.", fg="green")
    typer.echo("Keys of the same Google project share one daily limit.")


@demo_app.command("check")
def demo_check(
    port: Annotated[int, typer.Option("--port", help="Port the web UI will use.")] = 8765,
) -> None:
    """Preflight checklist for a live demo (exit code 1 if any item is red)."""
    from prreview.demo.check import collect_inputs

    try:
        items = collect_inputs(load_settings(), _PROJECT_ROOT, port=port)
    except (FileNotFoundError, ImportError, ValueError, OSError) as exc:
        typer.echo(_format_single_line_error(exc), err=True)
        raise typer.Exit(code=1) from None
    for it in items:
        mark = "[ok] " if it.ok else "[RED]"
        typer.secho(f"{mark} {it.name:16} {it.detail}", fg="green" if it.ok else "red")
        if not it.ok and it.fix:
            typer.echo(f"       fix: {it.fix}")
    reds = sum(1 for it in items if not it.ok)
    if reds:
        typer.secho(f"{reds} red item(s): fix them, then run again.", fg="red")
        raise typer.Exit(code=1)
    typer.secho("All green: ready for the demo.", fg="green")
