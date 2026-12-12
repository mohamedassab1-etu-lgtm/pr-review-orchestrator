# ROADMAP.md — 2-week plan (hard deadline 2026-12-14) with exit tests

Order matters more than dates: **deterministic core first, LLM second, evaluation early, extras last.**
Start: **2026-12-02 = Day 1**. Re-dated on **2026-12-05** to fit Phase 1.5 (analyser sandbox). **Internal deadline: 2026-12-13. Hard submission deadline: 2026-12-14** (buffer only on Dec 14). Check boxes as items are completed (the agent updates this file and `docs/PROGRESS.md`).

**Docker scope (decision D8):** Docker is used ONLY as an ephemeral sandbox for the analysers that read PR code (`SANDBOX_MODE=docker`, default). Ingestion, LangGraph, Ollama/LLM calls, Verifier, Synthesizer, and pure-logic tests stay on the host. `SANDBOX_MODE=none` remains an explicit fallback.

## What was cut to fit the deadline
Kept (MVP): ingestion, ephemeral Docker analyser sandbox, Dependency Analyst (AR1, AR2, AR3, AR4, AR6), Debt Detector (deterministic complexity delta + tests-touched), Security Reviewer (Semgrep double-scan + secrets + triage), rule-based router, **Verifier** (reflection with external evidence, max 1 loop), synthesizer with code-computed score and verdict, injection benchmark (AR1, AR2/AR6, AR3, SEC + negative controls), baselines B0, B1, B3, ablations **A2 and A1**, and live demo (`SANDBOX_MODE=docker`).
Cut from the cut-list on Dec 5 to accommodate Phase 1.5 and finish Phase 2 by Dec 6:
1. **Cut #1:** LLM step of the Debt agent (Debt Detector stays purely deterministic).
2. **Cut #2 (partial):** LLM steps of the SWE-bench check (the deterministic-only 10-triple sandboxed check is kept on Dec 12).
3. **Cut #3 (Phase 3a selftest `rules_ok`):** Removed `semgrep --validate --config /app/rules` from `run_selftest_handler` because `semgrep --validate` timed out at 30s inside the `--network none --read-only` sandbox (while `semgrep scan --config /app/rules` executes offline in ~0.3s and Docker `security` integration tests verify `/app/rules` end-to-end).
4. **Cut #4 (Phase 3a Docker test subset, pre-approved cut c):** Reduced `test_docker_debt_and_security_4_toy_branches` from 13 branches to 4 representative branches (`regress/sec-sql-injection`, `regress/sec-secret`, `regress/ar5-god-module`, `harmless/reformat`) to keep `pytest -m docker` well under ~90s on WSL2 Docker Desktop (dependency 13-branch Docker test and all 13-branch in-process tests for debt & security remain full).
Deferred (listed as future work in the report): Debt LLM step, SWE-bench LLM steps, AR5, AR7, AR8 detectors, hotspots, duplication, OSV, LLM router, ablations A3–A5, baseline B2, natural-PR mining, CodeReviewer study, MCP, GitHub bot, JS/TS.

## Phase 1 — Foundations (Dec 2–3 — Done)
- [x] DECISIONS.md reviewed; open questions sent to the professor (format, deadline, framework, demo, provider limits)
- [x] LLM provider chosen (D3): small + large model, or a local model
- [x] Repo skeleton: `pyproject.toml`, src layout, ruff, pytest, `.env.example`, `requirements.lock`
- [x] `schemas.py` (spec section 4), `config.py`, `llm.py` with `call_json` + `FakeLLM`, `observability/trace.py`, budget guard
- [x] Local-mode ingestion: worktrees, changed files with renames, changed line ranges, file filtering
- [x] Toy repo generator (`/make-toy-repo`): layered `myapp`, ~10 commits, branches with one planted regression each + 4 harmless
- [x] `prreview ingest --repo PATH --base SHA --head SHA` prints a valid `PRContext`
- [x] Datasets: SWE-bench lite + subset manifest + 2–3 repos (docs/DATASETS.md); skip CodeReviewer for now
**Exit test:** `ingest` works on every toy branch; unit tests pass; `PRContext` validates.

## Phase 1.5 — Analyser Sandbox (Dec 5 — Done)
- [x] `docker/Dockerfile.sandbox` + `docker/requirements.sandbox.txt` + `.dockerignore` (non-root uid `10001`, hash label)
- [x] `src/prreview/sandbox.py` + `src/prreview/sandbox_entry.py` (`--network none`, `--read-only`, `--mount readonly`, `--pull=never`, output caps 5 MB / 256 KB, `docker rm -f` cleanup, `SANDBOX_MODE=docker|none`, `signal.alarm`)
- [x] `prreview sandbox build`, `prreview sandbox selftest`, `prreview sandbox cleanup`
- [x] Unit tests (no Docker) + `@pytest.mark.docker` integration tests (selftest isolation + forced timeout cleanup)
**Exit test:** image builds cleanly, `prreview sandbox selftest` passes all isolation assertions, and unit + `@pytest.mark.docker` tests pass.

## Phase 2 — Dependency Analyst (Dec 5–6 — Done)
- [x] tree-sitter import extraction (typing-only and lazy tagging), module index, resolution, stdlib/third-party classification
- [x] Graph build for base and head; delta (added/removed edges, new cycles with witness path), instability, blast radius
- [x] `architecture.yaml` loader, layer/forbidden checker (new-in-head only), AR3/AR4 thresholds
- [x] Unit tests on toy repos + direction test (`ancestors` = dependents)
- [x] Cross-checked with 13-branch toy repo exit test (in-process + Docker sandbox) and `prreview deps` CLI
**Exit test:** 100 % of planted AR1 and AR2/AR6 regressions found on toy repos, 0 on clean branches.

## Phase 3 — Debt + Security, deterministic then LLM (Dec 7)
- [x] Debt (deterministic only; cut #1): function metrics before/after (lizard in-memory + tree-sitter `Class::method` qualification), repository-relative threshold (`p90`/`p95` + fallback), tests-touched (`DEBT_untested`), `prreview debt` CLI
- [x] Security (deterministic): 8 vendored Semgrep rules in `rules/python_security.yaml`, double-scan + fingerprint diff inside sandbox (`--no-git-ignore`, `errors`/`paths.skipped` parsed), disk snippet hashing, added-lines secret scan (line multiset + redaction), `prreview security` CLI
- [x] LLM explainer for dependency findings, LLM triage for security (closed schemas, FakeLLM tests),
      mini prompt-injection test suite (16 hostile payloads)
**Exit test:** each analyst runs standalone on every toy branch (in-process 13/13 exact; Docker subset 4/4 identical to host): planted vulnerabilities found, clean branches quiet.

## Phase 3b — LLM steps & prompt-injection suite (Dec 8 night – Dec 9 morning — Done)
- [x] Host-only `src/prreview/llm_steps/` (`prompts.py`, `sanitize.py`, `explain.py`, `triage.py`, deterministic `template_explanation`, strict `extra="forbid"` Pydantic schemas, `BudgetGuard` & `LLMCache` support, max 8 LLM calls/PR)
- [x] `explain_dependency_findings` (`MAX_EXPLAIN=8`, text-only, id validation, fallback to template, PR title/desc excluded) & `triage_security_findings` (`MAX_TRIAGE=3`, `SEC_sast` only, downgrade-only `false_positive -> info`, `redact_secrets`, host-side `safe_resolve_in_worktree` window)
- [x] CLI host-side flags `prreview deps --explain` and `prreview security --triage`
- [x] `tests/test_prompt_injection.py` (16 hostile strings x 4 vectors against malicious `FakeLLM` + real Ollama integration check on `regress/ar1-cycle` & `regress/sec-sql-injection`)
**Exit test:** deterministic fallback & malicious-FakeLLM injection defenses pass; real Ollama integration check runs on host with valid outputs.

## Phase 4 — Orchestration, Scoring & Report (Dec 9 — Done)
- [x] LangGraph assembly (`src/prreview/graph.py`: `ingest -> plan -> 3 parallel analysts -> join -> enrich -> verify -> synthesize`), `run_review(repo, base, head, options)`, rule-based router (`plan`), `SANDBOX_MAX_PARALLEL`, `join` notices, `enrich` shared budget/cache, placeholder `verify`
- [x] Merge (`dedupe` + root-edge `cluster`), `scoring.py` (`AR6_bypass`/`SEC_sast` high -> `request_changes`, `AR4` high excluded), `synthesizer.py` (ID/link/sentence guard + template fallback), `render.py` Markdown report, CLI `prreview review`, `final.json` + `report.md` + `trace.jsonl`, failure-policy tests (tool crash, DockerUnavailable, invalid LLM JSON, budget exceeded, oversized PR, clean zero-token PR)
**Exit test:** one command gives the full review on a toy branch in <= ~1 minute (`7.5s–15.9s` in Docker); killing a tool gives a partial report.

## Phase 5 — Verifier, Benchmark & Tuning (Dec 10–11 — Done; TEST queued)
- [x] Dec 10 (Phase 5a): Deterministic sandbox **Verifier** (`ast` edges, single-rule Semgrep, `radon` complexity; code-owned `confirmed`/`inconclusive`/`contradicted` policy; `ReviewOptions.verify=True`, `--verify`/`--no-verify`), triage/template fixes, synthesizer diagnosis
- [x] Dec 10 (Phase 5b–5c): `eval/make_injections.py` + `eval/oracle.py` (48 examples, 24/24 DEV/TEST, 40% `SEC_sast` circularity control) + `eval/run_benchmark.py`, `eval/metrics.py`, `eval/report.py`, baseline B1 on DEV
- [x] Dec 11 (Phase 6 DEV): 6a error triage, 6b oracle check (skipped: 0 oracle bugs; fixed `if t.TYPE_CHECKING:` detector bug in `parse.py`), 6c Final Metric Protocol in `docs/EVALUATION.md`, 6d DEV tuning (repo-relative `>= p90(base)` AR4 gate; `FP/neg 0.500 -> 0.000`, `Micro F1 0.595 -> 0.963`), DEV configs B1/B3/A1/A2/B0, and `eval/run_test_suite.sh` + clean-tree TEST guard
- [x] Dec 11 (Phase 6.5 Hardening): Ledger crash-resume (`started`/`completed` + commit/manifest/config match), artifact-scoped clean-tree guard, `eval/run_test_suite.sh --dry-run` + 3 GB RAM guard + `test_suite.log`, `eval/stress_verifier.py` grounding stress test (`30/30` tampered findings contradicted/dropped, `0` wrongly confirmed vs `30/30` kept by A1), `report.py --final` DEV-vs-TEST table
**Exit test:** Verifier + benchmark + DEV tuning + Verifier stress test + hardened TEST suite script green; all tests pass.

## Phase 6 — Final evaluation (Dec 11 — Done)
- [x] Run TEST suite (`git tag dev-freeze && ./eval/run_test_suite.sh` -> B1, A2, A1, B3, B0 -> `eval/report.py --final` -> tag `test-results-final` at `80c6f89`), collect final comparison tables with bootstrap CIs and paired comparisons
- [ ] Deterministic SWE-bench check (up to 10 triples from `data/swe-bench/triples.json`, or down to the 2 triples already done; FP rate counts ONLY severity >= medium, `DEBT_untested` reported separately), README one-command reproduce
**Exit test:** all tables generated by one script; written error analysis.

## Phase 7 — Local Demo Web UI, Report & Submission (Dec 11–14)
- [x] **Phase 7a (backend):** `prreview serve` FastAPI + uvicorn single-user server (`src/prreview/web/`), CLI-subprocess `RunManager` with SSE progress, localhost/token/Host/Origin/CSP security hardening, `/api/status`, `/api/scenarios`, `/api/eval/*`, `/api/replays/*`, unit + E2E tests
- [x] **Phase 7b (frontend):** local web dashboard static assets (`index.html`, JS, CSS), committed `d035e18`
- [x] **Phase 7c (demo kit & delivery):** 7 demo scenarios, `prreview demo prepare/check`, 10 replays (`demo/replays/`), `eval/rescore.py` exact re-scoring, `requirements.lock` fix + `scripts/reproduce.sh`, `scripts/check.sh`, README rewrite, `docs/DEMO.md`
- [ ] Dec 13 (internal deadline): Report (limitations stated honestly: Python only, synthetic injections, deferred items, host-only ingestion/LLM with sandboxed analysers), slides, live-demo rehearsal (`SANDBOX_MODE=docker`, warm Ollama, pre-filled LLM cache), release tag.
      **Demo-readiness checklist:**
      - [ ] Toy repo verified on clean branch, cycle branch (`regress/ar1-cycle`), and SQL injection branch (`regress/sec-sql-injection`) with `SANDBOX_MODE=docker`
      - [x] `prreview sandbox selftest` passes and sandbox image is built (Dec 12, 9/9 checks)
      - [x] `OLLAMA_KEEP_ALIVE` set (model kept warm in memory)
      - [x] LLM cache pre-filled for demo branches (`prreview demo prepare`)
      - [ ] Fallback screen recording ready
- [ ] Dec 14 (hard submission deadline): buffer only.
**Exit test:** a clean clone reproduces the main table; defense rehearsed.

## If you fall behind further (remaining cut order)
1. ~~LLM step of the Debt agent~~ *(already cut on Dec 5)* · ~~Selftest `rules_ok` check~~ *(cut Dec 8)* · ~~Docker debt/security 13->4 branches~~ *(cut Dec 8)*
2. A1 (Verifier ablation, if time forces)
3. SWE-bench check (down to the 2 triples already done)
4. AR3 from the benchmark
Never cut: the benchmark, the results table, the report, the live demo.

## After Dec 14 (only if everything above is done)
Debt LLM step · SWE-bench LLM steps · AR5/AR7/AR8 · hotspots and duplication · OSV · ablations A3–A5 and baseline B2 · natural PRs from the GitHub API · CodeReviewer taxonomy (50–200 comments) · MCP servers · GitHub bot with HITL · JS/TS.
