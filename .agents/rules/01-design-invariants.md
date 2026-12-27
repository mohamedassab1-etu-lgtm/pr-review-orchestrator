---
trigger: always_on
description: The 7 design invariants and the AR1-AR8 taxonomy of the PR Review Orchestrator
---
# Design invariants (frozen; changing one requires /log-decision)

1. **Deterministic first, LLM second.** Cycles, counts, complexity, graph deltas, Semgrep matches are computed by
   code. The LLM only interprets, filters (triage), explains and writes prose. Never ask an LLM to count, compute
   or decide a number.
2. **Evidence-grounded findings.** `Finding.evidence` has `min_length=1` and holds machine facts (rule id, edge
   list, metric values, line ranges). The Synthesizer may not invent findings; it only rephrases the verified list
   and must keep finding ids. After the LLM writes the report, code checks every id exists.
3. **Delta-only judgment.** Run tools on base AND head and diff results. Pre-existing issues are context
   (`introduced_by_pr=False`) and never counted in the score.
4. **Verdict and impact score are computed by code** (formula in `docs/PROJECT_SPEC.md` section 10). The LLM never
   chooses verdict, severity numbers or the score.
5. **Everything is bounded:** tokens per run, files analysed, tool turns (`max_turns`), reflection loops (max 1),
   per-tool and per-run timeouts. Hitting a bound produces a clear notice in the report, not a crash.
6. **Partial results beat crashes.** Each analyst returns an `AgentReport` with `status` in {ok, partial, failed}.
   One failing analyst never hides the others. Catch exceptions at node boundaries and log them.
7. **Typed contracts.** Every boundary uses pydantic v2 models (`src/prreview/schemas.py`). LLM JSON is validated;
   on validation error `call_json` retries ONCE with the error message and raises if it still fails, so the calling node
   falls back to deterministic output.

## Agent mode (logged 2026-12-27, `src/prreview/agentic/`)
Rules 1, 2 and 4 above hold as written for the default rules. In agent mode the LLM may also: choose read-only
tools, move a severity by one level, report a finding that code then proves, and propose a verdict that code keeps
within one step of the default one. Numbers are still computed by code, and any doubt or failure means the default rules.

## Taxonomy (closed). A regression type exists only if a non-LLM signal detects it
AR1 new dependency cycle | AR2 layer violation | AR3 coupling increase / hub | AR4 blast-radius explosion |
AR5 God module (signals by code, judgment by LLM) | AR6 cross-boundary shortcut | AR7 public API break |
AR8 new infrastructure dependency. Non-architecture categories: DEBT_*, SEC_*.

## Graph conventions (common bug source)
- Edge `u -> v` means "u imports v" (u depends on v).
- Dependents of v (its blast radius) = `nx.ancestors(g, v)`. Add an assert-based test on a toy graph.
- Typing-only imports (`if TYPE_CHECKING`) are excluded from runtime edges; lazy imports are tagged `lazy=True`.

## Before you say a task is finished, verify
- [ ] No measurable quantity is produced by an LLM.
- [ ] New findings carry evidence and a stable id.
- [ ] The result is a delta (base vs head), not a whole-repo audit.
- [ ] Bounds and failure policy are respected; tests cover a failing tool case.
