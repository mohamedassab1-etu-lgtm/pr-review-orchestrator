# Part 20 — Phase 3 Integration, CLI, Incidents, SWE-bench Results, and Defense Table

We built each piece of Phase 3 separately: Debt (`complexity.py`), Semgrep (`semgrep_runner.py`), Secrets (`secrets.py`), and host LLM steps (`llm_steps/`). This closing Phase 3 part explains how everything plugs into the Docker sandbox and CLI, our test strategy and SWE-bench smoke results, the three real WSL/Docker incidents we hit, and a complete defense-line cheat sheet for Parts 15–20.

---

## 1. Plugging Debt, Security, and `rules/` into the Docker Sandbox

### 1. In plain words + analogy
Connecting Phase 3a to Phase 1.5's Docker sandbox required only three clean updates:
1. **`AGENT_REGISTRY` (`sandbox_entry.py`, lines 26–30):** adds `"debt": analyze_debt` and `"security": analyze_security` alongside `"dependency"`.
2. **`COPY rules/ /app/rules/` (`docker/Dockerfile.sandbox`, line 11):** copies our 8 vendored Semgrep YAML rules into the container image *after* `RUN pip install` and *before* `ARG SANDBOX_HASH`.
3. **`compute_sandbox_hash` (`sandbox.py`, lines 123–127):** includes every file in `rules/` inside the 12-char SHA-256 image hash! So if you edit a single line in `rules/python_security.yaml`, `ensure_image` detects the new hash and rebuilds—and thanks to our Phase 2 layer-cache fix (`COPY rules/` sits *below* `RUN pip install`), rebuilding takes **seconds** instead of ~3 minutes!

**Note on `selftest` cut:** We kept `_check_semgrep_ok()` running `semgrep --version` (fast, offline) and cut `semgrep --validate` from `selftest`, because `semgrep --validate` timed out trying to contact external schemas inside the `--network none` container—even though `semgrep scan --config rules/` works offline in `~0.3s`!

**Analogy:** Updating a lab's rulebook (`rules/`): because the photocopy step sits near the bottom of the assembly line, editing one safety rule updates the binder in 2 seconds without rebuilding the laboratory walls (`pip install`).

### 2. The real code (`src/prreview/sandbox_entry.py`, lines 26–30; `docker/Dockerfile.sandbox`, lines 6–12)
```python
# src/prreview/sandbox_entry.py
26: AGENT_REGISTRY: dict[str, AgentHandler] = {
27:     "dependency": analyze_dependencies,
28:     "debt": analyze_debt,
29:     "security": analyze_security,
30: }
```
```dockerfile
# docker/Dockerfile.sandbox
 6: COPY docker/requirements.sandbox.txt /tmp/requirements.sandbox.txt
 7: RUN pip install --no-cache-dir -r /tmp/requirements.sandbox.txt \
 8:     && rm -f /tmp/requirements.sandbox.txt
10: COPY src/ /app/src/
11: COPY rules/ /app/rules/
```
Notice `rules_dir()` in `semgrep_runner.py` checks `Path("/app/rules")` first (inside Docker) and falls back to `<project_root>/rules` (in `--mode none` on the host).

### 3. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_sandbox.py::test_compute_sandbox_hash_changes_when_rules_change
```
Expected behavior: confirms editing a file inside `rules/` changes `compute_sandbox_hash` immediately, triggering a fast cached Docker image rebuild when needed.

### 4. What would break if we removed it
If `compute_sandbox_hash` ignored `rules/`, editing a Semgrep rule wouldn't update the cached `prreview-sandbox:latest` image—Docker would keep scanning with stale security rules!

### 5. Honest weaknesses
- `selftest` verifies `semgrep --version` rather than running a tiny offline `semgrep scan` on a 1-line rule; a malformed YAML edit in `rules/` is caught when `security` runs (or by `test_vendored_rules_single_batch_positive_and_negative`), not by `selftest`.

### 6. Defense line
*"Registering `debt` and `security` in `AGENT_REGISTRY`, copying `rules/` below `pip install`, and hashing `rules/` into `SANDBOX_HASH` lets rule edits rebuild in seconds while keeping analysers completely offline."*

---

## 2. CLI Commands (`prreview debt`, `prreview security`, `--explain`, `--triage`) & Execution Order

### 1. In plain words + analogy
`src/prreview/cli.py` shares one helper `_run_agent_cli(...)` across `prreview deps`, `prreview debt`, and `prreview security`. Look closely at the **exact order** of steps inside `_run_agent_cli`:

```
1. ingest_local(repo, base, head)          [HOST: creates base_dir & head_dir worktrees]
        |
        v
2. run_agent_sandboxed(agent_name, pr)     [DOCKER (--network none) or --mode none]
        |                                   -> returns deterministic AgentReport
        v
3. If --explain (deps) or --triage (sec):  [HOST: needs localhost:11434 + head_dir!]
     explain_dependency_findings(...)      -> reads Finding evidence only
     triage_security_findings(...)         -> reads 30-line head_dir snippet window
        |
        v
4. typer.echo(report.model_dump_json())    [STDOUT: pure JSON; logs on STDERR]
        |
        v
5. finally: cleanup_worktrees(...)         [HOST: deletes worktrees only AFTER triage!]
```

Notice why step 3 **must** sit between step 2 and step 5:
- It runs **after** Docker exits because the container has `--network none` and cannot talk to Ollama.
- It runs **before** `cleanup_worktrees` (`finally:`) because `triage_security_findings` needs `pr.head_dir` still on disk to read the 30-line snippet window!
- Also remember **Cut #1**: `prreview debt` has **no** `--explain` flag—Debt stays 100% deterministic.

**Analogy:** Unload the locked inspection van (`sandbox`), write the summary at the office desk where the phone works (`host LLM`), print the receipt (`STDOUT`), and *only then* shred the temporary folders (`--cleanup`).

### 2. The real code (`src/prreview/cli.py`, lines 160–171, 182–187)
```python
160:         report = run_agent_sandboxed(agent_name, pr, config_path=config, settings=settings)
161: 
162:         # Host-side optional LLM enrichment runs after sandboxed analysis (and before cleanup).
163:         if (explain and agent_name == "dependency") or (triage and agent_name == "security"):
164:             llm = OllamaLLM.from_settings(settings, use_large=False)
165:             budget = BudgetGuard(settings.max_tokens_per_pr, float(settings.run_timeout_s))
166:             cache = LLMCache(settings.llm_cache_dir)
167:             if explain and agent_name == "dependency":
168:                 report = explain_dependency_findings(report, llm, budget=budget, cache=cache)
169:             elif triage and agent_name == "security":
170:                 report = triage_security_findings(report, pr, llm, budget=budget, cache=cache)
```

### 3. Try it (deterministic `--mode none` without `--explain` or `--triage`)
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_debt_security_toy_repo.py::test_cli_debt_and_security_commands
```
Expected behavior: runs `prreview debt` on `regress/ar5-god-module` (`DEBT_complexity`, `DEBT_untested`) and `prreview security` on `regress/sec-sql-injection` (`SEC_sast`), confirming pure JSON on `STDOUT` and logs on `STDERR`.

### 4. What would break if we removed it
If `cleanup_worktrees` ran before `triage_security_findings`, `triage.py` would fail to read the 30-line snippet window (`"[unavailable: missing or symlink file]"`) whenever `--cleanup` was passed!

### 5. Honest weaknesses
- Creating `BudgetGuard` fresh per CLI invocation means CLI commands `deps --explain` and `security --triage` don't share one combined PR budget (Phase 4's LangGraph pipeline shares one `BudgetGuard` across the whole review!).

### 6. Defense line
*"The CLI cleanly enforces Decision D8: deterministic analysis runs inside the networkless sandbox, host-only `--explain` / `--triage` run after with `LLMCache` and `BudgetGuard`, and `--cleanup` removes worktrees only afterward."*

---

## 3. Test Strategy, 13-Branch Exit Tests, and SWE-bench Smoke Numbers

### 1. How Phase 3 is tested (`test_debt_security_toy_repo.py` & `test_security_agent.py`)
1. **Default `pytest -q` stays LLM-free and Docker-free:** All **`143`** unit tests (`docs/PROGRESS.md`) run in seconds offline using `FakeLLM`, `MockTransport`, and `--mode none`. Only explicit `-m docker` (6 tests) or `-m integration` (2 tests) touch Docker or Ollama.
2. **All 13 toy branches (`test_debt_and_security_exit_tests_all_13_toy_branches`):**
   - **Security:** `regress/sec-sql-injection` -> `{"SEC_sast"}`, `regress/sec-secret` -> `{"SEC_secret"}`, and all 11 other branches -> `set()` (0 false positives!).
   - **Debt:** `regress/ar5-god-module` -> `{"DEBT_complexity", "DEBT_untested"}`, and **all 12 other branches** -> `{"DEBT_untested"}` (because every toy branch edits 1 source file and 0 test files!).
3. **Single-batch Semgrep rule test (`test_vendored_rules_single_batch_positive_and_negative`):** Puts all 8 positive and 8 negative snippets into **one** `PRContext` instead of 16 separate tests, so Semgrep only starts **once** (`~2.5s` instead of `40s`).
4. **Docker test cut from 13 to 4 branches (`test_docker_debt_and_security_4_toy_branches`):** Running `debt` + `security` on all 13 branches in Docker + Phase 2's 13 branches + Phase 1.5 tests would launch `> 40` containers in a row and crash Docker Desktop in WSL! So Phase 3a reduced the Docker parity test to **4 representative branches** (`regress/sec-sql-injection`, `regress/sec-secret`, `regress/ar5-god-module`, `harmless/reformat`), still proving `docker_norm.model_dump_json() == none_rep.model_dump_json()`.

### 2. Recorded SWE-bench Smoke Check (2 Gold PRs, Docker Mode, No Thresholds Tuned)
- **`mwaskom__seaborn-2848`:** Debt = `DEBT_untested` (`low`) only; Security = `0` new findings.
- **`pallets__flask-5063`:** Debt = `DEBT_complexity` (`low`, `routes_command` `12 -> 18`, `+6`) + `DEBT_untested` (`low`); Security = `0` new findings (Semgrep found **1** match in `base` and **1** match in `head`, proving fingerprint diffing suppressed the pre-existing alert!).
- **Key takeaway:** **`0` findings of severity `medium` or higher** across both real gold PRs! (`DEBT_untested` fired by design because gold triples omit `test_patch`, and stays `"low"` severity.)
- **Timings:** Debt took **`~2s`** per PR in Docker; Security took **`~7s`** (`~2.5s` per Semgrep tree x 2 trees + container overhead).

---

## 4. Real-World Incidents & Cuts Made During Phase 3

These three incidents happened while building and testing Phase 3—knowing *why* they happened shows real systems engineering maturity at your defense:

1. **Docker Desktop dropping out of WSL under load:**
   - *What happened:* Running 43 ephemeral containers back-to-back in one `pytest -m docker` session caused Docker Desktop's WSL2 backend to exhaust resources and disconnect twice.
   - *Fix:* Run Docker test files one at a time, and cut the Phase 3 Docker parity test from 13 branches to 4 representative branches (`_DOCKER_SUBSET_BRANCHES`).
2. **Loading the 7B model crashing the WSL VM three times:**
   - *What happened:* `qwen2.5-coder:7b` needs several GB of RAM to stay loaded in memory (`ollama serve`). Under Windows WSL2's default memory cap, loading the 7B model alongside VS Code/Docker triggered Out-Of-Memory (OOM) VM crashes.
   - *Fix:* Raise the WSL memory limit in `.wslconfig` and run **one model/heavy job at a time** (never run Docker tests and Ollama tests simultaneously!).
3. **`pytest` error `"temporary directory not owned by the current user"`:**
   - *What happened:* `pytest` stores session temp folders in `/tmp/pytest-of-mohamed/`. A previous run created `/tmp/pytest-of-mohamed` owned by `root`, so normal user `mohamed` couldn't reuse it (`PermissionError` / ownership check).
   - *Fix:* Delete `/tmp/pytest-of-mohamed` so `pytest` recreates it owned by `mohamed`.
4. **Cuts applied (`docs/PROGRESS.md`):**
   - Removed `semgrep --validate` (`rules_ok`) from `selftest` (hung offline inside `--network none`; actual scanning works offline in `0.3s`).
   - Reduced `test_docker_debt_and_security` from 13 branches to 4 branches (all 13 still tested in-process!).

---

## 5. Honest Weaknesses Across All of Phase 3

1. **Debt:** `DEBT_untested` is file-level only (never checks coverage and fires on every gold SWE-bench PR); `MAX_DISTRIBUTION_FILES = 300` takes alphabetical prefix; same-file function renames appear as `is_new = True`; cyclomatic complexity doesn't separate nesting depth.
2. **Security:** Only 8 vendored Semgrep rules (narrower than `p/python`); double-scan runs Semgrep twice (`~5s`) on modified files; `secrets.py` misses unquoted/unnamed secrets and can false-positive on high-entropy test fixtures; `base_secret_ids` uses a `set` so duplicating an identical secret in the same file is suppressed.
3. **LLM Steps:** Downgrade-only prevents raising severity, **yet still lets a tricked model mute a real `SEC_sast` finding to `"info"` via `false_positive`**; `qwen2.5-coder:7b` (~3 tok/s) never output `false_positive` in live probes (so `A2` ablation may show zero gain); only 3 live injection probes were tested; `template_explanation` has a minor key-name mismatch for `AR2`/`AR3` (`source_layer` vs `layers`).

---

## 6. Phase 3 Defense Lines (One Sentence Per Part)

| Part | Topic | One-Sentence Defense Line |
|---|---|---|
| **15** | Debt Detector | *"We measure per-function CCN/NLOC/params with `lizard`, qualify methods using `tree-sitter` class spans so decorators don't break matching, and compare changed functions against repo-relative `p90`/`p95` base percentiles with an `ABS_FLOOR=10` and `MIN_DELTA=5`."* |
| **16** | Semgrep SAST | *"Because `.git` is absent inside the sandbox, we scan changed `.py` files in both `base` and `head` using 8 offline vendored rules, diff multiset fingerprints `(rule_id, canonical_path, disk_snippet)`, and harden subprocesses with `./` targets and `killpg` timeouts."* |
| **17** | Secret Scanner | *"We scan added lines across all text files using a stripped-line multiset plus `base_secret_ids` deduplication, gate generic assignments with Shannon entropy `>= 3.5` (exempting AWS key patterns from placeholder filters), and redact every hit to `first4****` before any finding or prompt sees it."* |
| **18** | Host LLM Steps | *"Deterministic tools run first inside Docker; only non-empty reports trigger bounded host-side `explain` (`<=8` in 1 call) or `triage` (`<=3` `SEC_sast` only), using constrained `extra='forbid'` JSON schemas, secret redaction, caching, and deterministic template fallbacks."* |
| **19** | Prompt Injection | *"We separate untrusted code via tag-escaped `<untrusted>` blocks, keep PR titles/descriptions and secrets out of prompts, prove all 16 attack families against a worst-case malicious `FakeLLM`, and openly pair our downgrade-only policy with preserved Semgrep evidence and Phase 4's Verifier."* |
| **20** | Phase 3 Integration | *"Debt and Security share the exact same `AGENT_REGISTRY` sandbox contract (`docker` == `none`), achieve 13/13 toy accuracy and 0 `>= medium` false positives on 2 real SWE-bench PRs, and stay lightweight by cutting `semgrep --validate` offline and scoping heavy Docker parity tests to 4 branches."* |

---

## Check Questions (Answers at the bottom)

1. Why must `cli.py` run `triage_security_findings` **after** `run_agent_sandboxed` exits, yet **before** `cleanup_worktrees` runs?
2. Why was `semgrep --validate` removed from `prreview sandbox selftest`, and why was `test_docker_debt_and_security` cut from 13 branches to 4?
3. Look at the SWE-bench smoke check: why did `pallets__flask-5063` produce `0` new security findings even though Semgrep matched `1` issue in `head`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. It must run **after** the container exits because the sandbox uses `--network none` and cannot reach Ollama on `localhost:11434`. It must run **before** `cleanup_worktrees` because `triage_security_findings` reads the 30-line code window directly from `pr.head_dir` on disk.
2. `semgrep --validate` timed out trying to reach external networks inside the `--network none` container (even though `semgrep scan` with vendored rules works offline in `0.3s`). Running `debt` + `security` on all 13 branches in Docker launched too many consecutive containers (43+ in a row), causing Docker Desktop in WSL to drop out under load, so the Docker parity check was scoped to 4 representative branches while all 13 still run in-process.
3. Because Semgrep also matched that exact same pre-existing issue (`1` match) in `base`. The double-scan multiset fingerprint diff subtracted `1 - 1 = 0`, confirming it was pre-existing in `base` rather than introduced by the PR (Invariant 3).

</details>
