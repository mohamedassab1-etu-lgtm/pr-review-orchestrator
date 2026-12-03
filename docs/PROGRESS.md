# PROGRESS.md — running log (updated by /end-session)

## Current status
- Plan: 2 weeks (14 days), assumed start 2026-12-02, Day 14 = 2026-12-15 (confirm the real deadline). No Docker until the project is finished.
- Day / phase: Day 1 — Phase 1 (Foundations)
- Done: workspace created (AGENTS.md, rules, workflows, specs, dataset script); plan and docs revised to the 2-week, no-Docker version; datasets downloaded and SWE-bench subset manifest (`eval/datasets/swebench_subset.json`) committed; LLM provider configured for local Ollama (`qwen2.5-coder:7b`) in `.env.example`; Phase 1 Steps 1–5 complete (`schemas.py`, `config.py`, `llm.py`, `observability/`, `nodes/ingest.py`, deterministic toy repo generator with 13 branches; 66 unit tests passing).
- Next: Phase 1 Step 6 (`prreview ingest --repo PATH --base SHA --head SHA` CLI).
- Open problems: none.
- Decisions needing approval: none (D3 finalized in `DECISIONS.md` as local Ollama `qwen2.5-coder:7b`; confirm open questions in `DECISIONS.md` with the professor).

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