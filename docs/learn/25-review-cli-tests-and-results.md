# Part 25 — `prreview review`, `run_review()`, Trace Logs, Tests, and *"Is It Really an Agent?"*

In Parts 21–24, we traced every piece inside `src/prreview/graph.py`, `nodes/`, and `synthesis/`. This closing Phase 4 part connects the whole engine to the outside world: the **`prreview review`** command (`cli.py`), the **`run_review()`** Python library API (`graph.py`), how `trace.jsonl` records every node run, how Phase 4's failure-policy and Docker tests work, and the most important conceptual question your professor will ask at the defense: ***"Is this really an agent, or just a Python pipeline?"***

---

## 1. The `prreview review` Command (`src/prreview/cli.py`)

### 1. In plain words + analogy
`prreview review` (`src/prreview/cli.py`, lines 325–424) is the user-facing front door to the full LangGraph pipeline. By default it prints human-friendly **Markdown** (`report.md`) to **`STDOUT`**, sends progress logs to **`STDERR`**, and saves three artifacts inside **`reports/<head_sha[:12]>/`** (or `--out DIR`):
1. `final.json` — full Pydantic `FinalReview` contract.
2. `report.md` — clean Markdown review report.
3. `trace.jsonl` — 9-line node execution log.

Look closely at **four engineering details** inside `cli.py`:
- **`_DynamicStderr` (`lines 56–73`):** delegates `.write()` and `.flush()` dynamically to whatever `sys.stderr` is currently active instead of caching one file handle at startup. Why? In `pytest`, Typer's `CliRunner` swaps and closes `sys.stderr` between tests—a cached logger stream would raise `ValueError: I/O operation on closed file` on the 2nd CLI test!
- **Early `validate_sha(base)` (`line 393`):** validates `base` SHA *before* resolving commits or touching `reports/`.
- **Clean flags for Phase 5 baselines/ablations:** `--no-llm` (Baseline **B1** tools-only), `--no-triage` (Ablation **A2**), `--no-explain`, `--mode docker|none`, `--json`, `--cleanup`, `--workdir`.
- **Exit code `0` even on `"block"` (`line 416–423`):** `prreview review` exits **`0`** when `verdict == "block"` because the *reviewer succeeded in producing a valid review*. Exit **`1`** (with empty `STDOUT` and one single-line `"Error: ..."` on `STDERR`) is reserved for actual pipeline/input crashes!

**Analogy:** A hospital X-ray machine. If the scan succeeds and finds a broken bone (`verdict = "block"`), the machine reports **"Scan complete (`exit 0`)"**; it only flashes **"Machine error (`exit 1`)"** if the power cable is unplugged or the patient ID (`--base`) is invalid.

### 2. The real code (`src/prreview/cli.py`, lines 56–73, 393–424)
```python
 56: class _DynamicStderr:
 57:     """Delegate writes to the active `sys.stderr` so CliRunner never leaves a closed stream."""
 58:     def write(self, text: str) -> int: return sys.stderr.write(text)
 59:     def flush(self) -> None: sys.stderr.flush()
...
393:         validate_sha(base)
394:         resolved_repo = _verify_git_repo(repo, settings.tool_timeout_s)
395:         resolved_head = _resolve_commit(resolved_repo, head, settings.tool_timeout_s)
396:         effective_out = out if out is not None else Path("reports") / resolved_head[:12]
...
416:         if json_out:
417:             typer.echo(final.model_dump_json(indent=2))
418:         else:
419:             typer.echo((effective_out / "report.md").read_text(encoding="utf-8"), nl=False)
421:     except (IngestError, SandboxError, ValidationError, ValueError, OSError, RuntimeError) as exc:
422:         typer.echo(_format_single_line_error(exc), err=True)
423:         raise typer.Exit(code=1) from None
```

### 3. Try it (End-to-End `--no-llm`, `--mode none`, ~5 seconds, safe scratch repo)
Run these safe offline commands on your WSL laptop (no Docker, no Ollama; deletes temporary folders cleanly at the end):
```bash
source ~/.venvs/prreview/bin/activate
python scripts/make_toy_repo.py /tmp/teach-toy
BASE=$(git -C /tmp/teach-toy/repo rev-parse main)
HEAD=$(git -C /tmp/teach-toy/repo rev-parse regress/ar1-cycle)

prreview review --repo /tmp/teach-toy/repo --base "$BASE" --head "$HEAD" \
  --mode none --no-llm --cleanup --out /tmp/teach-out

echo "=== trace.jsonl ===" && cat /tmp/teach-out/trace.jsonl
echo "=== report.md ==="   && head -n 25 /tmp/teach-out/report.md
echo "=== final.json ==="  && head -n 20 /tmp/teach-out/final.json

rm -rf /tmp/teach-toy /tmp/teach-out
```
Expected result: exits `0`, prints `# PR Review: COMMENT (Impact 27/100)` with `AR1_cycle` and `DEBT_untested`, writes `final.json`, `report.md`, and 9 lines in `trace.jsonl`, and leaves no temporary files behind.

### 4. What would break if we removed it
Without `_DynamicStderr`, consecutive `CliRunner` CLI tests would crash on closed `StringIO` stderr streams; and exiting `1` on `"block"` would break CI automation scripts unable to distinguish valid security alerts from tool crashes.

### 5. Honest weaknesses
- `CLI` calls `_verify_git_repo` and `_resolve_commit` before `run_review()`, adding 2 fast git subprocess checks so it knows `resolved_head[:12]` for the default `reports/` folder even if `--out` wasn't passed.

### 6. Defense line
*"`prreview review` writes clean Markdown (or `--json`) to `STDOUT`, logs through `_DynamicStderr` on `STDERR`, persists `final.json`/`report.md`/`trace.jsonl`, and exits `0` on a valid `block` review—saving exit `1` strictly for pipeline failures."*

---

## 2. `run_review()` Library API & `trace.jsonl` Line by Line

### 1. In plain words + analogy
Everything the CLI executes actually lives in one reusable Python library function: **`run_review(repo, base, head, options=ReviewOptions(...), ...)`** (`src/prreview/graph.py`, lines 296–366).

**Why build a typed Python API instead of calling CLI subprocesses during evaluation?**
Because Phase 5's benchmark scripts run hundreds of evaluations (`B1` = `ReviewOptions(use_llm=False)`, `A2` = `triage=False`, `A1` = `verify=False`, plus unit tests injecting `FakeLLM`, `BudgetGuard`, or custom `agent_runner`s directly in Python without spawning CLI shells!).

Meanwhile, **`trace.jsonl`** captures one JSON line per node in completion order. On an ordinary 9-node run, `trace.jsonl` contains **9 rows**:
1. `ingest` (`status="ok"`, `~0.02s`)
2. `plan` (`status="ok"`, `~0.00003s`)
3–5. `dependency`, `debt`, `security` (written as each parallel thread completes—either `ok`, `partial`, or `failed`!)
6. `join` (`status="ok"`, `~0s`)
7. `enrich` (`status="ok"`, `tokens_in`/`tokens_out` recorded via `BudgetGuard` or `0` on zero-token path)
8. `verify` (`status="ok"`, `~0s` pass-through at `752b6d0`)
9. `synthesize` (`status="ok"`, elapsed seconds)

*(Note how `_extract_metrics` in `trace.py` tracks node-level `tokens_in`/`tokens_out` from `reports` on analysts, while `FinalReview.cost` sums host-side `enrich` + `synthesize` tokens via `BudgetGuard` counters in `ReviewState`.)*

### 2. The real code (`src/prreview/graph.py`, lines 45–59, 316–322, 350–366)
```python
 45: @dataclass(frozen=True)
 46: class ReviewOptions:
 47:     use_llm: bool = True
 48:     explain: bool = True
 49:     triage: bool = True
 50:     synthesize: bool = True
 51:     verify: bool = False
 52:     sandbox_mode: SandboxMode | None = None
 53:     config_path: Path | None = None
 54:     out_dir: Path | None = None
 55:     cleanup: bool = False
 56:     workdir: Path | None = None
...
318:     if opts.out_dir is not None:
319:         trace_logger.path = Path(opts.out_dir) / "trace.jsonl"
320:         trace_logger.path.parent.mkdir(parents=True, exist_ok=True)
321:         trace_logger.path.write_text("", encoding="utf-8")
```
Notice lines `318–321`: when `--out` is passed, `run_review` resets/initializes `<out_dir>/trace.jsonl` fresh for that exact run instead of appending onto an old review's trace!

### 3. Try it
```bash
git show 752b6d0:src/prreview/graph.py | sed -n '296,366p'
```
Expected output: prints `run_review()`, showing `TraceLogger` context binding, `compiled.invoke({"loops": 0}, config={"recursion_limit": 25})`, and guaranteed worktree cleanup inside `finally:`.

### 4. What would break if we removed it
Without `ReviewOptions` + dependency-injected `llm_small`/`llm_large`/`agent_runner`, our unit tests and Phase 5 `B1`/`A1`/`A2` benchmark runners would have to shell out through `subprocess`, losing `FakeLLM` injection and crisp in-memory assertions.

### 5. Honest weaknesses
- Because `trace.jsonl` only writes one record *after* each node finishes (`active_logger.write(...)` in `trace.py`), `enrich` and `synthesize` nodes show `tokens_in=0` in `trace.jsonl` row metadata (their tokens live in `ReviewState` -> `FinalReview.cost`, not in `reports`), though their `seconds` and `status` are exact.

### 6. Defense line
*"`run_review(repo, base, head, options=ReviewOptions(...))` turns our entire LangGraph workflow into a testable, switchable Python API (`use_llm`, `triage`, `explain`, `verify`) used identically by the CLI, unit tests, and Phase 5 evaluation baselines."*

---

## 3. Phase 4 Test Suite, 13-Branch Exit Tests, Docker Timings & WSL Reality

### 1. All 7 Failure-Policy & Boundary Checks (`tests/test_workflow.py`)
1. **Single analyst crash (`crash_debt_runner`):** `debt` raises `RuntimeError` → `analysts["debt"] == "failed"`, `dependency`/`security == "ok"`, verdict still `"comment"`, notice + `"failed"` trace recorded.
2. **Invalid LLM JSON twice (`bad_small` / `bad_large`):** non-JSON twice → retries once (`call_json`), catches `ValidationError`, fills deterministic template fallbacks cleanly.
3. **Budget exceeded before `enrich`:** pre-exhausted `BudgetGuard` → `FakeLLM.calls == []` (zero calls!), `"LLM budget reached"` notice added.
4. **Oversized PR (`MAX_CHANGED_FILES = 0`):** all files capped → `findings == []`, `"Ingestion skipped"` notice added.
5. **`DockerUnavailable` in `--mode docker`:** raises `DockerUnavailable` → all 3 analysts `"failed"`, CLI exits `0`, `SANDBOX_MODE=none` fallback function is **never** called (`assert called_none is False`).
6. **`trace.jsonl` completeness:** checks all 9 expected node rows (`ingest`, `plan`, `dependency`, `debt`, `security`, `join`, `enrich`, `verify`, `synthesize`) and exact statuses.
7. **Zero-token clean PR (docs-only `README.md`):** `findings == []`, `verdict == "approve"`, **zero** calls on `llm_small` or `llm_large`.

### 2. 13-Branch Exit Test & Integrity Rule (`tests/test_workflow.py`, lines 25–40 & 378–401)
All 13 toy-repo branches were hand-calculated **before** running (`_EXPECTED_13_BRANCH_VERDICTS`). Our strict evaluation rule says: **report mismatches honestly, never bend the formula to fit a test!**
- Example: `regress/ar5-god-module` produces **`approve` (`impact 11`)** because `DEBT_complexity` (`risk 1.44`) + `DEBT_untested` (`0.375`) = `1.815 < 15`. `regress/ar7-api-break` produces **`approve`** because `AR7` is deferred. Both are kept and reported honestly!

### 3. Docker Review Subset & Resource Isolation (`tests/test_docker_review.py`)
- **`use_llm=False` through real Docker containers (`--mode docker`):**
  - `regress/ar1-cycle`: **`15.9s`** (`comment`)
  - `regress/sec-secret`: **`7.4s`** (`block`)
  - `harmless/docstring`: **`7.5s`** (`approve`)
  - Zero `NOT SANDBOXED` notices, zero leaked secret strings, zero orphan containers (`_sandbox_containers_left() == []`).
- **Default unit suite (`pytest -q`):** **`161` tests in `~174s`**—100% LLM-free and Docker-free!
- **WSL Memory Incidents:** Running Docker builds/containers alongside the 7B Ollama model triggered WSL memory exhaustion earlier; raising WSL memory to **`10 GB`** in `.wslconfig`, setting **`SANDBOX_MAX_PARALLEL = 2`**, and never running Docker tests and Ollama tests at the same time keeps runs stable.

---

## 4. Deep Conceptual Question: *"Is This Really an Agent, or Just a Pipeline?"*

Your professor will almost certainly test whether you confuse a deterministic pipeline with an LLM agent. Here is the exact, honest answer grounded in **Course Ch.1, Ch.2, and Ch.5**:

1. **Where autonomy sits on Course Ch.1's spectrum ("start left"):**
   - **Our autonomy is deliberately LOW.** Python code—not an LLM—defines the 9 nodes, the parallel fan-out, and the stopping condition. The LLM never chooses which tool to run, never picks a routing edge, and never emits a verdict.
2. **What IS genuinely agentic in this system:**
   - **Specialized tool-using analysts behind typed contracts (`Ch.3`, `Ch.5`):** `dependency` (`tree-sitter` + `networkx`), `debt` (`lizard`), and `security` (`Semgrep` + entropy scanner) encapsulate domain reasoning and run inside kernel-hardened sandboxes (`D8`).
   - **Supervisor-star multi-agent orchestration (`Ch.5`):** parallel fan-out with `operator.add` state reduction, fail-isolated `@traced` partial reports (`Invariant 6`), and bounded token/wall-clock budgets (`BudgetGuard`).
   - **Verification & reflection slot (`Ch.2`):** the `verify` node is already wired (placeholder pass-through at `752b6d0`; turning into evidence-checked reflection with `max_loops=1` in Phase 5).
3. **What is NOT yet agentic (be completely honest!):**
   - **No free planning and no LLM tool-calling loop** inside analysts or triage. What would add true semi-autonomy later? Giving `triage.py` a bounded **`read_snippet(path, start, end)` tool loop (`max_turns=2`)** on `head_dir` so the LLM can inspect a caller/sanitizer function if the 30-line window isn't enough!

### 60-Second Defense Answer: *"Is this really an agent, or just a workflow?"*
> *"Professor, by Course Chapter 1 ('start left'), it is deliberately a **low-autonomy agentic workflow** rather than an autonomous ReAct loop. At commit `752b6d0`, our supervisor-star LangGraph coordinates three specialized tool-using analysts (`tree-sitter`/`networkx`, `lizard`, `Semgrep`) concurrently inside isolated Docker sandboxes, merges their findings via reducers, enforces partial-result resilience, and exposes bounded host LLM steps (`explain`, `triage`, `synthesize`) with strict schema validation.*
>
> *Where is it NOT autonomous? The LLM does not choose tools, paths, or verdicts—and Phase 4's `verify` node is still a placeholder until Phase 5 adds Chapter 2 evidence-based reflection (max 1 loop). Making the graph fixed kept cost bounded, prevented prompt injections from hijacking control flow, and gave us 100% reproducible verdicts."*

---

## 5. Honest Weaknesses of Phase 4 (Complete Summary)

1. **`verify` is a pass-through at `752b6d0`:** no reflection re-check happens yet before scoring (coming in Phase 5).
2. **Real 7B `synthesize` fallback on `sec-sql-injection`:** `llm_calls=3` fell back to `template_summary()`, meaning `qwen2.5-coder:7b` failed our strict schema guards twice (under diagnosis in Phase 5; never oversell it).
3. **Hand-chosen scoring policy weights:** `W_SEV`, `W_CAT`, `k=15` leave `ar5-god-module` at `approve` (`impact 11`) and `ar7` at `approve` (deferred), pending DEV-split evaluation/tuning.
4. **Sequential CPU latency:** CPU cold-start + LLM inference takes `~222s` when `--no-llm` isn't set, vs `~5–16s` deterministic tools-only.
5. **No free LLM tool-calling loop:** `triage` sees only one fixed 30-line window rather than requesting extra context via a bounded `read_snippet` tool.

---

## 6. Phase 4 Defense Lines (One Sentence Per Part)

| Part | Topic | One-Sentence Defense Line |
|---|---|---|
| **21** | LangGraph & `ReviewState` | *"Following Course Ch.1 ('start left') and Ch.5, we use a fixed supervisor-star LangGraph with `operator.add` on `reports`, a separate `enriched_reports` overwrite key to avoid duplication, and dual loop bounds (`loops` + `recursion_limit=25`)."* |
| **22** | Nodes & Concurrency | *"Deterministic `plan` keeps `security` active even on docs PRs, threads gated by `Semaphore(SANDBOX_MAX_PARALLEL=2)` run containers concurrently within WSL RAM limits, and `enrich` runs sequentially on the host under one shared `BudgetGuard`."* |
| **23** | Merge & Scoring | *"`dedupe_findings` and Union-Find `cluster_by_root_edge` collapse cascading alerts before a saturating code formula (`round(100*(1-exp(-total/15)))`) and hard gates compute deterministic verdicts immune to prompt injection."* |
| **24** | Synthesizer & Render | *"`_make_scoped_synth_schema` locks the Synthesizer to top-8 ID allow-lists, no links, and 3–5 sentences with `template_summary()` fallback—keeping `verdict` and `render_markdown()` table evidence 100% accurate even when a 7B model misses schema validation."* |
| **25** | CLI, Tests & Agency | *"`prreview review` and `run_review()` expose clean `B1`/`A2` switches, log all 9 nodes to `trace.jsonl`, pass 161 offline unit tests + 13/13 toy-branch checks + Docker subset parity, and embody an inspectable low-autonomy workflow by design."* |

---

## Check Questions (Answers at the bottom)

1. Why does `prreview review` exit with code **`0`** when a PR receives `verdict="block"` (like `regress/sec-secret`), and what triggers exit code **`1`** instead?
2. Look at `test_failure_policies_and_trace_and_zero_token_clean` in `tests/test_workflow.py`: what happens when `DockerUnavailable` is raised in `--mode docker`, and why must it *never* fall back to `SANDBOX_MODE=none`?
3. Explain clearly in 3 sentences what makes our Phase 4 orchestrator an **agentic workflow** vs a **pure autonomous agent**, and name one change that would move `triage` slightly further right on Course Chapter 1's autonomy spectrum.

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Exit code `0` signals that **the review tool itself succeeded** and wrote a valid `final.json`, `report.md`, and `trace.jsonl`—a `"block"` verdict is a valid *finding result*, not a software crash. Exit code `1` occurs only on operational/input errors (`IngestError`, `SandboxError`, bad SHA, invalid CLI flags).
2. Every analyst node catches `DockerUnavailable` via `@traced(..., agent=...)`, logs `"failed"` in `trace.jsonl`, returns a failed `AgentReport`, and surfaces a failure notice in `report.md` while exiting `0`. Silently falling back to `SANDBOX_MODE=none` would run untrusted PR parsers directly on the host without user consent, violating Decision D8.
3. Our Phase 4 system is a **low-autonomy agentic workflow**: Python fixes the graph edges, parallel fan-out, and stopping bounds rather than letting an LLM plan freely, while still using specialized tool-armed analysts (`tree-sitter`, `networkx`, `lizard`, `Semgrep`) behind typed contracts, partial-result handling, and bounded host LLM steps (`explain`, `triage`, `synthesize`). It is *not* an autonomous agent because no LLM chooses tools or control-flow paths. Giving `triage.py` a bounded `read_snippet(path, start, end)` tool-calling loop (`max_turns=2`) would move that step slightly right toward semi-autonomy.

</details>
