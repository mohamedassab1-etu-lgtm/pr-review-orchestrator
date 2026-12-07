# PROGRESS.md — running log (updated by /end-session)

## Current status
- Plan: 2 weeks, start 2026-12-02, internal deadline 2026-12-13, **hard deadline 2026-12-14** (buffer only on Dec 14). Docker is used ONLY as an ephemeral sandbox for PR analysers (`SANDBOX_MODE=docker`, decision D8).
- Day / phase: Day 5 (Dec 6) — Phase 2 complete; ready for Phase 3 (Debt + Security deterministic)
- Done: Phase 1 & 1.5 complete; Phase 2 complete (`src/prreview/agents/dependency/`: `parse.py`, `resolve.py`, `metrics.py`, `layers.py`, `agent.py`; registered in `sandbox_entry.py`; `prreview deps` CLI; Dockerfile layer-cache & `_remove_container` race fixed; 107 unit + 5 Docker tests passing including all 13 toy branches; SWE-bench degraded-mode smoke check on 2 triples).
- Next: Phase 3 — Debt Detector (deterministic only) + Security Reviewer (vendored Semgrep double-scan + secrets), Dec 7.
- Open problems: `AR4_blast_radius` flagged 2 of 2 SWE-bench gold PRs despite zero edge changes (`mwaskom__seaborn-2848` medium, ratio 0.39; `pallets__flask-5063` high, ratio 0.82). AR4 severity policy and category weights are deferred to DEV tuning on Dec 10–11 and must NEVER be tuned on SWE-bench.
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
| 2026-12-05 | D8 revised (ephemeral Docker analyser sandbox); re-dated roadmap Dec 5–14 (cut #1 Debt LLM; minimal deterministic 10-triple SWE-bench check kept); implemented Phase 1.5 (`Dockerfile.sandbox`, `sandbox.py`, `sandbox_entry.py`, CLI, tests) | Phase 2 (Dependency Analyst) | `python:3.14.4-slim` pinned by sha256 digest |
| 2026-12-06 | Phase 2 complete (`parse.py`, `resolve.py`, `metrics.py`, `layers.py`, `agent.py`, `prreview deps`, 107 unit + 5 Docker tests passing); fixed Dockerfile cache order & `_remove_container` race; SWE-bench 2-triple smoke check | Phase 3 (Debt + Security deterministic) | 13/13 toy branches exact in-process & in Docker |