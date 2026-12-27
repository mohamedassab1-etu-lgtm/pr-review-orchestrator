# AGENTS.md — PR Review Orchestrator (always-on project context)

You are helping a Master 2 student (Mohamed Assab, FSBM Casablanca) build a project for the module
**AI Agentique** (Pr. Chemlal): an agent orchestrator that reviews a pull request and detects
**architectural regressions**. The student must be able to explain and defend every line, so prefer
simple, explicit, well-commented code over clever code. Reply in English. Comments and docstrings in English.

## Schedule and hard constraints (read this first)
- **The project has only 2 weeks**, start 2026-12-02, **hard deadline 2026-12-14, internal deadline 2026-12-13**. The plan is in `docs/ROADMAP.md`. Respect its scope:
  items marked deferred are NOT to be built. When in doubt, choose the smaller scope and finish the evaluation and report.
- **Docker scope (D8):** Docker is used **only for the analysers' sandbox**; nothing else runs in containers
  (not the orchestrator app, not Ollama, not git ingestion, and not pure-logic tests). `SANDBOX_MODE=docker` is the
  default; `SANDBOX_MODE=none` is the explicit dev fallback (host-side process safeguards from `docs/PROJECT_SPEC.md` section 13).

## Read first (in this order) at the start of every session
1. `DECISIONS.md` — frozen decisions D1–D10 and 7 design invariants. Source of truth.
2. `docs/PROGRESS.md` — what is done, what is next, open problems.
3. `docs/ROADMAP.md` — 2-week plan; find the current day/phase and its exit test.
4. `docs/PROJECT_SPEC.md` — taxonomy AR1–AR8, agents, schemas, workflow, scoring, repo layout (section 9).
Read `docs/EVALUATION.md` and `docs/DATASETS.md` only when working on evaluation or data.
Rules in `.agents/rules/` load automatically. Slash workflows live in `.agents/workflows/`.

## The system in one paragraph
Input: a repo + base SHA + head SHA. Three analysts run in parallel: **Dependency Analyst** (module import
graph base vs head: cycles, layer violations, coupling, blast radius), **Technical-Debt Detector**
(complexity delta, tests touched), **Security Reviewer** (Semgrep baseline + secrets + LLM triage). Then
**Synthesizer** (after the required **Verifier**) -> `FinalReview` (JSON + Markdown) with a verdict
and an impact score 0–100 computed by code. Orchestration: LangGraph, a fixed graph written by us
(low autonomy; since 2026-12-27 LLM agents work inside it by default, see `src/prreview/agentic/` and the decision log): ingest -> plan -> 3 parallel analysts -> join -> verify -> synthesize.
Deferred (not in the 2-week scope): AR5/AR7/AR8, hotspots, duplication, OSV, API diff.

## Non-negotiable invariants (details: `.agents/rules/01-design-invariants.md`)
1. Deterministic first, LLM second: anything measurable is computed by code.
2. Every `Finding` has machine-checkable evidence (`evidence` min_length=1). The Synthesizer cannot add findings.
3. Judge a PR on its delta (base vs head), never on pre-existing debt.
4. Verdict and impact score are computed by code, never by the LLM.
5. Everything bounded: tokens, files, tool turns, loops (max 1), timeouts.
6. A failing analyst yields a partial report, not a crash.
7. Typed contracts (pydantic v2) at every boundary.

## Scope
- MVP language: **Python only**; other languages are skipped with a visible notice.
- Tools are plain Python functions. **No MCP until the pipeline and the evaluation work** (stretch, only after the
  Day 14 deliverables).
- **Never build the GitHub bot before the evaluation exists.**
- Non-goals: auto-fixing code, running the analysed PR's tests, proving correctness, supporting every language.

## How to work with me
- Small steps. For each task: state the goal, propose a short plan, WAIT for my approval on anything larger
  than one file, then implement, add/adjust tests, run tests, show me a summary of the diff.
- Never install, import or execute code from analysed repositories (see `02-security-sandbox.md`). Analysers run inside
  the ephemeral Docker sandbox (`SANDBOX_MODE=docker`) or with process-level safeguards (`SANDBOX_MODE=none`):
  argument-list subprocesses, timeouts, minimal environment, path checks, read-only use of worktrees.
- Dependencies: install from `pyproject.toml`; after installing, record exact versions in `requirements.lock`
  (`pip freeze`). Do not add a dependency without telling me why.
- If a library API differs from the skeletons in `docs/PROJECT_SPEC.md`, trust the installed version's
  documentation and tell me what differed.
- If a decision in `DECISIONS.md` must change, do NOT change it silently: propose it, and after my approval use
  `/log-decision`.
- At the end of each work session run `/end-session` (updates `docs/PROGRESS.md`).
- If requirements are ambiguous, ask one precise question instead of guessing.
- If we are behind schedule, tell me and propose which item to cut using the "cut in this order" list in the roadmap.

## Commands
- Setup: the venv already exists at `~/.venvs/prreview` (outside the project, never create a `.venv` in the project).
  Activate it with `source ~/.venvs/prreview/bin/activate`, then `pip install -e ".[dev,data,security]"`.
- Tests: `pytest -q`
- Lint/format: `ruff check . && ruff format .`
- CLI (from Day 1): `prreview ingest --repo PATH --base SHA --head SHA`
- Datasets: `python scripts/download_datasets.py --help`  (see `docs/DATASETS.md`)
- Semgrep runs inside the analyser Docker container (or natively in WSL2 when `SANDBOX_MODE=none`). If Semgrep is
  unavailable, the Security agent returns a partial report (secret scan only). Docker is used only for the analysers'
  sandbox; nothing else runs in containers.