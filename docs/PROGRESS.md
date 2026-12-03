# PROGRESS.md — running log (updated by /end-session)

## Current status
- Plan: 2 weeks, start 2026-12-02, internal deadline 2026-12-13, **hard deadline 2026-12-14** (buffer only on Dec 14). No Docker until the project is finished.
- Day / phase: Day 2 — Phase 1 complete; starting Phase 2 (Dependency Analyst)
- Done: workspace created; 2-week no-Docker plan aligned; datasets downloaded (`swebench_subset.json` + 4 repos); D3 finalized (`ollama` `qwen2.5-coder:7b`); Phase 1 Steps 1–6 complete (`schemas.py`, `config.py`, `llm.py`, `observability/`, `nodes/ingest.py`, toy repo generator + 13 branches, `prreview ingest` CLI + `scripts/make_toy_repo.py`); Phase 1 exit test passing across all 13 toy branches; professor answers logged in `DECISIONS.md` (LangGraph confirmed, local Ollama accepted, Verifier + A1 + live demo in MVP, hard deadline 2026-12-14).
- Next: Phase 2 — Dependency Analyst (`src/prreview/agents/dependency/`).
- Open problems: none.
- Decisions needing approval: none (all open questions in `DECISIONS.md` answered and logged).

## Log
| Date | Done | Next | Notes |
|------|------|------|-------|
| 2026-12-02 | Workspace bootstrapped | Week 1 scaffolding | |
| 2026-12-02 | Plan changed to 2 weeks; Docker removed from the MVP (D8, D10 updated) | Phase 1 scaffolding | Docker only after all deliverables are done |
| 2026-12-03 | Datasets downloaded (`swebench_subset.json` committed); docs/rules aligned with no-Docker safeguards and `.env.example` | Phase 1 Step 1 (Skeleton) | Local Ollama `qwen2.5-coder:7b` |
| 2026-12-03 | Phase 1 Step 1 (Skeleton): package stubs, CLI stub, smoke tests (`pytest -q` 2 passed); ruff config fixed (`extend-exclude = ["scripts"]`) and `src/tests` formatted | Phase 1 Step 2 (Contracts) | `prreview` already editable-installed in `~/.venvs/prreview` |
| 2026-12-03 | Phase 1 Step 2 (Contracts): `schemas.py` per spec §4 + `ChangedFile`/`SkippedFile`/`make_finding_id` (`pytest -q` 16 passed, `ruff`, `mypy` clean) | Phase 1 Step 3 (Infrastructure) | `make_finding_id` rejects non-JSON types |
| 2026-12-03 | Phase 1 Step 3 (Infrastructure): `config.py`, `budget.py`, `llm.py` (`OllamaLLM`, `FakeLLM`, `LLMCache`, `call_json`), `trace.py` (`traced()`); `pytest -q` 44 passed, `ruff`, `mypy` clean | Phase 1 Step 4 (Ingestion) | Integration marker registered in `pyproject.toml` |
| 2026-12-03 | D3 logged in `DECISIONS.md`; Phase 1 Step 4 (Local ingestion): `ingest_local`, worktree reuse/cleanup, `-M -z` / `-U0` diffs, filtering, caps, safeguards (`pytest -q` 58 passed, `ruff`, `mypy` clean) | Phase 1 Step 5 (Toy repo generator) | Handles spaces/non-ASCII filenames |
| 2026-12-03 | Phase 1 Step 5 (Toy repo): deterministic `build_toy_repo`, 10 commits on `main`, 13 branches + `expected.json` + graph/ingest tests (`pytest -q` 66 passed, `ruff`, `mypy` clean) | Phase 1 Step 6 (CLI `ingest`) | Built in tmp dir at test time only |
| 2026-12-03 | Phase 1 Step 6 & Phase 1 closing: `prreview ingest` CLI, `__main__.py`, `scripts/make_toy_repo.py`, `README.md` Quick start, `ROADMAP.md` ticked; Phase 1 exit test passing | Phase 2 (Dependency Analyst) | `requirements.lock` unchanged (only editable commit hash differs) |
| 2026-12-03 | Updated `DECISIONS.md`, `ROADMAP.md`, `PROGRESS.md`, `AGENTS.md`, `PROJECT_SPEC.md` with professor answers (hard deadline 2026-12-14, internal deadline 2026-12-13, Verifier + live demo required) | Phase 2 (Dependency Analyst) | Documentation only |