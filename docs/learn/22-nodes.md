# Part 22 — Every Node Step by Step (`ingest` → `plan` → Analysts → `join` → `enrich` → `verify`) and Concurrency

In Part 21, we saw the skeleton of the LangGraph state machine. Now let's step inside **every node** before `synthesize` at commit `752b6d0`, see how Python threads and semaphores run the three analysts safely in parallel, and look at the real stage timings that show where every second actually goes.

> **Scope note (`752b6d0`):** At commit `752b6d0`, `verify` (`src/prreview/nodes/verify.py`) is an explicit **pass-through placeholder**. The real LLM/tool reflection Verifier belongs to Phase 5.

---

## 1. `ingest` Node — Creating Safe `base` and `head` Snapshots

### 1. In plain words + analogy
The `ingest` node (`src/prreview/graph.py`, lines 168–174 & 326–336) prepares the clean workspace snapshots (`base_dir` and `head_dir`) and the `PRContext` contract. If tests already pass a pre-built `PRContext` inside `state["pr"]`, `_ingest_node` uses it directly; otherwise `_run_ingest()` calls `ingest_local(...)` (covered in Part 04), saves a reference for cleanup in `finally:`, and initializes `"loops": 0`.

**Analogy:** A food safety inspector making two identical photocopies of an old recipe and a new recipe (`base` and `head` worktrees) in a locked folder before letting any lab testers touch them.

### 2. Why THIS project needs it
- **Invariant 3 & Security:** Analysers never inspect your live repo directly; they only inspect detached read-only worktrees inside `PRREVIEW_WORKDIR`, filtered for binaries, oversized files, and symlink escapes.
- **Invariant 6 asymmetry:** Wrapped with `@traced("ingest")` (`agent=None`), so if Git ingestion fails (invalid SHA, missing repo), the trace records `"failed"` and **re-raises**—a review cannot proceed without knowing what changed.

### 3. The real code (`src/prreview/graph.py`, lines 168–174)
```python
168:     @traced("ingest")
169:     def _ingest_node(state: ReviewState) -> dict[str, Any]:
170:         if "pr" in state and state["pr"] is not None:
171:             return {"pr": state["pr"], "loops": int(state.get("loops", 0))}
172:         if ingest_fn is not None:
173:             return {"pr": ingest_fn(), "loops": int(state.get("loops", 0))}
174:         raise ValueError("ReviewState requires 'pr' when invoking compiled graph without ingest_fn")
```
- Lines `170–171`: test-injection path—lets `build_graph()` unit tests pass a synthetic `PRContext` directly without calling Git.
- Lines `172–173`: normal `run_review()` path calling `_run_ingest()` (`ingest_local(...)`).

### 4. Try it
```bash
git show 752b6d0:src/prreview/graph.py | sed -n '326,337p'
```
Expected output: prints `_run_ingest()`, showing `ingest_local(...)` capturing `pr_obj` for guaranteed `cleanup_worktrees` inside `run_review`'s `finally:` block.

### 5. What would break if we removed it
Passing raw `repo` paths straight to Docker would expose your `.git` history and working edits to analysers instead of comparing clean `base...head` snapshots.

### 6. Honest weaknesses
- Creating two physical Git worktrees per review adds small disk I/O (`~0.02s` on the toy repo, slightly more on giant repositories).

### 7. Defense line
*"The `ingest` node isolates untrusted Git diffs into detached worktrees and a strict `PRContext`, re-raising on failure because downstream analysts cannot run without a verified delta."*

---

## 2. `plan` Node — Deterministic Rule-Based Routing

### 1. In plain words + analogy
`plan_node` (`src/prreview/nodes/plan.py`, lines 12–39) decides **which analysts need to run** on this PR—using pure Python rules and **zero LLM calls**.
- By default, all three run: `["dependency", "debt", "security"]`.
- If `pr.file_details` is empty (nothing kept after ingestion filtering), OR if **every** kept file has category in `{"docs", "config", "build"}` (for example a `README.md` or `.yaml` edit), it skips `dependency` and `debt` and runs **only `security`** (because secrets can still leak into docs or config files!).

**Analogy:** A clinic triage desk with a simple checklist: if a visitor only updates a billing address (`docs`/`config`), don't book X-rays or blood panels (`dependency`/`debt`)—just run a quick ID check (`security`).

### 2. Why THIS project needs it
- **Invariant 1 & Invariant 7:** Routing uses deterministic file categories rather than wasting an LLM call, and outputs a strict Pydantic `Plan` (`run` has `min_length=1`, `max_files_per_agent` is clamped between `1` and `2000`).
- **Zero-token path:** Skipping Python graph/complexity checks on a docs-only PR avoids pointless work and produces zero findings cleanly.

### 3. The real code (`src/prreview/nodes/plan.py`, lines 9–39)
```python
 9: _NON_CODE_CATEGORIES = frozenset({"docs", "config", "build"})
...
12: def build_review_plan(pr: PRContext, *, max_files_per_agent: int = 200) -> Plan:
13:     """Choose which analysts execute based deterministically on kept PR file categories."""
14:     bounded_files = max(1, min(2000, max_files_per_agent))
15:     if not pr.file_details:
16:         reason = "No changed files kept after ingestion filtering; running security only."
17:         return Plan(
18:             run=["security"],
19:             skip_reasons={"dependency": reason, "debt": reason},
20:             max_files_per_agent=bounded_files,
21:         )
22:
23:     if all(fd.category in _NON_CODE_CATEGORIES for fd in pr.file_details):
24:         reason = "Only docs/config/build files changed; skipping Python graph/complexity analysts."
25:         return Plan(
26:             run=["security"],
27:             skip_reasons={"dependency": reason, "debt": reason},
28:             max_files_per_agent=bounded_files,
29:         )
30:
31:     all_agents: list[AgentName] = ["dependency", "debt", "security"]
32:     return Plan(run=all_agents, skip_reasons={}, max_files_per_agent=bounded_files)
```
- Line `14`: clamps `max_files_per_agent` to `1..2000` so `Plan` validation never trips on out-of-range settings.
- Lines `15–29`: keep `"security"` active even on non-code changes, recording human-readable `skip_reasons` for `join` notices.

### 4. Try it
```bash
git show 752b6d0:src/prreview/nodes/plan.py
```
Expected output: prints all 39 lines of `plan.py`, confirming there is zero `llm` import anywhere in the planner.

### 5. What would break if we removed it
Without `plan`, every `README.md` or `.gitignore` PR would spin up `tree-sitter` and `lizard` over the repo unnecessarily, or an LLM router could wrongly skip `security` on a config file carrying a leaked AWS key.

### 6. Honest weaknesses
- `plan` checks file-level categories only; a PR changing a single `.c` or `.js` file (which ingestion already moved into `skipped_files`, leaving `file_details` empty) still launches `security` (with `0` changed Python files, though secret scan checks added lines in kept `file_details`).

### 7. Defense line
*"The `plan` node is a 39-line deterministic rule engine validated by `Plan`: docs/config-only PRs skip `dependency` and `debt` while always keeping `security` active against leaked secrets."*

---

## 3. Analyst Nodes & Concurrency (Threads, Processes, Async, Semaphore)

### 1. In plain words + analogy
After `plan`, LangGraph launches **`dependency`**, **`debt`**, and **`security`** concurrently using worker threads. Inside each node (`_make_analyst_node` in `src/prreview/graph.py`, lines 70–96):
- If skipped by `plan`, it immediately returns `AgentReport(..., metrics={"skipped": 1.0})`.
- Otherwise it acquires a **semaphore** (`threading.Semaphore(SANDBOX_MAX_PARALLEL)`, default **`2`**) and calls `run_agent_sandboxed(...)`.

First, **concurrency from zero** (three ways Python handles waiting):
1. **Threads:** Multiple workers inside *one* Python process sharing memory. In Python, the GIL normally lets only one thread run pure Python bytecode at once—**but** when a thread launches `subprocess` / `docker run` and waits for it to finish, Python releases the GIL, so multiple containers truly run simultaneously!
2. **Processes:** Completely separate OS programs with separate memory (`docker run`, `semgrep`). Strongest isolation, higher RAM cost.
3. **`async`/`await`:** Cooperative switching in a single thread (great for hundreds of HTTP sockets, unnecessary for 3 coarse subprocess calls).

**Why concurrency helps here & what it costs:** Because `dependency`, `debt`, and `security` read the worktrees read-only and share nothing, running them concurrently cuts total tool latency toward `max(T_dep, T_debt, T_sec)` instead of `sum`. The cost is **memory**: launching 3 containers at once crashed Docker Desktop under WSL memory pressure, so `SANDBOX_MAX_PARALLEL = 2` caps simultaneous containers to 2 (plus WSL RAM raised to 10 GB in `.wslconfig`).

**Analogy:** A busy car wash with **two** wash bays (`Semaphore(2)`). Three cars (`dependency`, `debt`, `security`) arrive together: two enter bays immediately while the third waits briefly, preventing the water pressure (RAM) from collapsing the whole building.

### 2. Why THIS project needs it
- **Decision D8 & Fail-Closed Sandbox Policy:** In `SANDBOX_MODE=docker`, `run_agent_sandboxed` calls `_run_container`. If Docker is down (`DockerUnavailable`), times out (`SandboxTimeout`), or returns bad JSON (`SandboxError`), it **never falls back silently to `none`**! Instead, the exception hits `@traced(agent_name, agent=agent_name)`, which logs `"failed"` in `trace.jsonl` and converts it into a failed `AgentReport` so the remaining stages still produce a review.

### 3. The real code (`src/prreview/graph.py`, lines 92–94, 165; `src/prreview/sandbox.py`, lines 500–524)
```python
# src/prreview/graph.py
165:     semaphore = threading.Semaphore(max(1, cfg.sandbox_max_parallel))
...
 92:         with semaphore:
 93:             report = agent_runner(agent_name, state["pr"], config_path, settings)
 94:         return {"reports": [report]}
```
```python
# src/prreview/sandbox.py
513:     cfg = settings or load_settings()
514:     if cfg.sandbox_mode == "none":
515:         logger.warning("Running agent %s WITHOUT Docker sandbox (SANDBOX_MODE=none)", agent_name)
516:         report = AGENT_REGISTRY[agent_name](pr, config_path)
517:         ...
519:         return report.model_copy(update={"metrics": metrics})
520:
521:     report = _run_container(agent_name, pr, AgentReport, config_path=config_path, settings=cfg)
```
Notice lines `514–521`: only an explicit `sandbox_mode == "none"` runs in-process; when `"docker"` is configured, `_run_container` runs directly with **no** `try/except DockerUnavailable -> fallback to none`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_workflow.py::test_failure_policies_and_trace_and_zero_token_clean
```
Expected output: `1 passed`—explicitly testing both an analyst crash (`debt` raises `RuntimeError`) and `DockerUnavailable` in `docker` mode (proving all 3 analysts become `"failed"`, CLI exits `0`, and `AGENT_REGISTRY` on host is never called!).

### 5. What would break if we removed it
1. Removing `semaphore` lets 3 heavy containers (Semgrep + lizard + tree-sitter) boot simultaneously, risking Docker/WSL out-of-memory drops.
2. Adding a silent `except DockerUnavailable: run in-process` fallback would violate Decision D8 by running untrusted code on your host without permission when Docker stops!

### 6. Honest weaknesses
- Even in `SANDBOX_MODE=none`, `semaphore` still throttles in-process analysts to 2 at a time (negligible overhead, since `dependency`/`debt` take `<0.2s`!).
- Because Python uses OS threads here, `SANDBOX_MAX_PARALLEL=2` means 2 containers run first and the 3rd waits for a slot, trading peak speed for RAM safety.

### 7. Defense line
*"The three analysts run concurrently via LangGraph's fan-out gated by `threading.Semaphore(SANDBOX_MAX_PARALLEL=2)` to prevent WSL memory exhaustion, and a `DockerUnavailable` or timeout becomes a `failed` `AgentReport`—never a silent unsandboxed fallback."*

---

## 4. `join` Node — Barrier Aggregation, Sorting, and Notices

### 1. In plain words + analogy
`join_node` (`src/prreview/nodes/join.py`, lines 59–87) runs only after all three analyst nodes finish. It does four clean deterministic jobs:
1. Sorts `state["reports"]` alphabetically by `r.agent` (`debt`, `dependency`, `security`) and saves them in **`enriched_reports`** (avoiding `reports` + `operator.add` duplication!).
2. Builds `analysts = {"debt": ..., "dependency": ..., "security": ...}` (labeling skipped agents `"skipped"` instead of `"ok"`).
3. Sums any token counts (`tokens_in`, `tokens_out`) across reports.
4. Builds user-facing **`notices`** (`_collect_join_notices`, lines 11–56) for skipped/failed/partial analysts, ingestion-skipped files (`Counter(sf.reason)`), unsupported languages (`Python-only MVP`), and `NOT SANDBOXED` warnings when `metrics["sandboxed"] == 0.0` (only when the agent actually ran and didn't fail/skip).

**Analogy:** A flight dispatcher checking off all three pre-flight sheets, sorting them alphabetically into a binder (`enriched_reports`), and writing bright sticky notes (`notices`) for anything missing or skipped.

### 2. Why THIS project needs it
- **Invariant 5 & Invariant 6:** Hitting bounds (skipped huge files), skipping unsupported languages (MVP scope D1), failing a tool, or running unsandboxed (`SANDBOX_MODE=none`) must always surface visibly in `FinalReview.notices`.

### 3. The real code (`src/prreview/nodes/join.py`, lines 64–87)
```python
 64:     raw_reports = list(state.get("reports", []))
 65:     sorted_reports = sorted(raw_reports, key=lambda r: r.agent)
...
 69:     analysts: dict[str, str] = {}
 70:     for report in sorted_reports:
 71:         if report.metrics.get("skipped") == 1.0:
 72:             analysts[report.agent] = "skipped"
 73:         else:
 74:             analysts[report.agent] = report.status
...
 80:     return {
 81:         "enriched_reports": sorted_reports,
 82:         "analysts": analysts,
 83:         "notices": notices,
 84:         "llm_calls": 0,
 85:         "tokens_in": tokens_in,
 86:         "tokens_out": tokens_out,
 87:     }
```

### 4. Try it
```bash
git show 752b6d0:src/prreview/nodes/join.py | sed -n '32,57p'
```
Expected output: prints the exact ingestion-skip grouping (`Counter`), unsupported-language notice, and the `NOT SANDBOXED` check (`skipped != 1.0 and status != "failed" and sandboxed == 0.0`).

### 5. What would break if we removed it
Without `join`, parallel threads finish in random order (making JSON output non-deterministic across runs), skipped files disappear silently, and `SANDBOX_MODE=none` reviews would look identical to sandboxed Docker reviews in `FinalReview`.

### 6. Honest weaknesses
- Unsupported-language notice lists at most the first 5 file paths (`unsupported[:5]`), appending `...` if more exist—clean and bounded, though callers must inspect `PRContext.skipped_files` for the complete list.

### 7. Defense line
*"`join_node` is a deterministic synchronization barrier: it sorts reports into `enriched_reports` so `operator.add` never duplicates them, records per-analyst statuses, and attaches honest notices for every failure, skip, or unsandboxed run."*

---

## 5. `enrich` Node — Single Shared Budget, Cache, and Host LLM Steps

### 1. In plain words + analogy
`enrich_reports` (`src/prreview/nodes/enrich.py`, lines 24–96) executes **sequentially on the host** after `join`, calling our Phase 3b LLM post-processors under **one shared `BudgetGuard`** and **one shared `LLMCache`**:
- First (`lines 43–47`), it checks `has_work = use_llm and ((explain and has_dep) or (triage and has_sast))`. If there are no dependency findings and no `SEC_sast` findings (clean PR!), **zero LLM calls occur** (**zero-token path**).
- If `use_llm=False` (or budget is already exceeded), `_fill_template_explanations()` populates deterministic template explanations for existing findings (`lines 17–21`).
- Otherwise it runs `explain_dependency_findings(...)` for `"dependency"` and `triage_security_findings(...)` for `"security"`, adding `llm_calls`, `llm_tokens_in`, and `llm_tokens_out` into state counters, and appending `BUDGET_REACHED_NOTICE` if `budget.is_exceeded()`.

**Analogy:** After all lab samples reach the office (`join`), one secretary (`enrich`) shares a single phone card (`BudgetGuard`) and address book (`LLMCache`) to request readable translations—stopping immediately if the phone card runs out and using pre-written form templates instead.

### 2. Why THIS project needs it
- **Decision D8 & Invariant 5:** Because Docker containers have `--network none`, moving all host LLM enrichment out of the parallel worker threads into `enrich` means one shared `BudgetGuard` tracks tokens cleanly without thread locks or container network leaks!
- **Code vs `docs/PROJECT_SPEC.md`:** `PROJECT_SPEC.md` (§3) drew `Dependency + explainer` and `Security + triage` inside the parallel fan-out; placing `enrich` *after* `join` in Phase 4 is cleaner and safer.

### 3. The real code (`src/prreview/nodes/enrich.py`, lines 43–64)
```python
 43:     has_dep = any(r.agent == "dependency" and bool(r.findings) for r in reports)
 44:     has_sast = any(
 45:         r.agent == "security" and any(f.category == "SEC_sast" for f in r.findings) for r in reports
 46:     )
 47:     has_work = use_llm and ((explain and has_dep) or (triage and has_sast))
 48:
 49:     if has_work and budget.is_exceeded():
 50:         notices.append(BUDGET_REACHED_NOTICE)
 51:         budget_noticed = True
...
 56:             if use_llm and explain and not budget.is_exceeded():
 57:                 out = explain_dependency_findings(report, llm, budget=budget, cache=cache)
```

### 4. Try it
```bash
git show 752b6d0:src/prreview/nodes/enrich.py | sed -n '43,89p'
```
Expected output: prints the exact `has_work` zero-token gate, budget-check branches, and `_fill_template_explanations` fallback path.

### 5. What would break if we removed it
Putting `explain` and `triage` back inside the parallel analyst nodes would split budget accounting across threads and mix host network I/O with container execution boundaries.

### 6. Honest weaknesses
- Notice line `69` (`_fill_template_explanations`) calls `template_explanation(f)` even when `use_llm=False`, which adds a deterministic template string to findings (`debt`, `security` secrets, etc.)—helpful for readable Markdown, though slightly modifying `Finding.explanation` outside `use_llm=True`.

### 7. Defense line
*"Running `enrich` sequentially on the host right after `join` cleanly separates networkless Docker tools from Ollama calls, enforces a single shared `BudgetGuard` and `LLMCache`, and guarantees a zero-token path on clean PRs."*

---

## 6. `verify` Node — Placeholder Pass-Through at `752b6d0` & Real Stage Timings

### 1. In plain words + analogy
Look at `src/prreview/nodes/verify.py` (only 19 lines at `752b6d0`): it is a **deliberate pass-through placeholder**. It takes `enriched_reports`, copies every `Finding` in sorted agent order into `state["verified"]`, and keeps `loops` unchanged. No reflection loop or second verification call exists at `752b6d0` (Phase 5 adds the real Verifier).

**Why wire the node and edges now?** So the 9-node topology, `ReviewState["verified"]`, `ReviewState["loops"]`, and 9-line `trace.jsonl` schema are tested end-to-end before Phase 5 swaps in the reflection logic!

**Recorded Real-Model Stage Timings (`regress/sec-sql-injection`, `mode none`, cold `qwen2.5-coder:7b` on CPU):**

| Node / Stage | Time (`s`) | What happened |
|---|---:|---|
| `ingest` | `0.02s` | Created `base`/`head` worktrees & diff |
| `plan` | `0.00003s` | Rule check picked all 3 analysts |
| `debt` / `dependency` / `security` | `0.16s` / `0.17s` / `3.7s` | Deterministic tools (Docker tools-only: `7.4s–15.9s`) |
| `join` | `~0s` | Sorted reports & notices |
| `enrich` | `148.9s` | Cold-loading 7B model (`~110s`) + triage call |
| `verify` | `~0s` | **Placeholder pass-through at `752b6d0`** |
| `synthesize` | `70.0s` | Merge + score + 2 large-LLM summary attempts |
| **Total** | **`222.6s`** | **>98% of runtime is CPU LLM inference, not tools!** |

### 2. The real code (`src/prreview/nodes/verify.py`, lines 10–19)
```python
 10: def verify_node(state: ReviewState) -> dict[str, Any]:
 11:     """Flatten enriched analyst findings into `verified` (pass-through until Phase 5 Verifier)."""
 12:     reports = state.get("enriched_reports") or state.get("reports") or []
 13:     verified: list[Finding] = []
 14:     for report in sorted(reports, key=lambda r: r.agent):
 15:         verified.extend(f.model_copy(deep=True) for f in report.findings)
 16:     return {
 17:         "verified": verified,
 18:         "loops": int(state.get("loops", 0)),
 19:     }
```

### 3. Try it
```bash
git show 752b6d0:src/prreview/nodes/verify.py
```
Expected output: prints all 19 lines confirming `verify_node` is strictly a deterministic pass-through at commit `752b6d0`.

### 4. What would break if we removed it
Without the placeholder `verify` slot, Phase 5 would have to refactor `build_graph()`, `ReviewState`, `trace.jsonl` test expectations (`9` nodes), and `synthesize`'s input key (`state["verified"]`).

### 5. Honest weaknesses
- **No verification at `752b6d0`:** Any `SEC_sast` false positive or weak `AR4` blast-radius alert passes straight into `synthesize` unchecked until Phase 5 enables the real Verifier.
- **CPU latency:** With `qwen2.5-coder:7b` on CPU (`222.6s` vs `~4s` deterministic tools), LLM steps dominate runtime unless warmed or cached (`--no-llm` finishes in `~5s`!).

### 6. Defense line
*"At commit `752b6d0`, `verify_node` is an intentional architectural placeholder freezing the `enrich -> verify -> synthesize` contract while Phase 4 proves the graph, budget, and deterministic pipeline; meanwhile, stage timings confirm tools take `<4s` (`7–16s` in Docker) while CPU LLM calls take `98%` of wall time."*

---

## Check Questions (Answers at the bottom)

1. Suppose a PR modifies only `README.md` and `pyproject.toml`. Which analysts does `plan_node` run, why does it keep one of them active, and how do the skipped analysts appear in `ReviewState`?
2. Explain in beginner terms why Python threads running `docker run` inside `dependency`, `debt`, and `security` achieve real parallelism despite the GIL, and why we added `Semaphore(SANDBOX_MAX_PARALLEL = 2)`.
3. Look at the recorded stage timings (`222.6s` total): how long did all three deterministic analysts take together, and why did `enrich` take `148.9s`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Because both files belong to `_NON_CODE_CATEGORIES` (`docs` and `build`), `plan_node` runs **only `["security"]`** (keeping `security` so a leaked secret in a doc or config file is still caught). The skipped `dependency` and `debt` nodes still execute in the graph and immediately return empty `AgentReport`s with `metrics={"skipped": 1.0}`, which `join` labels `"skipped"` in `analysts`.
2. When a Python thread waits on an external OS process (`docker run` / `subprocess`), Python releases the GIL, allowing containers to run concurrently on separate OS processes. We cap concurrent containers at `2` with `threading.Semaphore` because launching all 3 heavy containers at once under WSL exhausted memory and dropped Docker Desktop.
3. All three deterministic tools together took only `~4s` in `--mode none` (`0.16s + 0.17s + 3.7s` in parallel, `~7.4s–15.9s` in Docker). `enrich` took `148.9s` primarily because it included **`~110s` cold-loading `qwen2.5-coder:7b` into RAM on CPU**, plus inference latency.

</details>
