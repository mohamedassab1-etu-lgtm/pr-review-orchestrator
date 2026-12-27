# DECISIONS.md

**Project:** Agent orchestrator for code review and detection of architectural regressions
**Module:** AI Agentique, Master 2 AI Systems Engineering, FSBM (Pr. Chemlal)
**Date:** 2026-11-27 (revised 2026-12-02: 2-week plan; 2026-12-05: Docker restored for the analysers only)
**Status:** Final (2026-12-12). The summary table below is the original baseline; the decision log at the bottom
records every later change and wins where they differ (notably D8: Docker sandbox for the analysers only; D3: one
local model; D9: local web UI; D10: Verifier and live demo in scope). No decision is open.

---

## Summary

| # | Decision | Choice |
|---|----------|--------|
| 1 | Target language | Python only (MVP); JavaScript/TypeScript = stretch |
| 2 | Agent framework | LangGraph (confirmed by professor: no framework imposed). Since 2026-12-27: semi-autonomous agents by default, fixed pipeline as fallback (see the log) |
| 3 | LLM provider(s) | Since 2026-12-27: Gemini API (`gemini-3.5-flash-lite`) first, local Ollama (`qwen2.5-coder:7b`, CPU) as automatic fallback. All evaluation results were produced with the local model only (see D3) |
| 4 | Tool exposure | Plain Python functions first; MCP servers as an upgrade |
| 5 | Definition of "architectural regression" | Closed taxonomy AR1 to AR8 (see D5); AR1, AR2, AR3, AR4, AR6 implemented in the 2-week scope |
| 6 | Architecture rules | `architecture.yaml` per analysed repo (layers, forbidden edges, thresholds) |
| 7 | Ground truth for evaluation | Mutation injection into real PRs; small manually annotated natural set only if time remains |
| 8 | Where analysis runs | Ephemeral Docker container for analysers only (`--network none`, read-only, non-root uid `10001`); host handles ingestion and LLM/GitHub/OSV calls (`SANDBOX_MODE=docker\|none`) |
| 9 | Delivery surface | CLI + JSON/Markdown report + local single-user FastAPI web UI (`prreview serve`); GitHub comment remains deferred |
| 10 | Scope of "done" | 2-week MVP (hard deadline 2026-12-14) = 3 sandboxed analysts + Verifier + synthesizer + injection benchmark (B0, B1, B3, A2, A1) + live demo |

---

## D1. Target language(s)

- **Choice:** Python only for the MVP.
- **Alternatives:** Python + JS/TS; Java.
- **Rationale:** SWE-bench is Python-only; tree-sitter, Semgrep, radon/lizard and import-linter all support Python well; one language keeps import resolution tractable.
- **Consequences:** Repos in other languages are skipped with a visible notice. Language adapters stay behind an interface so JS/TS can be added later.
- **Revisit if:** The MVP, evaluation and report are finished before Day 14 and time remains.

## D2. Agent framework

- **Choice (confirmed):** LangGraph.
- **Alternatives:** CrewAI, AutoGen (both listed in the catalogue).
- **Rationale:** The course imposes no framework (Ch.1–2 name none; Ch.3 `aisuite` is only a provider abstraction; Ch.4 covers the MCP SDK; Ch.5 cites AutoGen/ChatDev only as examples); the catalogue header lists LangGraph/CrewAI/AutoGen and project 18 names no framework. LangGraph's explicit state graph, reducers for parallel branches, and conditional edges match the course's supervisor topology and bounded loops, and are easy to explain at the defense.
- **Consequences:** Pin the version; copy patterns only from the documentation of that version.
- **Revisit if:** Locked for the MVP (professor confirmed no specific framework is imposed).

## D3. LLM provider(s)

- **Choice:** Model routing interface (`LLM_MODEL_SMALL` and `LLM_MODEL_LARGE` kept in `config.py` / `.env.example` so roles stay swappable), using one local model for both roles in the MVP. All calls go through one wrapper (`llm.py`) with token accounting and JSON validation.
- **Provider (revised 2026-12-27):** `LLM_PROVIDER=gemini` sends every review call to `gemini-3.5-flash-lite` (API key in `.env` only). Any failure (rate limit, network, wrong key, server error, timeout, bad format) switches the rest of that review to the local model; the next review tries Gemini again. The report names the model that answered (`LLM used:` / `LLM fallback:` notices); the user does not choose it. If Ollama is off when it is needed, the review starts `ollama serve` itself (as the current user, no `sudo`) and stops it at the end. Code: `src/prreview/llm_providers/`.
- **Consequence of the revision:** redacted code windows (20-40 lines) and finding facts leave the machine when Gemini is used; `LLM_PROVIDER=ollama` keeps everything local. `eval/` never uses Gemini: the DEV/TEST results remain Qwen results.
- **Provider until 2026-12-27 (still used by `eval/`, and the fallback):** Runtime LLM is local Ollama (`qwen2.5-coder:7b`, CPU), the same model for small and large roles; no API key (`LLM_BASE_URL=http://localhost:11434`, `LLM_NUM_CTX=4096`). The professor accepts a local Ollama model.
- **Rationale:** Zero API cost or rate limits during evaluation runs on a CPU-only laptop; keeping both model settings preserves model routing if a larger remote model is added later.
- **Consequences:** Temperature 0 for extraction and triage; model versions pinned in the run config; LLM outputs cached by hash of `(prompt, model, params)`.
- **Revisit if:** Budget or hardware permits a separate larger synthesis model.

## D4. How tools are exposed

- **Choice:** Plain Python functions first. Wrap them in MCP servers (`graph-analysis`, `semgrep-scan`, `github-pr`) only once the pipeline works.
- **Rationale:** MCP standardises plumbing but does not change what the pipeline does (Ch.4). Starting with it adds risk and no new capability.
- **Consequences:** Tool functions have typed signatures and good docstrings from day 1 so wrapping them later is mechanical. Few coarse tools, not many micro-tools (Ch.3 and Ch.5).
- **Revisit if:** Time remains after the evaluation and the report are done.

## D5. Definition of "architectural regression"

- **Choice:** A closed taxonomy, each type with a deterministic signal:

| ID | Type | Deterministic signal |
|----|------|----------------------|
| AR1 | New dependency cycle | New strongly connected component / witness cycle in head graph |
| AR2 | Layer violation | Edge matching a forbidden or upward rule in `architecture.yaml` |
| AR3 | Coupling increase / hub | Delta of fan-in, fan-out, instability beyond thresholds |
| AR4 | Blast-radius explosion | Transitive dependents of changed modules above ratio threshold |
| AR5 | God module | Size, complexity and import-domain signals, then LLM judgment |
| AR6 | Cross-boundary shortcut | Layer-skipping edge |
| AR7 | Public API break | Signature diff of public symbols with existing dependents |
| AR8 | New infrastructure dependency | Manifest diff and import classification |

- **Rule:** A type is in scope only if its detection signal can be written without asking an LLM. The LLM interprets, filters and explains.
- **2-week scope:** AR1, AR2, AR3, AR4, AR6 are implemented. AR5, AR7, AR8 stay in the taxonomy but are deferred and reported as future work.
- **Revisit if:** A type proves undetectable in practice; drop it and say so in the report.

## D6. Architecture rules of a target repo

- **Choice:** One `architecture.yaml` per analysed repo: `source_roots`, ordered `layers`, `forbidden` edges, `thresholds`.
- **Degraded mode:** Without a config, only cycles, coupling deltas and blast radius are reported. An LLM-inferred config may be proposed but is marked "inferred" and needs human confirmation.
- **Consequences:** Ship one example config per toy repo and per evaluation repo. Ablation A5 (deferred) would measure the loss without config.

## D7. Ground truth for evaluation

- **Choice:** Labels by construction. AST-aware mutation scripts inject known regressions (AR1, AR2/AR6, AR3, SEC in the 2-week scope) into the head of real PRs or toy repos; neutral mutations and unmodified PRs serve as negative controls.
- **Supplements (only if time remains):** about 30 natural PRs mined from the GitHub API and annotated by hand (second annotator, Cohen's kappa); import-linter as an independent oracle for cycles and layers; CodeReviewer for taxonomy mining and the review-quality rubric.
- **Splits:** 50 % development (tune thresholds, prompts, weights), 50 % test (frozen, reported once per configuration).
- **Rationale:** None of SWE-bench, CodeReviewer or the GitHub API labels architectural regressions. Using my own detectors to create labels would be circular.
- **Known limit:** Synthetic injections; stated as a threat to validity.

## D8. Where analysis runs

- **Choice (revised 2026-12-05):** Analysers that read PR code run inside an ephemeral Docker container (`--network none`, `--read-only`, `--tmpfs /tmp:rw,size=256m,noexec,nosuid`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--cpus 2`, `--memory 2g`, `--memory-swap 2g`, `--pids-limit 256`, `--user 10001:10001`, `--pull=never`, read-only `--mount`s, minimal env with no secrets). Everything else stays on the host: git worktree ingestion (with hardened flags), Ollama/LLM calls, LangGraph orchestration, Verifier, Synthesizer, and any future GitHub/OSV calls (`SANDBOX_MODE=docker` default; `SANDBOX_MODE=none` is an explicit fallback with host-side safeguards and visible warning, never silent).
- **Host-side & container rules:**
  - Never install, import or run the analysed repository's code. Only parse it (tree-sitter, lizard/radon) and run Semgrep.
  - Subprocesses use argument lists (never `shell=True`), timeouts, and a minimal environment (no API keys passed to git or containers).
  - Worktrees are mounted read-only (`readonly` bind mount under `PRREVIEW_WORKDIR`); paths are validated inside `PRREVIEW_WORKDIR`; stdout/stderr caps (5 MB / 256 KB) and Pydantic validation protect the host against hostile container output.
  - Semgrep runs inside the container with `--metrics=off`, `--disable-version-check`, vendored local rules, and double-scan + fingerprint-diff (no `.git` inside the container).
- **Rationale:** Analysed code and PR text are untrusted (Ch.3: four attack vectors, `rm *.py` incident, indirect prompt injection). Keeping Docker scoped strictly to the analyser step gives strong kernel-level isolation (no network, read-only root, non-root uid `10001`, resource limits) while keeping git worktrees, Ollama, and unit tests fast on the host.
- **Consequences:** Docker must be available in Ubuntu for `SANDBOX_MODE=docker`; `SANDBOX_MODE=none` preserves host-process execution as an explicit dev fallback.
- **Revisit if:** Docker becomes unavailable on the demo machine (explicitly set `SANDBOX_MODE=none`).

## D9. Delivery surface

- **Choice:** CLI producing a `FinalReview` JSON and a Markdown report, plus a local single-user web UI (`prreview serve`, FastAPI + uvicorn, Phase 7) for the live demo. Posting a GitHub review comment (`POST /repos/{owner}/{repo}/pulls/{n}/reviews`) stays deferred behind human approval (HITL).
- **Web UI security & execution model (2026-12-11):**
  - Local single-user tool bound strictly to `127.0.0.1` (non-loopback refused unless `--unsafe-bind`).
  - Per-launch random token required via `X-Prreview-Token` (constant-time compare) on every `/api/*` request; DNS-rebinding `Host` check (`127.0.0.1:<port>` / `localhost:<port>`), CSRF `Origin` check on `POST`, strict CSP (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`), `nosniff`, `no-referrer`, and `Cache-Control: no-store` on `/api/*`.
  - One review at a time running as an isolated CLI subprocess (`python -m prreview review ...`) without a shell or the UI token in child env, queue limit + `>= 3 GB` RAM check before LLM/Docker runs, process-group kill on cancel/timeout, capped stdout/stderr/body, validated hex run IDs / static paths / repo roots / SHAs, and zero secrets in responses.
- **Rationale:** Subprocess execution reuses the exact tested CLI path so a crash, timeout, or cancellation cannot bring down the UI server, while single-user localhost hardening mitigates local privilege escalation, DNS rebinding, CSRF, and untrusted-repo XSS.

## D10. Scope of "done"

- **MVP (must, hard deadline 2026-12-14):** CLI on local repos with two SHAs; ephemeral Docker analyser sandbox (`SANDBOX_MODE=docker`); Dependency Analyst (AR1, AR2, AR3, AR4, AR6), Technical-Debt Detector (complexity delta, tests-touched; deterministic only per cut #1), Security Reviewer (Semgrep baseline, secrets) in parallel; rule-based router; **Verifier** (reflection with external evidence, max 1 loop); Synthesizer with formula-based score and verdict; evidence mandatory on every finding; budgets and timeouts; injection benchmark (AR1, AR2/AR6, AR3, SEC + controls, about 60 to 80 examples, dev/test split) with baselines B0, B1, B3 and ablations **A2 and A1**; bootstrap CIs; traces; cost and latency report; README that reproduces the main table; report and **live demo** in front of the professor.
- **Target (should, if time remains):** Minimal deterministic SWE-bench check on 10 triples (no LLM; cut #2 if schedule is tight).
- **Stretch (could, after deliverables):** Debt LLM step, SWE-bench LLM steps, AR5/AR7/AR8, hotspots, duplication, OSV, ablations A3 to A5, baseline B2, natural PRs, CodeReviewer taxonomy, MCP servers, GitHub bot with HITL, JS/TS, incremental cache, dashboard.
- **Non-goals:** automatic code fixing; running the PR's tests; proving correctness; supporting every language; replacing human reviewers.

---

## Design invariants (not up for debate without a logged change)

1. Deterministic first, LLM second: anything measurable is computed by code.
2. Every finding carries machine-checkable evidence; the synthesizer cannot add findings.
3. Judge a PR on its delta (base vs head), not on pre-existing debt.
4. Verdict and impact score are computed by code, never by the LLM.
   *Since 2026-12-27, in agent mode:* agents may judge and propose; code still computes every number, confirms
   every new finding and limits every change (rules 1, 2 and 4 keep their original meaning in "default rules" mode).
5. Everything is bounded: tokens, files, tool turns, loops (at most 1), timeouts.
6. A failing analyst yields a partial report, not a crash.
7. Typed contracts (pydantic) at every boundary.

## Open questions to confirm with the professor

- [x] Submission format (report length, code, slides) and deadline — **Answered:** format and length free; hard deadline **2026-12-14**
- [x] Is a specific framework mandatory (LangGraph / CrewAI / AutoGen)? — **Answered:** no framework imposed; LangGraph kept
- [x] Is a live demo expected? — **Answered:** yes, live demo in front of the professor required
- [x] Any restriction on LLM provider or use of external APIs? — **Answered:** local Ollama accepted

## Decision log

| Date | Decision | Change | Reason |
|------|----------|--------|--------|
| 2026-11-27 | D1 to D10 | Initial baseline | Project kickoff |
| 2026-12-02 | Tooling | Development environment: Antigravity IDE with AGENTS.md, `.agents/rules` and `.agents/workflows`; datasets downloaded by `scripts/download_datasets.py` | Agent-assisted implementation with explicit rules |
| 2026-12-02 | D8 | Docker sandbox removed from the MVP; replaced by process-level safeguards. Docker only after the whole project is finished | Student request: avoid Docker setup risk, finish the project first |
| 2026-12-02 | D10, D5, D7, D1, D3, D4 | 8-week plan replaced by a 2-week plan; scope reduced (AR5/AR7/AR8, hotspots, duplication, OSV, A3 to A5, B2, natural PRs, CodeReviewer, MCP, GitHub bot deferred) | Only 2 weeks available |
| 2026-12-03 | D3 | D3 final: runtime LLM is local Ollama (`qwen2.5-coder:7b`, CPU), the same model for small and large roles; no API key | Offline reproducibility, zero API cost/rate limits on CPU laptop |
| 2026-12-03 | D2, D3, D10 | D2 confirmed (LangGraph); D3 reaffirmed (local Ollama accepted); D10 updated (Verifier + A1 moved to MVP, live demo required, hard deadline 2026-12-14) | Professor answers to open questions |
| 2026-12-05 | D8, D10 | D8 revised: Docker restored strictly as an ephemeral analyser sandbox (`--network none`, read-only, non-root uid `10001`); host keeps ingestion, LangGraph, Ollama/LLM, Verifier, Synthesizer; `SANDBOX_MODE=docker\|none` | Stronger isolation for untrusted PR analysis without slowing down ingestion or LLM calls |
| 2026-12-08 | D8, Invariants 1, 2, 4 | LLM steps run on the HOST only (container has no network); severities and verdicts stay code-owned; dependency explainer writes text only (`explanation`/`suggestion`, no PR title/desc); security triage may only DOWNGRADE (`false_positive -> info`), never upgrade, and never sees `SEC_secret` findings or PR title/description | Enforce security boundaries against indirect prompt injection and secret leakage while keeping severity decisions deterministic |
| 2026-12-09 | D2, D5, D10, Invariant 4 | (1) Pipeline is a fixed LangGraph (`ingest -> plan -> dependency \| debt \| security in parallel -> join -> enrich -> verify -> synthesize`) with all LLM steps + synthesizer on HOST; (2) Verdict `request_changes` also triggers on `severity == "high"` in `AR6_bypass` or `SEC_sast` (never on `AR4_blast_radius` high due to SWE-bench noise), weights/thresholds as named constants tuned on DEV only; (3) `FinalReview.notices: list[str] = Field(default_factory=list)` added | Align verdict rule with injected regression types and propagate partial/budget/sandbox notices explicitly |
| 2026-12-09 | D10, Verifier | Verifier runs a deterministic re-check inside the analyser sandbox using an INDEPENDENT implementation (`ast` for AR1/AR2/AR6 edges, isolated single-rule Semgrep for `SEC_sast`, `radon` for `DEBT_complexity`); decision is owned by CODE (`contradicted` -> drop, `inconclusive` -> downgrade one severity, `confirmed` -> keep); no LLM critic (external evidence beats internal critique; CPU budget; LLM critic deferred). `ReviewOptions.verify` defaults to `True` (`--verify`/`--no-verify`); `A1` sets `verify=False` | Eliminate verifier LLM cost/latency while guaranteeing independent grounded re-checks |
| 2026-12-10 | D7, Evaluation Protocol | Frozen Final Evaluation Protocol added to `docs/EVALUATION.md` before DEV tuning or TEST runs: `"other"` row for unlabeled FPs so `micro` reconciles; strict headline matching + side-by-side cluster-aware recall; headline `FP/neg` (AR4 included) + side-by-side advisory-AR4 `FP/neg`; binary per-example `correct` + paired 1,000-bootstrap 95% CIs; explicit `verdict_errors` dump and benchmark limitations | Prevent post-hoc metric shifting and make all B0/B1/B3/A1/A2 comparisons transparent and reproducible |
| 2026-12-10 | Invariant 1, Dependency Parser | Fixed `src/prreview/agents/dependency/parse.py` `_is_type_checking_condition` to recognize aliased `*.TYPE_CHECKING` guards (e.g. `if t.TYPE_CHECKING:` in Flask) instead of only `TYPE_CHECKING` / `typing.TYPE_CHECKING` | Real detector bug surfaced by 6a DEV triage (`ar2_layer_violation_03_flask`, `ar6_bypass_03_flask`): typing-only imports had caused phantom `AR1_cycle` detections clustering away `AR2`/`AR6`. DEV Macro F1 improved `0.836 -> 0.967` |
| 2026-12-11 | D9, Web UI | Added local single-user FastAPI + uvicorn demo UI (`prreview serve`): `127.0.0.1` bind, per-launch token (`X-Prreview-Token`), Host/Origin checks, strict CSP, subprocess-per-review CLI isolation, queue/RAM bounds, and no UI deps inside the analyser Docker image | Isolate crashes/cancels/timeouts from the server, reuse tested CLI execution path, and mitigate DNS rebinding, CSRF, and untrusted-repo XSS |
| 2026-12-10 | D5, DEV Tuning (AR4 Policy) | Chosen **Candidate 1** (repo-relative top-decile `p90` gate in `_detect_blast_radius`: emit `AR4_blast_radius` only when `blast_ratio > max_blast_radius_ratio` AND `blast_ratio >= p90(base_blast_ratios)` for repos with `>= 5` modules) over Candidate 2 (`edges > 0 or ratio >= 0.60`, which leaves 4 FPs on edge-adding Flask PRs) and Candidate 3 (severity `"low"` when zero-edge & `< 0.60`, same 4 residual FPs). `W_CAT`, `k`, and merge cluster priority kept unchanged | Minimizes DEV `FP/neg` (`0.500 -> 0.000`) and raises DEV `Micro F1` (`0.703 -> 0.963`) without lowering recall of any labeled type (`Macro F1 = 0.967`) or breaking any of the 13 toy-repo exit tests (using zero per-repo or per-example constants) |
| 2026-12-11 | D9, Web UI (frontend) | Phase 7b frontend is vanilla ES modules + CSS (no build step, no Node, no CDN), every DOM node built with `createElement`/`textContent` (no HTML-string APIs; CSP has no `unsafe-inline`); the live run stream is read with `fetch()` + a small SSE parser instead of `EventSource`. No backend change | `EventSource` cannot send the `X-Prreview-Token` header and the 7a backend accepts the token only as a header (never in URLs or cookies); findings carry attacker-controlled text, so it must never be parsed as markup. Rejected: token in the SSE query string (leaks into logs/history), a cookie session (adds CSRF surface), a JS framework (build step, size, harder to defend line by line) |
| 2026-12-27 | D3 | Runtime LLM is now the Gemini API (`gemini-3.5-flash-lite`, free tier) with the local Ollama model as automatic fallback (first failure switches the rest of the review; HTTP 503 is retried twice first). New package `src/prreview/llm_providers/`; no frozen file changed; `eval/` stays on the local model | User request: 1 to 3 s per call instead of 20 to 40 s on the CPU, while a review still works offline or without quota. Rejected: a model selector in the web UI (user request), a retry on every error (slow), rerunning TEST with Gemini (TEST is run once) |
| 2026-12-27 | D2, D5, D10, Invariants 1, 2, 4 | **Agent mode** (`src/prreview/agentic/`, default; `--default-rules` keeps the previous pipeline). Semi-autonomous: a supervisor plans and may send one analyst back once; each analyst LLM chooses read-only tools from a closed list (max 5 turns, max 28 LLM calls, 80 code lines at a time, secrets removed). (1) A severity may move by ONE level with a reason; `SEC_secret` and critical findings are never softened; (2) an agent may report a new finding, kept only if computed facts prove it (AR5, AR7, AR8, risky calls), otherwise shown as an unconfirmed remark that counts for nothing; (3) the supervisor proposes the verdict, code keeps it within one step of the default rules' verdict; (4) an inconclusive Verifier, an invalid answer or no LLM at all: the default rules apply. Gemini down: Qwen runs the agents | User request: more autonomy for the LLM. The tools still run first and the frozen pipeline is unchanged, so TEST results stay valid for the default rules only. Agent mode is measured on DEV only (`eval/compare_agents_dev.py`). Rejected: free LLM verdict (an injected comment could approve a dangerous PR), rerunning TEST (it is run once), function calling of one provider (the same JSON protocol must work with Gemini and Qwen) |
| 2026-12-27 | Agent mode (limit added) | Agents may explain or raise, but not lower, a `high` finding of AR1 (cycle), AR2 (layer violation) or AR6 (bypass), and the verdict cannot go below the default rules' verdict when there is one (`policy.is_protected`). | Approved by the user after the DEV run: three correct findings were lowered with reasons that only repeated them, and verdict accuracy fell from 0.958 to 0.875. Cost: an agent cannot correct a rule that is too strict. |
| 2026-12-27 | D3 (Gemini keys) | Several Gemini keys (`GEMINI_API_KEY`, `GEMINI_API_KEY_2`...). The first usable key with a free place in its minute is used (14 requests per key and minute), so the app rolls between keys and waits only when all are full; when Google refuses a key, the next one takes over inside the same request (`llm_providers/keys.py`). Stops are stored with their end date in `.cache/llm/gemini_keys.json` (fingerprints only): daily limit until midnight in California, limit per minute for the delay given by Google, wrong key for one hour. No key left: Qwen, then default rules. `prreview keys add` and `prreview keys check`. | User request, after 500 requests per day stopped an evaluation. Rejected: switching on overload or network errors (another key would not help). |
| 2026-12-27 | Agent mode (correction) | When source code changed, code makes all three analysts investigate, even if the supervisor left one out, and gives each of them the changed code (80 lines at most, secrets removed) before its first turn. The supervisor still writes the questions. | In a test on 30 pull requests the supervisor followed the findings of the tools: Security was never called, and 13 reviews read no code. Rejected: a fourth analyst for logic bugs (outside the subject), and showing the agents the list of dangerous calls found by code (they must find them by reading). |
| 2026-12-27 | Agent mode (secret filter) | Text read or written by agents passes a second, stricter filter (`agentic/redact.py`) after the frozen `redact_secrets`. | The frozen filter let through `AWS_SECRET_ACCESS_KEY="..."`, GitHub/Stripe/Slack/Google tokens, bearer tokens and passwords in URLs; seen with the public fake AWS key of the `mixed` demo. The frozen filter is unchanged, so the triage step of the default rules keeps the weakness (20 to 40 lines per alert). A filter based on forms can still miss an unusual secret. |
| 2026-12-27 | Frozen code changed: triage secret filter (approved by the user) | The stricter filter moved to `llm_steps/redact.py`, and the triage step (`llm_steps/triage.py`, two lines) now applies it to the code window it sends to the LLM. This replaces the last limit of the row above. | A known leak should not stay in the default rules. Effect on the evaluation checked without an LLM and without running TEST: the text sent for all 4 `SEC_sast` findings of DEV and TEST is identical before and after, so the published results still hold. `sanitize.redact_secrets` is unchanged because the report also uses it on file paths, which the stricter filter could hide. |
| 2026-12-27 | D8 (old images) | After a command that used Docker, `sandbox_images.py` deletes the sandbox images of older code versions. `prreview sandbox cleanup` does it too. | `ensure_image` builds one image per version of `src/` and tagged each with its hash, so 16 had piled up. Nothing used the hash tags. Only images with our label are touched, never by force, and the current image stays. Rejected: deleting the image after each run (each review would wait for a rebuild), changing the frozen `sandbox.py`. |
