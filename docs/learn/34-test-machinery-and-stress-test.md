# Part 34 — One-Shot TEST Machinery (`test_runs.jsonl`, Clean Tree, Suite Script) and the Verifier Stress Test

By `dev-freeze`, all threshold decisions on DEV were done. Before unlocking the **sealed 24-example TEST split**, Phase 6.5 built strict reproducibility guardrails (`eval/run_benchmark.py` + `eval/run_test_suite.sh`) so TEST runs once from a clean, tagged commit—plus a deterministic **Verifier stress test** (`eval/stress_verifier.py`) proving the Verifier rejects corrupted claims even though `B3 == A1` on clean DEV.

> **Safety reminder:** Never execute `eval/run_test_suite.sh`, `eval/run_benchmark.py --split test`, or edit `eval/datasets/test_runs.jsonl`. We inspect everything read-only at `dev-freeze`.

---

## 1. Why TEST Runs Once, the `started`/`completed` Ledger, and Drift Locks

### 1. In plain words + analogy
Why can't you run `--split test`, spot a surprise bug, fix a line of Python, and run `--split test` again?
Because the moment your code edits react to TEST outcomes, **TEST leaks into your design decisions**—turning your unseen test bench into another tuned DEV set!

So Phase 6.5 built a cryptographic ledger (**`eval/datasets/test_runs.jsonl`**) inside `_enforce_test_guard()` (`eval/run_benchmark.py`, lines 94–194):
1. Running `--split test` requires passing **`--final`** explicitly (`line 110`).
2. Before processing PR #1, it records a **`status="started"`** line locking three hashes: **`git_commit`**, **`manifest_hash`**, and **`config_hash`** (`lines 164–174`).
3. Every finished PR flushes to `results.jsonl`. Only after all 24 examples finish cleanly does `_mark_test_completed()` write **`status="completed"`**.
4. **Resume vs Refuse:**
   - If `status="completed"` exists for `config_name` → **REFUSED permanently** (`"already completed"`).
   - If only `status="started"` exists (e.g., WSL OOM crashed mid-run) → **resumes**, skipping finished PRs in `results.jsonl`, **ONLY IF `git_commit`, `manifest_hash`, AND `config_hash` all match bit-for-bit**! Any single-byte drift refuses immediately!
   - Also verifies `manifest_hash` matches every earlier TEST entry so all configs evaluate the exact same 24 PRs.

**Analogy:** A tamper-evident sealed ballot box with a serial seal (`git_commit + manifest_hash + config_hash`). If power goes out while counting ballots (`status="started"`), an auditor can resume counting the exact same box—but once sealed (`"completed"`), or if any seal hash changes, the lock refuses to reopen.

### 2. The real code (`eval/run_benchmark.py`, lines 138–161)
```python
138:     matching = [e for e in entries if e.get("config_name") == config_name]
139:     if matching:
140:         if any(e.get("status") == "completed" for e in matching):
141:             raise RuntimeError(f"Refusing duplicate TEST run: config {config_name!r} already completed in {ledger_path}")
144:         prev = matching[-1]
145:         if prev.get("git_commit") != git_commit:
146:             raise RuntimeError(f"Cannot resume TEST {config_name!r}: commit mismatch ...")
150:         if prev.get("manifest_hash") != manifest_hash:
151:             raise RuntimeError(f"Cannot resume TEST {config_name!r}: manifest hash mismatch ...")
155:         if prev.get("config_hash") != config_hash:
156:             raise RuntimeError(f"Cannot resume TEST {config_name!r}: config hash mismatch ...")
160:         # Status was 'started' at identical commit, manifest hash, and config hash -> resume.
161:         return
```

### 3. Try it (Simulated Crash Test — Offline Unit Test)
```bash
git show dev-freeze:tests/test_b0_and_test_guard.py | sed -n '220,306p'
```
*(Or in your virtualenv: `pytest -q tests/test_b0_and_test_guard.py::test_runner_resumability_and_test_guard`.)*
Expected output: simulates a `KeyboardInterrupt` crash after example #1, verifies changing `config_hash` refuses resume, proves exact-hash resume skips example #1 cleanly and marks `["started", "completed"]`, and refuses any 3rd run.

### 4. What would break if we omitted the `started`/`completed` split
If the ledger recorded the run *before* starting (without `"completed"`), a WSL memory crash at PR #18 would lock you out forever from finishing PRs #19–#24! Recording `started` + hashes lets legitimate crashes resume safely without allowing code drift.

### 5. Honest weaknesses
- Because `test_runs.jsonl` is just a local text file in Git, someone with shell access *could* delete lines manually—it enforces scientific discipline against accidental re-runs, not cryptographic DRM.

### 6. Defense line
*"`_enforce_test_guard` locks `--split test` behind `--final` and a two-phase `started`/`completed` ledger pinned by `git_commit`, `manifest_hash`, and `config_hash`, permitting crash recovery at identical hashes while permanently blocking duplicate or drifted TEST runs."*

---

## 2. Artifact-Scoped Clean-Tree Guard & `eval/run_test_suite.sh`

### 1. In plain words + analogy
Before running `--split test`, `_list_dirty_files()` (`eval/run_benchmark.py`, lines 43–76) runs `git status --porcelain -uall` and **refuses** if *any* modified or untracked file exists—**ignoring ONLY three expected TEST output paths**:
- `reports/`
- `eval/results/`
- `eval/datasets/test_runs.jsonl`

**Why that specific whitelist (`test_real_git_repo_ignores_test_artifacts_and_refuses_untracked_files`)?**
Because running Config 1 (`b1`) writes `reports/eval/` and `test_runs.jsonl`! A naive `git status --porcelain` check would immediately block Config 2 (`a2`) as "dirty"! Meanwhile, if *any* source file or stray debug script (`stray_debug.py`) is modified or untracked, Config 2 fails immediately listing the offending file(s).

**How `eval/run_test_suite.sh` orchestrates all 5 configs (`--dry-run` + RAM guard):**
1. **`--dry-run`:** prints the exact execution plan, `COMMIT`, `MANIFEST_HASH`, `TREE_GUARD`, `COMPLETED_LEDGER`, and `free -h` without executing or writing anything.
2. **Cheapest-first order:** **`b1` → `a2` → `a1` → `b3` → `b0`** (`no_llm` configs first, 15–20 minute `b0` last!).
3. **WSL memory protection:** runs `ollama stop qwen2.5-coder:7b` before `no_llm` steps to free RAM, and calls `wait_for_ram()` checking `/proc/meminfo` `MemAvailable >= 3072 MB` (up to `5` retries of `60s`) before every LLM config (`a1`, `b3`, `b0`).
4. **Fault tolerance + trace:** logs stdout+stderr to `reports/eval/test_suite.log`, uses `set +e` around each config so one failure logs a warning and still runs the remaining configs, and finishes with `eval/report.py --final` at tag **`dev-freeze`**.

### 2. The real code (`eval/run_benchmark.py`, lines 43–52; `eval/run_test_suite.sh`, lines 24–29, 92–107)
```python
# eval/run_benchmark.py
 43: _ALLOWED_DIRTY_PREFIXES = ("reports/", "eval/results/")
 44: _ALLOWED_DIRTY_EXACT = frozenset({"reports", "eval/results", "eval/datasets/test_runs.jsonl"})
 47: def _is_allowed_test_artifact(rel_path: str) -> bool:
```
```bash
# eval/run_test_suite.sh
 24:   "b1:eval/configs/b1.yaml:$MODE:no_llm:~1.5 min"
 25:   "a2:eval/configs/a2.yaml:$MODE:no_llm:~1.5 min"
 26:   "a1:eval/configs/a1.yaml:$MODE:llm:~2 min"
 27:   "b3:eval/configs/b3.yaml:$MODE:llm:~3 min"
 28:   "b0:eval/configs/b0.yaml:none:llm:~15-20 min"
```

### 3. Try it (Safe Read-Only Dry Run Inspection)
```bash
git show dev-freeze:eval/run_test_suite.sh | sed -n '1,77p'
```
*(Or in your virtualenv: `pytest -q tests/test_b0_and_test_guard.py::test_real_git_repo_ignores_test_artifacts_and_refuses_untracked_files`.)*
Expected output: prints the `CONFIGS` order and `--dry-run` inspection block, confirming `DRY_RUN=1` exits `0` without writing anything.

### 4. What would break if we removed the `MemAvailable >= 3072 MB` guard or artifact whitelist
Without the 3 GB RAM wait and `ollama stop`, launching 24 Ollama calls right after previous tools could trigger another WSL VM OOM crash mid-TEST! Without the artifact whitelist, Config #2 (`a2`) would crash immediately because Config #1 (`b1`) created `reports/eval/`.

### 5. Honest weaknesses
- Note `eval/run_test_suite.sh` runs `a1` (`no_verify`), `b3`, and `b0` with `triage`/`Ollama` on `--mode none` by default (`MODE=none`), meaning Docker isolation is verified by the dedicated `@pytest.mark.docker` tests rather than inside the 24-PR TEST sweep.

### 6. Defense line
*"The clean-tree guard blocks any modified or untracked source file while whitelisting only `reports/`, `eval/results/`, and `test_runs.jsonl` across sequential configs, while `run_test_suite.sh` executes cheapest-first (`b1 -> a2 -> a1 -> b3 -> b0`) under an explicit `3,072 MB` RAM check and `--dry-run` safety flag."*

---

## 3. Verifier Tamper Stress Test (`eval/stress_verifier.py`)

### 1. In plain words + analogy
Remember from Part 33: on clean DEV, **`B3 == A1`** (`11/11` verifiable findings confirmed by the Verifier, `0` dropped). A critical professor will immediately ask: *"If `B3` and `A1` got the exact same score on DEV, how do you know your Verifier actually catches broken claims instead of rubber-stamping everything?"*

To answer that honestly without touching TEST or calling any LLM, **`eval/stress_verifier.py`** took the real confirmed DEV findings from `b1_tools_only_dev` and **corrupted (`tampered`)** each verifiable finding in **4 systematic ways** (`30` total tampered findings):

| Tamper Mode | How the real finding is corrupted | `N` | `B3` Verifier Dropped | Wrongly Confirmed | `A1` (`verify=False`) Kept |
|---|---|---:|---:|---:|---:|
| `a_shift_line_plus_20` | Shift `start_line` and `end_line` by `+20` lines | `10` | **`10` (`100%`)** | `0` | `10` (`100%`) |
| `b_wrong_target_edge` | Replace target module `v` with a different real repo module | `8` | **`8` (`100%`)** | `0` | `8` (`100%`) |
| `c_mismatch_semgrep_rule` | Swap `rule_id` (`py-sql-injection` → `py-pickle-loads`, etc.) | `2` | **`2` (`100%`)** | `0` | `2` (`100%`) |
| `d_wrong_existing_file` | Replace `location.path` with a different existing `.py` file | `10` | **`10` (`100%`)** | `0` | `10` (`100%`) |
| **Total** | All 4 tamper vectors combined | **`30`** | **`30` (`100%`)** | **`0`** | **`30` (`100%`)** |

**Result:** **`30 / 30` (`100.0%`) contradicted and dropped**, **`0` wrongly confirmed** — whereas **`A1` (`verify=False`) kept `30 / 30` (`100.0%`) false claims in the final report!**

**Analogy:** Testing a hospital blood-check verifier (`verify_node`). In a healthy batch of patients (`DEV`), it passes all 11 samples (`11/11 confirmed`). To prove the machine isn't broken, you deliberately mislabel 30 sample vials (wrong patient chart, wrong room number, wrong test tube) — and verify the scanner catches **30/30** mismatches!

### 2. The real code (`eval/stress_verifier.py`, lines 85–142)
```python
 85:     if tamper_kind == "a_shift_line_plus_20":
 86:         old_start = finding.location.start_line or 1
 88:         return finding.model_copy(update={"location": ... start_line=old_start + 20 ...})
 96:     if tamper_kind == "b_wrong_target_edge":
105:         alt = _pick_alternate_module(head_dir, source_roots, u, {v})
...
122:     if tamper_kind == "c_mismatch_semgrep_rule":
130:         alt_rule = _ALT_SEMGREP_RULES.get(rid)
...
137:     if tamper_kind == "d_wrong_existing_file":
138:         alt_rel = _pick_alternate_file(head_dir, source_roots, finding.location.path)
```

### 3. Try it (Unit Test on Tampering Logic Only)
```bash
git show dev-freeze:tests/test_eval_metrics.py | sed -n '387,420p'
```
*(Or in your virtualenv: `pytest -q tests/test_eval_metrics.py::test_stress_verifier_tamper_modes_all_drop_wrongly_confirmed_is_zero`.)*
Expected output: checks lines shifted `+20`, swapped target module edge, and alternate existing file generated deterministically on a tiny fixture.

### 4. What would break if we didn't run the stress test
At the defense, showing `B3 - A1 = +0.000` on DEV without `verifier_stress.md` makes the Verifier look untested—`stress_verifier.py` supplies empirical evidence that `verify_node` genuinely rejects mismatched lines, targets, rules, and files.

### 5. Honest weaknesses (State these 3 caveats explicitly!)
1. **Crude mutations:** shifting by `+20` lines or picking an unrelated file is easy to contradict compared to subtle real-world off-by-one or semantic aliasing bugs.
2. **Tiny `N` for rule mismatches:** only **`N = 2`** `SEC_sast` findings existed in DEV positives (`c_mismatch_semgrep_rule` = `2/2`).
3. **Scope of proof:** this proves the Verifier accurately rejects **ungrounded / fabricated locations, edges, and rule IDs**—it does *not* prove it catches real logic false positives (e.g., safe sanitized code matched by a coarse Semgrep rule) or `not_applicable` categories (`AR4`, `AR3`, `SEC_secret`).

### 6. Defense line
*"Because `B3 == A1` on clean DEV, `stress_verifier.py` proves the Verifier isn't a rubber stamp: it contradicts and drops `30/30` tampered DEV claims across line shifts, wrong edges, mismatched rules, and wrong files (`0` wrongly confirmed vs `30/30` kept by `A1`), while we openly note the tampers are syntactic grounding checks rather than subtle semantic flaws."*

---

## Check Questions (Answers at the bottom)

1. Why does `_enforce_test_guard` record **both** `"started"` and `"completed"` statuses in `test_runs.jsonl` alongside `git_commit`, `manifest_hash`, and `config_hash`?
2. Look at `_list_dirty_files()`: why must the clean-tree check explicitly whitelist `reports/`, `eval/results/`, and `eval/datasets/test_runs.jsonl` while blocking everything else (even untracked files)?
3. What does the `30/30` score in `verifier_stress.md` actually prove—and what are **two** things it explicitly does *not* prove?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Writing `"started"` first lets a run that crashed mid-way (e.g., WSL OOM) **resume** cleanly on unfinished PRs—**only if** `git_commit`, `manifest_hash`, and `config_hash` are all bit-for-bit identical (no code or config drift!). Once all 24 examples finish, `"completed"` locks that config permanently against any duplicate TEST run.
2. Config 1 (`b1`) creates output files inside `reports/eval/` and appends to `test_runs.jsonl` while running; if those paths weren't whitelisted, Config 2 (`a2`) would immediately fail the clean-tree check. Conversely, any uncommitted edit or stray untracked file (`stray_debug.py`) still aborts the suite immediately.
3. It proves the Verifier reliably catches **fabricated or corrupted factual claims** (shifted `+20` lines, wrong target module, mismatched Semgrep rule ID, wrong existing file), dropping `30/30` vs `0/30` dropped by `A1`. It does **not** prove catching subtle semantic errors (e.g., whether a matched Semgrep call was already sanitized upstream) nor `not_applicable` categories (`AR4`, `AR3`), and `c_mismatch_semgrep_rule` only tested `N=2` cases.

</details>
