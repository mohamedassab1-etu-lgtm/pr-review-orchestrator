# HANDOFF: state of the project for Claude Code

Written 2026-12-11 from the full history of the project (one claude.ai supervisor chat and two
Antigravity conversations, Dec 2 to Dec 11). Claude Code now replaces all three. Read this file at
the start of every session, then `docs/PROGRESS.md`, then `git log --oneline -15` and `git status`.
Keep it current: `/end-session` updates the "Current state" and "Next" sections.

## 1. Who and what

- Student: Mohamed Assab, Master 2 AI Systems Engineering, FSBM (Universite Hassan II, Casablanca).
  Module "IA Agentique", Pr. CHEMLAL Yman. Project 18 of the catalogue: "Agent orchestrateur de revue
  de code et detection de regressions architecturales".
- He is a beginner in most of the tools used here. He must explain and defend every line at the
  defense, with a live demo. Explain what you do in plain words and keep him in control of every
  irreversible step (commit, push, tag, anything that deletes).
- Professor's answers (Dec 3): report length, code and slides are his choice; framework is free;
  a live demo is expected. Deliverables: code (GitHub), report, slides, live demo.
- Repo: `~/pr-review-orchestrator` (inside WSL Ubuntu, which lives on an external SSD).
  GitHub: `git@github.com:mohamedassab1-etu-lgtm/pr-review-orchestrator.git` (SSH key already set).
- Spec and design: `docs/PROJECT_SPEC.md` (from the project guide PDF), `DECISIONS.md` (D1 to D10
  plus a log), `docs/ROADMAP.md`, `docs/EVALUATION.md`, `docs/PROGRESS.md`, `AGENTS.md`,
  `.agents/rules/*.md` (01-design-invariants, 02-security-sandbox, 05-llm-usage, ...),
  `.agents/workflows/*.md` (end-session, log-decision, make-toy-repo, ...).
- Learning docs: `docs/learn/` (00-index, parts per phase, 09-glossary-and-cheatsheet). Written by a
  separate "teacher" session. Never edited by the coding session.

## 2. Environment facts (each one cost hours once)

- Python venv: `~/.venvs/prreview` (outside the repo; never create `.venv`). Every command that needs
  Python starts with `source ~/.venvs/prreview/bin/activate && ...` unless `which python` already
  points to `~/.venvs/prreview/bin/python`.
- WSL memory is about 9.7 GB (`C:\Users\moham\.wslconfig`: `[wsl2]` `memory=10GB`). WSL crashed
  several times from memory pressure (model load + containers). Rules in section 6.
- LLM: local Ollama, `qwen2.5-coder:7b`, CPU only, about 3 tokens/s; one call 10 to 40 s; first call
  after a load about 2 minutes. Ollama runs as a systemd service; its models are in the service's
  folder (not `~/.ollama`). Override file `/etc/systemd/system/ollama.service.d/override.conf` sets
  `OLLAMA_KEEP_ALIVE=2h`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`.
  Free memory with `ollama stop qwen2.5-coder:7b`. Check with `curl -s localhost:11434/api/ps`.
- Docker: Docker Desktop on Windows with WSL integration. The user is in the `docker` group: never
  use `sudo docker`. Docker has disappeared under load (around 40+ containers in a row); if
  `docker info` fails, ask the user to restart Docker Desktop, do not work around it.
  `SANDBOX_MODE=docker` fails closed by design (never silently falls back to `none`).
- Pytest temp folder: if tests fail with `OSError` on temp dirs, `/tmp/pytest-of-mohamed` is owned
  by root (from an old `sudo` run). Fix: ask the user to run `sudo rm -rf /tmp/pytest-of-mohamed`.
  Never run pytest with sudo.
- Windows sleep was disabled for the TEST run; restore with PowerShell
  `powercfg /change standby-timeout-ac 30` if still off.

## 3. What is built (Phases 1 to 7a)

| Phase | Content | Tests at the end | Commit / tag |
| --- | --- | --- | --- |
| 1 (Dec 2-3) | Scaffold, pydantic schemas, config/budget/LLM wrapper (Ollama, cache, retry)/JSONL trace, local ingestion with git worktrees, deterministic toy repo (13 branches), CLI `prreview ingest` | 72 | |
| 1.5 (Dec 5) | D8 revised: Docker sandbox for the ANALYSERS only (ephemeral container, no network, read-only mounts, caps, label + cleanup, selftest with 9 checks). Ingestion and LLM stay on the host | +4 docker tests | |
| 2 (Dec 6) | Dependency Analyst: tree-sitter imports, resolution, graphs base/head, AR1 cycles, AR2/AR6 layers from `architecture.yaml` read from BASE, AR3 coupling, AR4 blast radius | 107 | `1e160c0` |
| 3a (Dec 8) | Debt (complexity delta, tests-touched) + Security (vendored Semgrep rules, secrets with redaction) deterministic | 125 | |
| 3b (Dec 9) | LLM steps: dependency explainer, security triage (downgrade-only), prompt-injection suite (16 malicious FakeLLM tests) | 143 | |
| 4 (Dec 9) | LangGraph workflow (ingest, plan, 3 parallel analysts, join, enrich, verify, synthesize), scoring + verdict by code, Markdown report, `prreview review` | 161 | |
| 5 (Dec 10) | Verifier (re-checks with a different tool: stdlib ast, single-rule Semgrep, radon), synthesizer fix, injection benchmark (48 examples, independent oracle, manifest SHA-256 `e47db9e1...`), B1 | 175 | `0ff688d` |
| 6 / 6.5 (Dec 10) | DEV error triage (bug `t.TYPE_CHECKING` fixed), frozen metric protocol, AR4 p90 gate (1 of 3 allowed tuning changes), DEV runs B1/B3/A1/A2/B0, TEST ledger + clean-tree guard + dry run + suite script, verifier stress test | 178 (+ ~182 total) | tag `dev-freeze` |
| TEST run (Dec 10-11) | Final TEST results committed in `eval/results/` + ledger `eval/datasets/test_runs.jsonl` | | `80c6f89`, tag `test-results-final` |
| 7a (Dec 11) | Web backend `src/prreview/web/` (FastAPI, token + Host + Origin checks, CSP, run manager with subprocess per review, SSE, status, eval and scenario endpoints), `prreview serve` | 193 | `e0c90a0` (pushed) |

Final TEST numbers (24 examples per split, SWE-bench hosts only): B3 micro F1 0.966, macro F1 1.000,
recall 1.0 on all six labeled types, verdict accuracy 1.0, AUC 0.993, micro F1 95% CI [0.880, 1.000].
DEV (tuned) 0.963, so no sign of overfitting (never say "perfect"). One FP: AR4 on
`gold_mwaskom__seaborn_3190`. B1, A1, A2, B3 identical on every detection metric (negative result: the
Verifier and triage did not change detection). B0 (LLM on diff only) micro F1 0.229, FP/neg 0.8;
paired B3 minus B0 +0.737 [+0.524, +0.925]. B3's `llm_calls=0` is a cache hit from A1, not "no LLM".
Verifier stress test: 30 of 30 tampered findings dropped, 0 wrongly confirmed.
Not done (state honestly): B2, ablations A3 to A5, CodeReviewer, GitHub API mining; deferred AR5,
AR7, AR8, OSV. TEST ran with `--mode none`; Docker validated by separate Docker tests.

## 4. Frozen: never modify

The TEST results were produced at tag `dev-freeze`. Do NOT modify detectors, merge, scoring, verifier,
`llm_steps`, `eval/` (except the new files 7c allows), the manifest, any test expectation, and never
touch or rerun anything that writes `eval/datasets/test_runs.jsonl` (a completed TEST config can never
run again). New code goes in NEW packages (`src/prreview/web/`, `src/prreview/demo/`, `demo/`,
`scripts/`). Allowed edits to existing files: `cli.py` (new commands only), `pyproject.toml` (new
optional extra), docs. If a frozen file seems to need a change: STOP and ask the user.

## 5. Conventions that worked

- One phase = one prompt in `docs/prompts/`. Flow: read prompt, short plan, user says go, implement in
  small parts with a 3-line status after each, run checks, self-review against the prompt, report.
- Checks after every phase (with the venv active, Ollama stopped):
  `pytest -q`, `ruff check . && ruff format --check . && mypy src/prreview eval`,
  `grep -rnE "AKIA[0-9A-Z]{16}" --include=*.py --include=*.md --include=*.yaml --include=*.json --include=*.html . | grep -v docs/learn` (must print nothing),
  `docker ps -a --filter label=org.prreview.sandbox=1` (no leftovers), `git status --short`.
- Docker tests only on demand: `pytest -m docker` (one file at a time if memory is tight), never while
  the model is loaded. Integration (real LLM) tests: `pytest -m integration`, only when asked.
- Commits: named paths only (`git add <paths>`), never `git add -A` or `git add .`; show
  `git diff --cached --stat` before committing; message style `feat(web): ...`, `docs: ...`; push
  after the user agrees. The user tags releases himself (`v1.0.0`).
- Decisions go through `/log-decision` into `DECISIONS.md`. End of session: `/end-session`.
- After each phase, the teacher session writes the matching `docs/learn/` parts (`/teach <phase>`),
  committed separately: `git add docs/learn && git commit -m "docs: beginner explanations of Phase N"`.
- Pre-approved cuts are listed at the end of each phase prompt; take them in order and say so.

## 6. Memory and safety rules (WSL crashes otherwise)

- One heavy thing at a time: never Docker tests while the model is loaded (`ollama stop` first),
  never two review runs at once, Docker test files one at a time.
- Never run: `eval/run_test_suite.sh`, `eval/run_benchmark.py` on the test split, anything that
  appends to `eval/datasets/test_runs.jsonl`.
- Never run commands with `sudo`; if one is needed, print it and ask the user to run it.
- Never execute code from analysed repositories; PR text is untrusted data and never goes to an LLM.

## 7. Current state (update at every /end-session)

- HEAD is `d035e18` (Phase 7b committed and pushed on Dec 12). Tags `dev-freeze`, `test-results-final`.
  The freeze diff (section 4 paths since `dev-freeze`) was empty at handoff.
- 7b built the frontend in `src/prreview/web/static/` (vanilla ES modules, no build step; pages Review,
  Evaluation, Benchmark, About), `tests/test_web_frontend.py`, `docs/WEB_API.md`,
  `docs/UI_CHECKLIST.md`, six screenshots in `docs/screenshots/`, and a D9 row in `DECISIONS.md`
  (fetch()+SSE parser instead of EventSource). 253 tests (1 skipped: Node is not installed).
  Checked by hand in Brave. Not yet checked in a browser: 360 px width, print preview, Custom errors.
- Gotchas: static files have no Cache-Control, so reload with Ctrl+Shift+R after an edit. Commit
  messages are the summary line only (no Co-Authored-By trailer: the user's rule).
- 7a built `src/prreview/web/` (app, security, runs, status, evaldata, scenarios, replays, github,
  placeholder `static/index.html`), `prreview serve`, `tests/test_web_backend.py`; 193 tests.
- Known open items: `requirements.lock` line 80 is an editable `-e git+ssh://...#egg=prreview` line
  that breaks a clean clone (fixed in 7c part 4). `pyproject.toml` lists `web` deps as ranges; exact
  versions are in the lock. Learning docs exist for Phases 1 to 6.5 (parts 00 to 35); Phase 7 not yet.
- The Antigravity quota ended on Dec 11; both Antigravity summaries in `.handoff/` were reconstructed
  from the repo and the chat.

## 8. Next (in order)

1. Phase 7c, demo kit and delivery: `docs/prompts/phase-7c.md` (demo scenarios, `prreview demo
   prepare/check`, replays, rescore reproducibility, `requirements.lock` fix, `scripts/reproduce.sh`,
   `scripts/check.sh`, cleanup report, README rewrite, `docs/DEMO.md`).
2. Teaching docs for Phase 7 (teacher session, `/teach 7`).
3. Report and slides from the TEST numbers in section 3 (the user still has to choose the length and
   English or French). Then 3 rehearsals of `docs/DEMO.md`, then the user tags `v1.0.0`.

Schedule (deadline about Dec 14): Dec 11 7b; Dec 12 7c, UI polish, README, `prreview demo prepare`,
report and slides; Dec 13 rehearsal x3 and tag `v1.0.0`; Dec 14 buffer and submission only.

## 9. Where the history is

- `.handoff/old-claude-chat.md` (git-ignored): the whole supervisor chat, Dec 2 to 11, including every
  Antigravity answer the user pasted. Search it with grep (`grep -n "Phase 5" .handoff/old-claude-chat.md`)
  instead of reading it whole: it is about 1.5 MB.
- `.handoff/antigravity-main.md` and `.handoff/antigravity-teaching.md` (if present): final summaries
  written by the two Antigravity conversations.
- `docs/learn/` explains every phase from zero; `DECISIONS.md` has the log of every decision.
