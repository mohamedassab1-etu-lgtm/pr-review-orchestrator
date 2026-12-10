"""Fixed LangGraph review workflow and `run_review` library API (Phase 4)."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from prreview.config import SandboxMode, Settings, load_settings
from prreview.llm import LLM, LLMCache, OllamaLLM
from prreview.nodes.enrich import enrich_reports
from prreview.nodes.ingest import IngestError, cleanup_worktrees, ingest_local
from prreview.nodes.join import join_node
from prreview.nodes.plan import plan_node
from prreview.nodes.verify import VerifyRunner, verify_node
from prreview.observability.budget import BudgetGuard
from prreview.observability.trace import (
    TraceLogger,
    reset_current_trace_logger,
    set_current_trace_logger,
    traced,
)
from prreview.sandbox import run_agent_sandboxed
from prreview.schemas import AgentName, AgentReport, FinalReview, PRContext, ReviewState
from prreview.synthesis.merge import merge_and_rank_findings
from prreview.synthesis.render import render_markdown
from prreview.synthesis.scoring import score_and_verdict
from prreview.synthesis.synthesizer import synthesize_summary_with_reason

DEFAULT_RECURSION_LIMIT = 25
MAX_VERIFIER_LOOPS = 1

logger = logging.getLogger(__name__)

AgentRunner = Callable[[AgentName, PRContext, Path | None, Settings], AgentReport]


@dataclass(frozen=True)
class ReviewOptions:
    """Configuration switches controlling a full `run_review` execution."""

    use_llm: bool = True
    explain: bool = True
    triage: bool = True
    synthesize: bool = True
    verify: bool = True
    sandbox_mode: SandboxMode | None = None
    config_path: Path | None = None
    out_dir: Path | None = None
    cleanup: bool = False
    workdir: Path | None = None


def _default_agent_runner(
    agent_name: AgentName,
    pr: PRContext,
    config_path: Path | None,
    settings: Settings,
) -> AgentReport:
    return run_agent_sandboxed(agent_name, pr, config_path=config_path, settings=settings)


def _make_analyst_node(
    agent_name: AgentName,
    *,
    settings: Settings,
    config_path: Path | None,
    semaphore: threading.Semaphore,
    agent_runner: AgentRunner,
) -> Callable[[ReviewState], dict[str, Any]]:
    @traced(agent_name, agent=agent_name)
    def _run_analyst(state: ReviewState) -> dict[str, Any]:
        plan = state["plan"]
        if agent_name not in plan.run:
            return {
                "reports": [
                    AgentReport(
                        agent=agent_name,
                        status="ok",
                        findings=[],
                        metrics={"skipped": 1.0},
                    )
                ]
            }
        with semaphore:
            report = agent_runner(agent_name, state["pr"], config_path, settings)
        return {"reports": [report]}

    return _run_analyst


def _default_synthesize(
    state: ReviewState,
    large_llm: LLM,
    budget: BudgetGuard,
    cache: LLMCache | None,
    use_synth_llm: bool,
    elapsed_s: float,
) -> tuple[FinalReview, list[str], str | None]:
    merged = merge_and_rank_findings(state.get("verified", []))
    impact, verdict = score_and_verdict(merged)
    analysts = dict(state.get("analysts", {}))
    notices = list(state.get("notices", []))

    summary, before_merging, synth_calls, s_in, s_out, fallback, reject_reason = (
        synthesize_summary_with_reason(
            merged,
            verdict=verdict,
            impact=impact,
            analysts=analysts,
            llm=large_llm,
            budget=budget,
            cache=cache,
            use_llm=use_synth_llm,
        )
    )
    if fallback and budget.is_exceeded() and "LLM budget reached" not in " ".join(notices):
        notices.append("LLM budget reached; synthesizer used deterministic summary.")
    if reject_reason is not None:
        notices.append(f"summary: template (LLM output rejected: {reject_reason})")

    final = FinalReview(
        verdict=verdict,
        impact_score=impact,
        summary=summary,
        findings=merged,
        analysts=analysts,
        cost={
            "tokens_in": float(int(state.get("tokens_in", 0)) + s_in),
            "tokens_out": float(int(state.get("tokens_out", 0)) + s_out),
            "llm_calls": float(int(state.get("llm_calls", 0)) + synth_calls),
            "verified_confirmed": float(int(state.get("verified_confirmed", 0))),
            "verified_downgraded": float(int(state.get("verified_downgraded", 0))),
            "verified_dropped": float(int(state.get("verified_dropped", 0))),
            "seconds": round(elapsed_s, 4),
            "usd": 0.0,
        },
        notices=notices,
    )
    return final, before_merging, reject_reason


def build_graph(
    *,
    settings: Settings | None = None,
    options: ReviewOptions | None = None,
    llm_small: LLM | None = None,
    llm_large: LLM | None = None,
    budget: BudgetGuard | None = None,
    cache: LLMCache | None = None,
    agent_runner: AgentRunner | None = None,
    verify_runner: VerifyRunner | None = None,
    synthesizer_fn: Callable[[ReviewState, LLM, BudgetGuard, LLMCache | None, bool, float], FinalReview]
    | None = None,
    ingest_fn: Callable[[], PRContext] | None = None,
    run_started_at: float | None = None,
) -> Any:
    """Assemble and compile the fixed LangGraph PR-review topology."""
    cfg = settings or load_settings()
    opts = options or ReviewOptions()
    small_llm = llm_small if llm_small is not None else OllamaLLM.from_settings(cfg, use_large=False)
    large_llm = llm_large if llm_large is not None else OllamaLLM.from_settings(cfg, use_large=True)
    active_budget = budget or BudgetGuard(cfg.max_tokens_per_pr, float(cfg.run_timeout_s))
    active_cache = cache if cache is not None else LLMCache(cfg.llm_cache_dir)
    runner = agent_runner or _default_agent_runner
    semaphore = threading.Semaphore(max(1, cfg.sandbox_max_parallel))
    started = run_started_at if run_started_at is not None else time.perf_counter()

    @traced("ingest")
    def _ingest_node(state: ReviewState) -> dict[str, Any]:
        if "pr" in state and state["pr"] is not None:
            return {"pr": state["pr"], "loops": int(state.get("loops", 0))}
        if ingest_fn is not None:
            return {"pr": ingest_fn(), "loops": int(state.get("loops", 0))}
        raise ValueError("ReviewState requires 'pr' when invoking compiled graph without ingest_fn")

    @traced("plan")
    def _plan_node(state: ReviewState) -> dict[str, Any]:
        return plan_node(state, max_files_per_agent=cfg.max_files_per_agent)

    @traced("join")
    def _join_node(state: ReviewState) -> dict[str, Any]:
        return join_node(state)

    @traced("enrich")
    def _enrich_node(state: ReviewState) -> dict[str, Any]:
        reports = state.get("enriched_reports") or state.get("reports") or []
        return enrich_reports(
            list(reports),
            state,
            llm=small_llm,
            budget=active_budget,
            cache=active_cache,
            use_llm=opts.use_llm,
            explain=opts.explain,
            triage=opts.triage,
        )

    @traced("verify")
    def _verify_node(state: ReviewState) -> dict[str, Any]:
        return verify_node(
            state,
            verify_enabled=opts.verify,
            verify_runner=verify_runner,
            config_path=opts.config_path,
            settings=cfg,
        )

    @traced("synthesize")
    def _synthesize_node(state: ReviewState) -> dict[str, Any]:
        elapsed = time.perf_counter() - started
        if synthesizer_fn is not None:
            final = synthesizer_fn(
                state,
                large_llm,
                active_budget,
                active_cache,
                opts.use_llm and opts.synthesize,
                elapsed,
            )
            return {"final": final}
        final_obj, before_merging, reject_reason = _default_synthesize(
            state,
            large_llm,
            active_budget,
            active_cache,
            opts.use_llm and opts.synthesize,
            elapsed,
        )
        if opts.out_dir is not None and "pr" in state:
            out_path = Path(opts.out_dir)
            out_path.mkdir(parents=True, exist_ok=True)
            (out_path / "final.json").write_text(final_obj.model_dump_json(indent=2) + "\n", encoding="utf-8")
            md = render_markdown(final_obj, state["pr"], before_merging=before_merging)
            (out_path / "report.md").write_text(md, encoding="utf-8")
        out: dict[str, Any] = {"final": final_obj}
        if reject_reason is not None:
            out["trace_error"] = f"summary: template (LLM output rejected: {reject_reason})"
        return out

    _dep_fn = _make_analyst_node(
        "dependency",
        settings=cfg,
        config_path=opts.config_path,
        semaphore=semaphore,
        agent_runner=runner,
    )
    _debt_fn = _make_analyst_node(
        "debt",
        settings=cfg,
        config_path=opts.config_path,
        semaphore=semaphore,
        agent_runner=runner,
    )
    _sec_fn = _make_analyst_node(
        "security",
        settings=cfg,
        config_path=opts.config_path,
        semaphore=semaphore,
        agent_runner=runner,
    )

    def _dependency_node(state: ReviewState) -> dict[str, Any]:
        return _dep_fn(state)

    def _debt_node(state: ReviewState) -> dict[str, Any]:
        return _debt_fn(state)

    def _security_node(state: ReviewState) -> dict[str, Any]:
        return _sec_fn(state)

    graph = StateGraph(ReviewState)
    graph.add_node("ingest", _ingest_node)
    graph.add_node("plan", _plan_node)
    graph.add_node("dependency", _dependency_node)
    graph.add_node("debt", _debt_node)
    graph.add_node("security", _security_node)
    graph.add_node("join", _join_node)
    graph.add_node("enrich", _enrich_node)
    graph.add_node("verify", _verify_node)
    graph.add_node("synthesize", _synthesize_node)

    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "plan")
    graph.add_edge("plan", "dependency")
    graph.add_edge("plan", "debt")
    graph.add_edge("plan", "security")
    graph.add_edge(["dependency", "debt", "security"], "join")
    graph.add_edge("join", "enrich")
    graph.add_edge("enrich", "verify")
    graph.add_edge("verify", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


def _effective_settings(base: Settings | None, opts: ReviewOptions) -> Settings:
    cfg = base if base is not None else load_settings()
    if opts.sandbox_mode is not None:
        cfg = Settings(**{**cfg.__dict__, "sandbox_mode": opts.sandbox_mode})
    if opts.workdir is not None:
        cfg = Settings(**{**cfg.__dict__, "prreview_workdir": opts.workdir.expanduser()})
    return cfg


def run_review(
    repo: str | Path,
    base: str,
    head: str,
    options: ReviewOptions | None = None,
    *,
    settings: Settings | None = None,
    llm_small: LLM | None = None,
    llm_large: LLM | None = None,
    budget: BudgetGuard | None = None,
    cache: LLMCache | None = None,
    agent_runner: AgentRunner | None = None,
    verify_runner: VerifyRunner | None = None,
) -> FinalReview:
    """Ingest a local PR and run the full fixed LangGraph review pipeline returning `FinalReview`."""
    opts = options or ReviewOptions()
    cfg = _effective_settings(settings, opts)
    run_id = uuid.uuid4().hex[:12]
    started = time.perf_counter()

    # Determine trace location (`<out_dir>/trace.jsonl` when `out_dir` is given, else `cfg.trace_dir`).
    trace_dir = opts.out_dir if opts.out_dir is not None else cfg.trace_dir
    trace_logger = TraceLogger(trace_dir=trace_dir, run_id=run_id)
    if opts.out_dir is not None:
        trace_logger.path = Path(opts.out_dir) / "trace.jsonl"
        trace_logger.path.parent.mkdir(parents=True, exist_ok=True)
        trace_logger.path.write_text("", encoding="utf-8")

    token = set_current_trace_logger(trace_logger)
    captured_pr: list[PRContext] = []

    def _run_ingest() -> PRContext:
        pr_obj = ingest_local(
            repo,
            base,
            head,
            workdir=cfg.prreview_workdir,
            tool_timeout_s=cfg.tool_timeout_s,
            cleanup_on_error=opts.cleanup,
        )
        captured_pr.append(pr_obj)
        return pr_obj

    try:
        compiled = build_graph(
            settings=cfg,
            options=opts,
            llm_small=llm_small,
            llm_large=llm_large,
            budget=budget,
            cache=cache,
            agent_runner=agent_runner,
            verify_runner=verify_runner,
            ingest_fn=_run_ingest,
            run_started_at=started,
        )
        result_state = compiled.invoke(
            {"loops": 0},
            config={"recursion_limit": DEFAULT_RECURSION_LIMIT},
        )
        return result_state["final"]  # type: ignore[no-any-return]
    finally:
        reset_current_trace_logger(token)
        if opts.cleanup and captured_pr:
            pr_obj = captured_pr[0]
            try:
                cleanup_worktrees(
                    repo,
                    [Path(pr_obj.base_dir), Path(pr_obj.head_dir)],
                    timeout_s=cfg.tool_timeout_s,
                )
            except IngestError as exc:
                logger.warning("Failed cleaning up worktrees after review: %s", exc)
