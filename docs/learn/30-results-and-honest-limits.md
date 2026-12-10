# Part 30 — Reading the B1 DEV Results Like a Scientist, Honest Limits, and Defense Prep

In Part 29, we built the metric formulas and resumable runner (`eval/metrics.py` & `eval/run_benchmark.py`). Now let's sit down like real researchers and read our **Phase 5c `B1` (`tools-only`, `use_llm=False`, `verify=False`, `--mode none`) DEV-split numbers** (`24` examples, `0` errors at commit `0ff688d`)—celebrating what works, confronting what failed, diagnosing open questions without covering anything up, and preparing your 5-minute evaluation presentation.

---

## 1. Reading the `B1` DEV Results Honestly (`0ff688d`)

### 1. Headline Numbers & Per-Type Breakdown (`eval/results/b1_tools_only_dev.md`)

| Metric | Recorded B1 DEV Value | What it tells us |
|---|---:|---|
| Examples / Errors | `24` / `0` | Clean completion across all 24 DEV PRs |
| **Micro P / R / F1** | `0.478 / 0.786 / 0.595` (`95% CI [0.350, 0.789]`) | Recall is solid (`11/14`), **Precision hurts** from `12` FPs (`10` `AR4` + `2` `AR1`) |
| **Macro P / R / F1** | `0.933 / 0.806 / 0.836` | Across labeled targets alone, F1 is strong (`0.836`) |
| `fp_per_negative` (`>= medium`) | `0.500` (`95% CI [0.167, 0.818]`) | **`5` FPs across `10` negative PRs** (every single one is `AR4_blast_radius`!) |
| `debt_untested_neg_rate` | `1.000` | `10/10` negatives hit `DEBT_untested` (`low`) by design (reported separately) |
| `hit@3` | `0.786` (`11/14`) | Every true finding we detected ranked inside the top 3 |
| **Verdict accuracy** | `0.958` (`23/24`, `CI [0.875, 1.000]`) | Looks high **only because controls permit `approve_or_comment`**! |
| **Impact-score `ROC-AUC`** | **`0.889`** (`0.8893`) | Scores rank positive regressions well above controls |
| **Latency `p50` / `p95`** | **`3.75s` / `4.45s`** (`0` LLM calls) | Very fast deterministic baseline (`--mode none`) |

| Category | `TP` | `FP` | `FN` | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `AR1_cycle` | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| `AR2_layer_violation` | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 |
| `AR3_coupling` | 2 | 0 | 0 | **1.000** | **1.000** | **1.000** |
| `AR6_bypass` | 1 | 0 | 1 | 1.000 | 0.500 | 0.667 |
| `SEC_sast` | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 |
| `SEC_secret` | 1 | 0 | 0 | **1.000** | **1.000** | **1.000** |
| **Table sum vs Micro** | **11** | **2** *(+10 `AR4` extra = **12**)* | **3** | *(micro `0.478`)* | *(micro `0.786`)* | *(micro `0.595`)* |

### 2. What is GOOD vs What is WEAK
- **What works well:** `AR3_coupling` (`1.000`), `SEC_secret` (`1.000`), `AR2`/`AR6`/`SEC_sast` zero false positives on clean code (`1.000` precision!), fast deterministic runtime (`p50 = 3.75s`), and strong `ROC-AUC = 0.889`.
- **What is weak:** Micro Precision (`0.478`) and `fp_per_negative = 0.500` because `AR4_blast_radius` fires `medium`/`high` on **`10` of `24` PRs**!

---

## 2. Example-by-Example Error Dump (`FN = 3`, `FP = 12` across `10` PRs)

### 1. The 3 False Negatives (`FN = 3`)
1. **`sec_sast_05_flask`** (`src/flask/app.py`, `template_id = ctrl_sast_os_popen`):
   - **Diagnosis:** **Expected miss by design.** Remember `ctrl_sast_os_popen` is our deliberate circularity control (`os.popen` absent from our 8 vendored rules in `rules/python_security.yaml`). Missing it proves our benchmark measures real coverage limits instead of circularly padding recall to `1.0`!
2. **`ar2_layer_violation_03_flask`** (`src/flask/templating.py`, expected edge `flask.templating -> flask.views`):
   - **What happened:** Instead of `AR2_layer_violation`, our Dependency Analyst reported **`AR1_cycle` (`high`)** (+ `AR4_blast_radius` `high`)! Remember `merge.py` prioritizes `AR1_cycle` over `AR2` on the same edge—while `eval/oracle.py` saw **no cycle** when accepting this injection!
3. **`ar6_bypass_03_flask`** (`src/flask/wrappers.py`, expected edge `flask.wrappers -> flask.logging`):
   - **What happened:** Same exact pattern! Our analyser emitted **`AR1_cycle` (`high`)** (+ `AR4`) instead of `AR6_bypass`, while `eval/oracle.py` saw **no cycle**!
   - **OPEN QUESTION (Phase 6 Investigation — Do NOT guess who is right!):** Why did `analyze_dependencies` find a cycle in Flask on both PRs while `eval/oracle.py` found zero cycles?
     - *Hypothesis A (`resolve.py` bug):* our detector over-resolved or mis-attributed an import edge inside Flask (e.g., wildcard re-export or package resolution), hallucinating a fake cycle.
     - *Hypothesis B (`oracle.py` bug):* a real transitive return cycle *did* exist in Flask (`views -> ... -> templating`), and `eval/oracle.py`'s lightweight resolver missed an edge when validating the mutation!
     - *What settles it:* inspecting the exact `cycle_path` nodes stored in `AR1_cycle:9abf735f81091c29` (`final.json`) and checking every edge manually against Flask's source files (`head_dir`).

### 2. The 12 False Positives (`2` `AR1` + `10` `AR4`)
- **`2` `AR1_cycle` FPs:** The exact same two `flask` cases (`ar2_layer_violation_03_flask` and `ar6_bypass_03_flask`) tied to the open `resolve.py` vs `oracle.py` question above.
- **`10` `AR4_blast_radius` FPs (across 10 PRs):** Fired on 5 positives (`ar1_03_flask`, `ar1_04_flask`, `ar2_03_flask`, `ar6_03_flask`, `sec_sast_05_flask`), 2 neutral controls (`ctrl_docstring_02_flask` in `testing.py`, `ctrl_rename_var_02_flask` in `ctx.py`), and 3/4 DEV gold SWE-bench PRs (`seaborn-2848`, `flask-4992`, `flask-5063`)!
  - **Root cause (first flagged in Phase 2!):** `AR4` fires whenever a modified file has `len(ancestors(g_head, m)) / N >= 0.30` (`max_blast_radius_ratio`)—even if you only fixed a typo in a docstring (`testing.py`) or renamed a local variable (`ctx.py`) without adding any incoming edge!

---

## 3. Metric-Definition Fixes, Rules of the Game, and Ablation Expectations

### 1. Metric-Definition Issues Spotted (Fix BEFORE Any Tuning!)
Notice two reporting bugs revealed by `0ff688d`:
1. **Unreconciled `FP` totals:** The Per-Type table sums to `FP = 2`, while Headline Micro Precision (`11 / 23 = 0.478`) uses `FP = 12` (`2 + 10` `AR4` extra FPs). Phase 6 adds an explicit `"Other categories (AR4, ...)"` row to the Per-Type table so every reader sees `2 + 10 = 12` add up transparently!
2. **Strict vs cluster-aware matching:** When `merge.py` collapses an `AR1` + `AR2` edge into one `AR1` card carrying `Evidence(kind="cluster", data={"members": [...]})`, strict category matching counts both `1` `FN` (`AR2`) and `1` `FP` (`AR1`). Defining exact metric rules **before** touching thresholds avoids hindsight cherry-picking.

### 2. Rules of the Game Going Forward (Strict Scientific Hygiene)
1. **Step 1 — Fix oracle/metric reporting definitions first** (Phase 6), while still looking ONLY at DEV.
2. **Step 2 — Tune strictly on DEV only** (at most 2–3 documented changes, such as fixing `AR4` gating/weight, using a pre-stated rule like *"maximize DEV Micro F1 without losing Recall"*).
3. **Step 3 — Freeze code and run TEST (`24` PRs) ONCE per final config (`B1`, `B3`, `A1`, `A2`)** from a clean git tree with `--final` + `test_runs.jsonl`—never tune after seeing TEST results!

### 3. What Ablations `A1` and `A2` Can and Cannot Show
- **Ablation `A2` (`no_triage` vs `B3`):** Remember in Phase 3b live tests, `qwen2.5-coder:7b` returned `true_positive` on all tested alerts and never output `false_positive`. Therefore `B3` and `A2` may score **identically**—and **reporting a negative/zero-difference ablation result is completely legitimate science**, showing small local 7B triage adds latency without changing `SEC_sast` precision.
- **Ablation `A1` (`no_verify` vs `B3`):** Because `AR4_blast_radius` is `not_applicable` in `verifier.py`, **`verify=True` cannot drop any of the `10` `AR4` false positives!** `A1` measures `grounding_rate` and cross-tool confirmation on `AR1`/`AR2`/`AR6`/`SEC_sast`/`DEBT_complexity`, *not* `AR4` suppression.

---

## 4. How to Present the Evaluation in 5 Minutes (Defense Script Outline)

1. **Minute 1 — Problem & Non-Circular Setup (`D7`):** *"Public PR datasets lack architectural regression labels, and using our detector to label PRs would be circular. So we built a 48-PR stratified mutation benchmark across `flask`, `requests`, `seaborn`, and `toy`, checked by an AST-independent oracle (`test_import_independence_guard`), with 40% deliberate `SEC_sast` circularity controls and a sealed 24/24 DEV/TEST split."*
2. **Minute 2 — Metrics & Statistical Honesty:** *"We match strictly on `(category, path, edge)` at `>= medium`, separate `DEBT_untested`, and compute Micro/Macro F1, `hit@3`, tie-averaged `ROC-AUC`, `fp_per_negative`, and 1,000-resample 95% bootstrap CIs (`n=24` gives wide bands, so we require paired bootstrap diffs)."*
3. **Minute 3 — `B1` Tools-Only DEV Baseline (`0ff688d`):** *"On 24 DEV PRs (`0` errors, `p50=3.75s`), `AR3` and `SEC_secret` score `1.00`, Macro F1 is `0.836`, and `ROC-AUC` is `0.889`—while Micro F1 drops to `0.595` because `AR4` generates `10` false positives (`0.500` FP/neg)."*
4. **Minute 4 — Honest Error Analysis:** *"Of the 3 FNs, 1 is our expected `os.popen` circularity control, and 2 in Flask expose an open `resolve.py` vs `oracle.py` discrepancy under Phase 6 investigation; `verdict_accuracy=0.958` masks `AR4` noise because controls allow `approve_or_comment`."*
5. **Minute 5 — Next Steps (`Phase 6` & Ablations):** *"We fix metric reconciliation first, address `AR4` strictly on DEV, then run `B1`/`B3`/`A1`/`A2` once on the frozen TEST split with `--final` ledger locking."*

---

## 5. Complete Threats-to-Validity Summary & Defense Lines Table (Parts 26–30)

**Threats to Validity:**
1. Synthetic fault injections (`40/48`), paired with `8` unmodified gold SWE-bench PRs.
2. Small split sizes (`24 DEV` / `24 TEST`), giving wide 95% bootstrap CIs (`[0.350, 0.789]`).
3. Host imbalance (`pallets/flask` is `16/48` examples = one-third).
4. Minimal hand-defined 4-layer YAML configs on real repos (`flask`/`requests`/`seaborn`).
5. Zero labeled `AR4_blast_radius` positives in the manifest (tested only as FPs).
6. Common-mode/oracle bug risk (`resolve.py` vs `oracle.py` open discrepancy on 2 Flask PRs).

| Part | Topic | One-Sentence Defense Line |
|---|---|---|
| **26** | Deterministic Verifier | *"Independent cross-tool re-checks (`ast`, single-rule `semgrep`, `radon` non-contradictory) enforce keep/downgrade/drop in Python code inside the sandbox—zero extra CPU LLM cost or injection surface."* |
| **27** | Principles & Oracle | *"Our benchmark avoids circularity via an import-guarded stdlib `ast` oracle, 40% deliberate `SEC_sast` circularity controls, and a frozen 50/50 stratified DEV/TEST split."* |
| **28** | Generator & Manifest | *"Git plumbing with `2026-12-01T12:00:00Z` timestamps generates byte-identical `inj/<id>` SHAs, resampling against `oracle.py` so every positive injects one unambiguous fault."* |
| **29** | Metrics & Runner | *"Strict `(category, file, edge)` matching, 1,000-resample paired bootstrap CIs, crash-resumable `results.jsonl`, and a single-run `--final` TEST ledger keep evaluation rigorous under WSL constraints."* |
| **30** | Results & Honest Limits | *"B1 DEV proves `p50=3.75s`, `ROC-AUC=0.889`, and `0.836` Macro F1 while transparently diagnosing `10` `AR4` false positives, `1` expected `os.popen` miss, and `2` open Flask cycle questions before touching TEST."* |

---

## 6. The 5 Hardest Questions the Professor Could Ask (and Honest Answers)

1. **"If you created the bugs yourself (`make_injections.py`), isn't your high Macro F1 (`0.836`) just measuring how well your test matches your own generator?"**
   - *Answer:* "That's the circularity risk, Professor, which is why we built three guards: `test_import_independence_guard` prevents the generator/oracle from importing any detector; 40% of `SEC_sast` injections are `ctrl_sast_aliased_subprocess` and `ctrl_sast_os_popen` that our rules miss (indeed, `sec_sast_05_flask` was an expected FN!); and 8 of 20 negatives are completely unmodified real SWE-bench PRs."
2. **"Why is Verdict Accuracy `0.958` while Micro Precision is only `0.478`? Are you hiding false positives behind `verdict_accuracy`?"**
   - *Answer:* "Good catch—we explicitly highlight this in our analysis! Clean controls permit `approve_or_comment`, and `AR4_blast_radius` only raises the verdict to `comment`. So 10 noisy `AR4` alerts crush Micro Precision to `0.478` while barely moving `verdict_accuracy`. That's why we always report `fp_per_negative = 0.500` right alongside it."
3. **"Your `AR4` detector fired on 10 of 24 PRs, including docstring edits and 3 gold PRs. Why wasn't it fixed before running B1?"**
   - *Answer:* "Because Phase 2/4 only spotted the hint on 2 SWE-bench triples, and our rule (`DECISIONS.md` & `EVALUATION.md`) strictly forbids tuning thresholds until the DEV split exists. Now that B1 DEV quantified `AR4`'s exact `10`-FP impact, Phase 6 can tune `AR4` on DEV cleanly before touching TEST."
4. **"Why did `ar2_layer_violation_03_flask` and `ar6_bypass_03_flask` report `AR1_cycle` when your oracle swore they didn't create cycles? Which one is buggy?"**
   - *Answer:* "Right now that is an honest open question under Phase 6 investigation: either our detector (`resolve.py`) resolved a spurious import edge in Flask, or our oracle (`eval/oracle.py`) missed a real transitive cycle edge when accepting the injection. We will inspect the exact recorded `cycle_path` against Flask's AST rather than guessing."
5. **"Your 95% confidence interval for Micro F1 spans `[0.350, 0.789]`—isn't `n=24` too small to prove anything statistically?"**
   - *Answer:* "Yes, for subtle differences between two configs (`B3` vs `A1` or `A2`), `n=24` has low statistical power unless effect sizes are large—which is exactly why `eval/metrics.py` uses `paired_bootstrap_diff` on matched PR IDs and why our evaluation protocol explicitly commits to reporting negative/null ablation differences honestly."

---

## Check Questions (Answers at the bottom)

1. Explain why `sec_sast_05_flask` (`FN`) is **good news** for scientific credibility, whereas `ar2_layer_violation_03_flask` (`FN`) is an **open question** requiring further inspection.
2. Why will running Ablation `A1` (`verify=False` vs `B3`) **not** fix the `10` `AR4_blast_radius` false positives seen in `B1` DEV?
3. Why must we fix the missing `"Other categories (AR4, ...)"` row in the per-type table **before** doing any DEV-split tuning on `AR4`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `sec_sast_05_flask` (`ctrl_sast_os_popen`) was intentionally planted as a pattern our 8 vendored rules do not match—missing it confirms our benchmark doesn't artificially test only what Semgrep already catches. In contrast, on `ar2_layer_violation_03_flask`, `analyze_dependencies` found an `AR1_cycle` while `eval/oracle.py` saw none—so either `resolve.py` or `oracle.py` has a real import-resolution difference that Phase 6 must inspect.
2. Because `AR4_blast_radius` is **not** in `VERIFIABLE_CATEGORIES` (`status = "not_applicable"` inside `verifier.py`), `verify_node` passes all `AR4` findings through completely unchanged.
3. Because at `0ff688d`, the Per-Type table (`FP=2`) and Headline Micro F1 (`FP=12`) don't reconcile visibly on screen, and changing metric definitions *after* tuning thresholds risks confusion or hindsight bias. Freeze exact metric reporting first, then tune strictly on DEV, then run TEST once.

</details>
