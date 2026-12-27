"""LangGraph of agent mode, and `run_agentic_review`, the counterpart of `run_review`.

    ingest -> plan -> dependency | debt | security -> join        (same nodes as the default pipeline)
           -> supervise -> investigate -> supervisor_review --(once)--> investigate
           -> enrich -> verify -> synthesize

The tools always run first, so the agents can never make the review miss what the default rules find.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from prreview.agentic import policy
from prreview.agentic.facts import RepoFacts
from prreview.agentic.facts_entry import collect_facts
from prreview.agentic.limits import AGENT_MAX_TOKENS, MAX_SEND_BACKS
from prreview.agentic.llm import AgentLLM
from prreview.agentic.report import write_agent_files
from prreview.agentic.session import AgentSession
from prreview.config import Settings, load_settings
from prreview.graph import (
    DEFAULT_RECURSION_LIMIT,
    AgentRunner,
    ReviewOptions,
    _default_agent_runner,
    _effective_settings,
    _make_analyst_node,
)
from prreview.llm import LLM, LLMCache
from prreview.llm_steps.sanitize import template_explanation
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
from prreview.schemas import AgentName, AgentReport, FinalReview, PRContext, ReviewState
from prreview.synthesis.merge import merge_and_rank_findings
from prreview.synthesis.render import render_markdown
from prreview.synthesis.scoring import score_and_verdict
from prreview.synthesis.synthesizer import synthesize_summary_with_reason

logger = logging.getLogger(__name__)

ANALYSTS: tuple[AgentName, ...] = ("dependency", "debt", "security")
FactsLoader = Callable[[PRContext, Path | None, Settings], RepoFacts]


def _with_templates(reports: list[AgentReport]) -> list[AgentReport]:
    """Give every finding its default explanation; an analyst may replace it later."""
    return [
        r.model_copy(
            update={
                "findings": [
                    f.model_copy(update={"explanation": template_explanation(f)}) for f in r.findings
                ]
            }
        )
        for r in reports
    ]


def _synthesize(
    state: ReviewState, session: AgentSession, opts: ReviewOptions, cache: LLMCache | None, elapsed_s: float
) -> dict[str, Any]:
    """Apply the agents' decisions within the limits, then score, verdict and summary."""
    verified = state.get("verified", [])
    default_findings = merge_and_rank_findings(verified)
    default_impact, default_verdict = score_and_verdict(default_findings)

    decided, session.log.decisions = policy.apply_decisions(verified, session.decisions(), session.llm.model)
    findings = merge_and_rank_findings([*decided, *session.new_findings])
    impact, computed = score_and_verdict(findings)
    proposal = session.propose(findings, default_verdict, computed, impact)
    verdict = policy.decide_verdict(
        default_verdict,
        computed,
        proposal,
        protected=any(policy.is_protected(f) for f in default_findings),
    )
    session.log.verdict = verdict

    analysts = dict(state.get("analysts", {}))
    budget = session.llm.budget
    summary, before_merging, _calls, _in, _out, _fallback, rejected = synthesize_summary_with_reason(
        findings,
        verdict=verdict.final,
        impact=impact,
        analysts=analysts,
        llm=session.llm,  # type: ignore[arg-type]
        budget=budget,
        cache=cache,
        use_llm=opts.synthesize and session.log.status != "failed",
    )
    session.log.llm_calls = session.llm.calls
    notices = [*state.get("notices", []), *session.notices()]
    if verdict.final != default_verdict or impact != default_impact:
        notices.append(
            f"Default rules alone: {default_verdict} ({default_impact}/100). "
            f"With the agents: {verdict.final} ({impact}/100)."
        )
    if rejected is not None:
        notices.append(f"summary: template (LLM output rejected: {rejected})")
    final = FinalReview(
        verdict=verdict.final,
        impact_score=impact,
        summary=summary,
        findings=findings,
        analysts=analysts,
        cost={
            "tokens_in": float(budget.tokens_in),
            "tokens_out": float(budget.tokens_out),
            "llm_calls": float(session.llm.calls),
            "verified_confirmed": float(state.get("verified_confirmed", 0)),
            "verified_downgraded": float(state.get("verified_downgraded", 0)),
            "verified_dropped": float(state.get("verified_dropped", 0)),
            "seconds": round(elapsed_s, 4),
            "usd": 0.0,
        },
        notices=notices,
    )
    if opts.out_dir is not None:
        opts.out_dir.mkdir(parents=True, exist_ok=True)
        (opts.out_dir / "final.json").write_text(final.model_dump_json(indent=2) + "\n", encoding="utf-8")
        markdown = render_markdown(final, state["pr"], before_merging=before_merging)
        write_agent_files(opts.out_dir, session.log, markdown)
    return {"final": final}


def build_agentic_graph(
    *,
    settings: Settings,
    options: ReviewOptions,
    session: AgentSession,
    cache: LLMCache | None,
    ingest: Callable[[], PRContext],
    agent_runner: AgentRunner | None = None,
    verify_runner: VerifyRunner | None = None,
    facts_loader: FactsLoader | None = None,
    started: float | None = None,
) -> Any:
    """Assemble the graph. Edges are written by us; inside `investigate` the LLM chooses its tools."""
    started_at = started if started is not None else time.perf_counter()
    load_facts = facts_loader or collect_facts
    semaphore = threading.Semaphore(max(1, settings.sandbox_max_parallel))
    send_backs = 0
    trace = session.trace

    def _reports(state: ReviewState) -> list[AgentReport]:
        return list(state.get("enriched_reports") or [])

    @traced("ingest")
    def _ingest(_state: ReviewState) -> dict[str, Any]:
        return {"pr": ingest(), "loops": 0}

    @traced("plan")
    def _plan(state: ReviewState) -> dict[str, Any]:
        return plan_node(state, max_files_per_agent=settings.max_files_per_agent)

    @traced("join")
    def _join(state: ReviewState) -> dict[str, Any]:
        return join_node(state)

    @traced("supervise")
    def _supervise(state: ReviewState) -> dict[str, Any]:
        pr = state["pr"]
        session.open(pr, lambda: load_facts(pr, options.config_path, settings), _reports(state))
        return {"loops": send_backs}

    @traced("investigate")
    def _investigate(state: ReviewState) -> dict[str, Any]:
        session.work(state["pr"], _reports(state))
        return {"loops": send_backs}

    @traced("supervisor_review")
    def _review(state: ReviewState) -> dict[str, Any]:
        nonlocal send_backs
        if send_backs < MAX_SEND_BACKS and session.review(_reports(state)):
            send_backs += 1
        return {"loops": send_backs}

    def _enrich(state: ReviewState) -> dict[str, Any]:
        """End of the agents' phase. Traced by hand: its duration is that of the whole phase."""
        session.close()
        if trace is not None:
            trace.write(
                node="enrich",
                status="partial" if session.log.status in ("partial", "failed") else "ok",
                seconds=time.perf_counter() - session.started,
                tokens_in=session.llm.budget.tokens_in,
                tokens_out=session.llm.budget.tokens_out,
                error="; ".join(session.log.problems) or None,
            )
        return {"enriched_reports": _with_templates(_reports(state))}

    @traced("verify")
    def _verify(state: ReviewState) -> dict[str, Any]:
        # The Verifier sees the findings BEFORE any agent decision, exactly like in the default pipeline.
        return verify_node(
            state,
            verify_enabled=options.verify,
            verify_runner=verify_runner,
            config_path=options.config_path,
            settings=settings,
        )

    @traced("synthesize")
    def _final(state: ReviewState) -> dict[str, Any]:
        return _synthesize(state, session, options, cache, time.perf_counter() - started_at)

    graph = StateGraph(ReviewState)
    steps: dict[str, Any] = {
        "ingest": _ingest,
        "plan": _plan,
        "join": _join,
        "supervise": _supervise,
        "investigate": _investigate,
        "supervisor_review": _review,
        "enrich": _enrich,
        "verify": _verify,
        "synthesize": _final,
    }
    for name, node in steps.items():
        graph.add_node(name, node)
    for analyst in ANALYSTS:
        node = _make_analyst_node(
            analyst,
            settings=settings,
            config_path=options.config_path,
            semaphore=semaphore,
            agent_runner=agent_runner or _default_agent_runner,
        )
        graph.add_node(analyst, node)  # type: ignore[call-overload, arg-type]
        graph.add_edge("plan", analyst)

    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "plan")
    graph.add_edge(list(ANALYSTS), "join")
    graph.add_edge("join", "supervise")
    graph.add_edge("supervise", "investigate")
    graph.add_edge("investigate", "supervisor_review")
    graph.add_conditional_edges(
        "supervisor_review",
        lambda _state: "investigate" if session.next_tasks else "enrich",
        {"investigate": "investigate", "enrich": "enrich"},
    )
    graph.add_edge("enrich", "verify")
    graph.add_edge("verify", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


def run_agentic_review(
    repo: str | Path,
    base: str,
    head: str,
    options: ReviewOptions,
    *,
    llm: LLM,
    settings: Settings | None = None,
    cache: LLMCache | None = None,
    budget: BudgetGuard | None = None,
    agent_runner: AgentRunner | None = None,
    verify_runner: VerifyRunner | None = None,
    facts_loader: FactsLoader | None = None,
) -> FinalReview:
    """Review a local PR in agent mode. Same inputs, output and files as `run_review`, plus agents.json."""
    cfg = _effective_settings(settings or load_settings(), options)
    started = time.perf_counter()
    trace = TraceLogger(trace_dir=options.out_dir or cfg.trace_dir, run_id=uuid.uuid4().hex[:12])
    if options.out_dir is not None:
        trace.path = options.out_dir / "trace.jsonl"
    trace.path.parent.mkdir(parents=True, exist_ok=True)
    trace.path.write_text("", encoding="utf-8")

    guard = budget or BudgetGuard(max(AGENT_MAX_TOKENS, cfg.max_tokens_per_pr), float(cfg.run_timeout_s))
    session = AgentSession(AgentLLM(llm, cache, guard), trace)
    captured: list[PRContext] = []

    def _ingest() -> PRContext:
        pr = ingest_local(
            repo,
            base,
            head,
            workdir=cfg.prreview_workdir,
            tool_timeout_s=cfg.tool_timeout_s,
            cleanup_on_error=options.cleanup,
        )
        captured.append(pr)
        return pr

    token = set_current_trace_logger(trace)
    try:
        graph = build_agentic_graph(
            settings=cfg,
            options=options,
            session=session,
            cache=cache,
            ingest=_ingest,
            agent_runner=agent_runner,
            verify_runner=verify_runner,
            facts_loader=facts_loader,
            started=started,
        )
        state = graph.invoke({"loops": 0}, config={"recursion_limit": DEFAULT_RECURSION_LIMIT})
        return state["final"]  # type: ignore[no-any-return]
    finally:
        reset_current_trace_logger(token)
        if options.cleanup and captured:
            _cleanup(repo, captured[0], cfg)


def _cleanup(repo: str | Path, pr: PRContext, cfg: Settings) -> None:
    try:
        cleanup_worktrees(repo, [Path(pr.base_dir), Path(pr.head_dir)], timeout_s=cfg.tool_timeout_s)
    except IngestError as exc:
        logger.warning("Failed cleaning up worktrees after review: %s", exc)
