# FIRST_PROMPT.md — paste this into the Antigravity Agent Manager (Planning mode)

---

You are starting Phase 1 (Days 1–2) of my 2-week project. Before doing anything, read these files in order: `AGENTS.md`,
`DECISIONS.md`, `docs/PROJECT_SPEC.md`, `docs/ROADMAP.md`, `docs/PROGRESS.md`, and the rules in `.agents/rules/`.

**Step 0 — understanding check (no file changes).** In your own words, summarise in at most 15 lines: the system's
purpose, the 3 analysts + synthesizer (+ optional verifier), the 7 design invariants, the 2-week scope (what is in the MVP and
what is deferred), and the Phase 1 exit test. List any contradiction or ambiguity you find between the documents
(for example a leftover mention of Docker or of an 8-week plan in `.agents/rules/` or `.agents/workflows/`). Then stop and
wait for my reply.

After I confirm, work ONLY on **Phase 1 (Foundations)** from `docs/ROADMAP.md`, in this order, one step at a time,
each step with tests, and wait for my approval of the plan before every step that touches more than one file:

1. **Skeleton:** check that `pyproject.toml` installs (`pip install -e ".[dev]"`), create the empty package layout from
   `docs/PROJECT_SPEC.md` section 9 (only files needed now), configure ruff and pytest, create `requirements.lock`.
2. **Contracts:** implement `src/prreview/schemas.py` exactly per spec section 4 (pydantic v2) with tests proving that a
   `Finding` without evidence is rejected, ids are stable, and `FinalReview` validates.
3. **Infrastructure:** `config.py` (budgets, thresholds, model names; loads `.env`), `llm.py` with `call_json`
   (validate, retry once with the error, raise) and a `FakeLLM`, `observability/trace.py` (JSONL trace + `traced()` wrapper
   that catches exceptions), a token/time budget guard. Tests for retry, fallback and budget exceeded.
4. **Ingestion (local mode):** worktrees for base and head, changed files with renames, changed line ranges, file
   filtering (vendor/generated/binary/symlinks/size caps), `PRContext`. Use argument-list subprocess calls with timeouts.
5. **Toy repo generator:** run the `/make-toy-repo` workflow: layered `myapp`, ~10 commits, branches each with ONE
   planted regression (cycle, layer violation, coupling spike, god module, API break, SQL injection, hard-coded secret)
   plus 4 harmless branches, `expected.json`, and a test. (God module and API break branches are kept for the toy repo
   even though their detectors are deferred.)
6. **CLI:** `prreview ingest --repo PATH --base SHA --head SHA` prints a validated `PRContext` as JSON.

Constraints: follow every rule in `.agents/rules/`; never execute code from analysed repositories; **no Docker** (no
Dockerfile, no `docker/` folder, no container commands); do not start the Dependency Analyst, LangGraph, MCP or GitHub
features yet; do not download datasets (I do that myself with `scripts/download_datasets.py`); keep code simple and
commented so I can explain it. We have 14 days in total: if a step looks bigger than planned, tell me and propose a smaller version.

At the end of each step show me what changed, how to run it, the test results, and update `docs/PROGRESS.md`.
Finish the session with `/end-session`.

---