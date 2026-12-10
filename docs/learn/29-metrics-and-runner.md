# Part 29 — Evaluation Metrics, Bootstrap Statistics, and the Resumable Runner (`eval/metrics.py` & `eval/run_benchmark.py`)

With our 48-example stratified manifest ready, Phase 5c (commit `0ff688d`) built two clean, deterministic tools: **`eval/metrics.py`** (all classification, ranking, calibration, and statistical metrics) and **`eval/run_benchmark.py`** (the crash-resumable runner that protects the frozen TEST split).

> **Scope note (`0ff688d`):** Every code excerpt and metric formula below comes directly from commit `0ff688d` (before Phase 6 updates). Do **not** run `eval/run_benchmark.py` right now—it invokes Docker/Ollama across 24 repos.

---

## 1. Classification Metrics & Strict Label Matching (`eval/metrics.py`)

### 1. In plain words + analogy
Why can't we evaluate a PR reviewer using plain **Accuracy** (`(TP + TN) / total`)?
Imagine 95 out of 100 PRs are clean (`negatives`) and only 5 have a SQL injection (`positives`). A broken reviewer that outputs `"approve"` with zero findings on every PR gets **`95%` accuracy** while missing **100% of security bugs**!

So we count four outcomes per category using **`_active_findings` (`severity >= medium` and `introduced_by_pr=True`)**:
- **True Positive (`TP`):** a predicted finding **matches** the ground-truth defect. Here, **`finding_matches_example()`** (`eval/metrics.py`, lines 63–81) checks **all four** conditions:
  1. `introduced_by_pr == True` and `severity in {"medium", "high", "critical"}`
  2. `finding["category"] == example.category`
  3. Normalized file path matches `example.file`
  4. For edge categories (`AR1_cycle`, `AR2_layer_violation`, `AR6_bypass`), `tuple(example.edge)` appears inside the finding's non-verifier `evidence`! *(Wrong file or wrong edge = both an `FN` AND an `FP`!)*
- **False Positive (`FP`):** an extra `>= medium` alert (excluding `DEBT_untested`) on a negative control, OR a non-matching alert on a positive example.
- **False Negative (`FN`):** we failed to detect the planted ground-truth defect.
- **True Negative (`TN`):** a negative example cleanly produced zero `>= medium` false alerts.

From those counts:
$$\text{Precision} = \frac{TP}{TP + FP} \quad\text{(how trustworthy our alerts are)}$$
$$\text{Recall} = \frac{TP}{TP + FN} \quad\text{(what fraction of real bugs we caught)}$$
$$F_1 = \frac{2 \times P \times R}{P + R} \quad\text{(harmonic mean punishing extremes)}$$

### 2. Micro vs Macro Averaging (Recomputing the Real B1 DEV Numbers!)
When combining all 6 target categories on the **24 DEV examples** (`B1` tools-only, `0` errors), we get **two very different averages**:
- Per-type totals sum to **`TP = 11`**, **`FP = 2`** (`AR1` FPs) **`+ 10` (`extra_fp` from `AR4_blast_radius`!) `= 12`**, **`FN = 3`**:
  - **Micro Precision** $= \frac{11}{11 + 12} = \frac{11}{23} = \mathbf{0.4783}$ (`0.478`)
  - **Micro Recall** $= \frac{11}{11 + 3} = \frac{11}{14} = \mathbf{0.7857}$ (`0.786`)
  - **Micro $F_1$** $= \frac{2 \times 0.4783 \times 0.7857}{0.4783 + 0.7857} = \frac{22}{37} = \mathbf{0.5946}$ (`0.595`)
- **Macro** averages the 6 positive category rows equally (`AR1` `0.750`, `AR2` `0.800`, `AR3` `1.000`, `AR6` `0.667`, `SEC_sast` `0.800`, `SEC_secret` `1.000`):
  - **Macro Precision** $= \frac{0.600 + 1 + 1 + 1 + 1 + 1}{6} = \mathbf{0.9333}$ (`0.933`)
  - **Macro Recall** $= \frac{1 + 0.667 + 1 + 0.500 + 0.667 + 1}{6} = \mathbf{0.8056}$ (`0.806`)
  - **Macro $F_1$** $= \frac{0.750 + 0.800 + 1.000 + 0.667 + 0.800 + 1.000}{6} = \mathbf{0.8361}$ (`0.836`)

**Why is Macro $F_1$ (`0.836`) so much higher than Micro $F_1$ (`0.595`)?**
Look at `eval/metrics.py` lines `142–165`: because `AR4_blast_radius` has **no labeled positive examples**, `AR4` has **no row inside `per_category`**! So the `10` `AR4` false positives go into `extra_fp` inside **`micro`**, while **`macro`** averages only the 6 labeled rows where `AR4` is completely absent! *(Phase 6 makes this even more transparent by adding an "other categories" breakdown row.)*

### 3. The real code (`eval/metrics.py`, lines 141–175)
```python
142:     extra_fp = 0
143:     for rec in records:
144:         for f in _active_findings(rec.final):          # introduced_by_pr & severity >= medium
145:             f_cat = str(f.get("category", ""))
146:             if f_cat not in pos_cats and f_cat != "DEBT_untested":
147:                 extra_fp += 1
148:
149:     neg_records = [r for r in records if r.example.category is None]
150:     neg_fp_ge_med = sum(
151:         1 for r in neg_records for f in _active_findings(r.final) if f.get("category") != "DEBT_untested"
152:     )
153:     neg_debt_untested = sum(...)
```
Notice line `146` and lines `150–157`: **`DEBT_untested`** (`severity="low"`, triggered on `1.000` of negative examples because gold/injected patches edit 1 source file and 0 test files) is tracked separately in `debt_untested_neg_rate` (`1.000`), leaving `fp_per_negative` (`0.500`) focused on actionable `>= medium` regressions.

### 4. Try it
```bash
git show 0ff688d:tests/test_eval_metrics.py | sed -n '58,95p'
```
*(Or in your virtualenv: `pytest -q tests/test_eval_metrics.py::test_hand_computed_metrics_auc_hit3_grounding_and_stability`.)*
Expected output: confirms hand-computed per-category P/R/F1, micro/macro averages, `hit@3`, `ROC-AUC`, `grounding_rate`, and `jaccard_stability`.

### 5. What would break if we removed `edge` matching from `finding_matches_example`
Without checking `tuple(example.edge) in edges`, a PR injecting an `AR2` edge on `src/app.py` where the detector instead misreported a *different* edge in `src/app.py` would still falsely score as a True Positive!

### 6. Honest weaknesses
- `compute_per_type_metrics` inspects exact `example.category`: if `merge.py` merges an injected `AR2` under a higher-priority `AR1` cluster member (`members = [ar1.id, ar2.id]`), strict matching marks `AR2` as `FN` + `AR1` as `FP` rather than reading `merge`'s `cluster` evidence. (Phase 6 investigates strict vs cluster-aware matching!)

### 7. Defense line
*"We match each positive example strictly on `category`, `file`, and exact `(u, v)` edge (`severity >= medium`), track `DEBT_untested` separately, and report both Micro (`0.595`, including `10` `AR4` extra FPs) and Macro (`0.836`) F1 side by side."*

---

## 2. Ranking, Verdict Calibration (`ROC-AUC`), Grounding, and Stability

### 1. In plain words + analogy
Beyond binary `TP`/`FP`, `eval/metrics.py` measures **five system metrics**:
1. **`hit@3` (`compute_hit_at_3`, lines 178–192):** Fraction of positive examples where the true defect sits in the **top 3 ranked findings** (`B1 DEV = 11/14 = 0.786`). Developers rarely read past the top 3 alerts!
2. **Verdict Accuracy + Confusion Matrix (`compute_verdict_accuracy`, lines 195–222):** Checks `predicted_verdict` against `expected_min_verdict`.
   - **Why `B1 DEV` hits `0.958` (`23/24`) *despite* `12` false positives (`0.500` FP/neg):** Negative controls allow **`approve_or_comment`**, and **`AR4_blast_radius` never triggers `request_changes`**—it only produces **`comment`**! So `10` noisy `AR4` false positives still count as "correct" under `verdict_accuracy`, hiding the false-positive problem!
3. **`ROC-AUC` of `impact_score` (`compute_impact_auc`, lines 225–250):**
   Think of **ROC-AUC** as: *"Pick one random positive PR and one random negative PR—what is the probability that the positive PR received a higher `impact_score`?"* (`0.5` = random coin flip, `1.0` = perfect separation; `B1 DEV = 0.889`!).
   Computed cleanly via the **Mann-Whitney $U$ rank formula** (handling ties with average 1-based ranks):
   $$U = \left(\sum_{i \in \text{Pos}} \text{rank}(i)\right) - \frac{n_{\text{pos}}(n_{\text{pos}} + 1)}{2}, \qquad \text{AUC} = \frac{U}{n_{\text{pos}} \cdot n_{\text{neg}}}$$
4. **Grounding Rate (`compute_grounding_rate`, lines 253–266):** `verified_confirmed / (confirmed + downgraded + dropped)` across Verifier checks (`None` on `B1` because `verify=False`).
5. **Latency `p50`/`p95` (`_percentile`, lines 269–295) & Jaccard Stability (`jaccard_stability`, lines 298–315):** Linearly interpolated median (`p50 = 3.75s`) and 95th percentile (`p95 = 4.45s` on `B1 DEV`), plus pairwise set similarity $|A \cap B| / |A \cup B|$ of finding IDs across repeated runs.

### 2. The real code (`eval/metrics.py`, lines 236–250)
```python
236:     ordered = sorted(scored, key=lambda x: x[0])     # sort (impact_score, label) ascending
237:     ranks_pos = 0.0
238:     idx = 0
239:     while idx < len(ordered):
240:         j = idx + 1
241:         while j < len(ordered) and ordered[j][0] == ordered[idx][0]:
242:             j += 1                                   # find tie group [idx..j)
243:         avg_rank = (idx + 1 + j) / 2.0               # 1-indexed mean rank of tie group
244:         for k in range(idx, j):
245:             if ordered[k][1] == 1: ranks_pos += avg_rank
246:         idx = j
249:     u_stat = ranks_pos - (n_pos * (n_pos + 1) / 2.0)
250:     return round(u_stat / (n_pos * n_neg), 4)
```

### 3. Try it (Read-Only Pure Metric Check in Python)
```bash
git show 0ff688d:eval/metrics.py | sed -n '225,252p'
```
Expected output: prints the exact tie-aware Mann-Whitney U calculation for `compute_impact_auc`.

### 4. What would break if we omitted tie-averaging in `ROC-AUC`
Many negative PRs tie at `impact_score = 2` (`DEBT_untested` alone) or `impact_score = 0`. Without `avg_rank`, sorting order among equal scores would shift `ROC-AUC` arbitrarily!

### 5. Honest weaknesses
- Because `approve_or_comment` tolerates `"comment"` on clean controls, `verdict_accuracy` (`0.958`) flatters noisy configs (`AR4`); always read `fp_per_negative` (`0.500`) alongside it!

### 6. Defense line
*"`ROC-AUC` uses tie-averaged Mann-Whitney ranks over `impact_score` (`0.889` on B1 DEV), while we explicitly expose `fp_per_negative` (`0.500`) because `verdict_accuracy` (`0.958`) tolerates `"comment"` and hides `AR4` noise."*

---

## 3. Bootstrap Confidence Intervals & Paired Bootstrap (`bootstrap_ci`, `paired_bootstrap_diff`)

### 1. In plain words + analogy
With only **`24` PRs in DEV**, a single lucky or unlucky PR shifts F1 by ~`0.04`. How uncertain is our `0.595` Micro F1?
- **`bootstrap_ci()`** (`eval/metrics.py`, lines 318–340): draws `24` PRs **with replacement** (`rng = random.Random(42)`) `1,000` times, recomputes Micro F1 on each resample, sorts the `1,000` numbers, and reports the **`2.5th` to `97.5th` percentile** (`95%` confidence interval: **`[0.350, 0.789]`**!). That wide band honestly tells you: *"With 24 examples, true F1 could plausibly lie anywhere from `0.35` to `0.79`—don't overclaim tiny differences!"*
- **`paired_bootstrap_diff()`** (`lines 343–372`): to compare Config A (`B3`) vs Config B (`A1`) fairly, both resamples pick the **exact same PR indices** (`idxs = [rng.randrange(n) ...]` aligned by `example.id`) and compute `stat(A) - stat(B)` on each of the 1,000 resamples. Why paired? Some PRs (`flask`) are harder than `toy`; pairing cancels out example difficulty!

**Analogy:** Measuring two pairs of running shoes: instead of giving Shoe A to fast runners and Shoe B to tired runners, have the **same runners** test both shoes (`paired`), and shuffle runner groups 1,000 times (`bootstrap`) to see whether the speed difference is real or sampling noise.

### 2. The real code (`eval/metrics.py`, lines 331–336, 362–368)
```python
# Unpaired 95% CI (2.5% .. 97.5% over PRs, seed=42, n_boot=1000)
332:     for _ in range(n_boot):
333:         sample = [records[rng.randrange(n)] for _ in range(n)]
334:         vals.append(float(stat_fn(sample)))
# Paired difference CI: same resampled PR indices for Config A and Config B
362:     for _ in range(n_boot):
363:         idxs = [rng.randrange(n) for _ in range(n)]
364:         sa = [pa[i] for i in idxs]
365:         sb = [pb[i] for i in idxs]
366:         diffs.append(float(stat_fn(sa)) - float(stat_fn(sb)))
```

### 3. What would break if we reported point estimates without CIs
Presenting `0.595` vs `0.620` as a "breakthrough" on `n=24` examples would be torn apart by any data-science professor when the 95% CI spans `0.44` wide (`[0.350, 0.789]`).

### 4. Honest weaknesses
- Non-parametric bootstrap assumes PRs are roughly independent samples (`n=24`), whereas multiple examples come from the same 4 host codebases (e.g., `flask` shares graph structure across its examples).

### 5. Defense line
*"We compute 1,000-resample PR-level 95% bootstrap CIs (showing `B1` DEV F1 spans `[0.350, 0.789]` at `n=24`) and use ID-aligned `paired_bootstrap_diff` when comparing baselines and ablations."*

---

## 4. The Resumable Runner, Configs, TEST Ledger, and the Relative-Workdir Bug

### 1. In plain words + analogy
`eval/run_benchmark.py` (`lines 88–215`) automates running any config over `"dev"` or `"test"`:
1. **Four committed configs (`eval/configs/{b1,b3,a1,a2}.yaml`):**
   - **`B1` (`b1.yaml`):** `use_llm: false, verify: false` (tools-only baseline).
   - **`B3` (`b3.yaml`):** `use_llm: true, triage: true, verify: true`, with **`explain: false, synthesize: false`** (saves minutes of CPU prose generation since neither changes labels, scores, or verdicts!).
   - **`A1` (`a1.yaml`):** `B3` with **`verify: false`** (measures Verifier value).
   - **`A2` (`a2.yaml`):** `B3` with **`triage: false`** (measures LLM security triage value).
2. **Crash-resumable ledger (`results.jsonl`):** After WSL memory crashes showed long model runs can abort mid-split, `run_benchmark` writes each example inside `try/except`, calls `fh.flush()` immediately, and on restart calls `_load_completed_ids(results.jsonl)` so completed PRs skip cleanly!
3. **Immutable provenance (`run_config.yaml`):** Saves models, options, `mode`, `seed`, `tool_versions`, `config_hash`, and `manifest_hash` next to `results.jsonl`.
4. **Hard TEST-split lock (`_enforce_test_guard`, lines 40–72):** Running `--split test` requires passing **`--final`** explicitly AND logs `config_name` + `config_hash` to **`eval/datasets/test_runs.jsonl`**, refusing any duplicate TEST run!

**Case Study — The Real Bug B1's First Run Exposed (`ingest.py:482–484`):**
On our very first `B1` benchmark run, `run_benchmark` passed a `workdir` path into `run_review(..., workdir=...)`—and Git created worktrees **inside `data/repos/pallets__flask/...`** instead of `reports/eval/.../workdir`! Why? When `workdir` was relative, `git -C data/repos/pallets__flask worktree add` resolved that relative path *from inside `data/repos/pallets__flask/`*! Fixing `ingest_local` (`ingest.py` lines 482–484) to call `.resolve()` on `effective_workdir` fixed it permanently—proving why running a full multi-repo benchmark finds real bugs unit tests miss!

### 2. The real code (`eval/run_benchmark.py`, lines 49–63, 154–162; `ingest.py`, lines 482–484)
```python
# eval/run_benchmark.py
 50:     if split != "test": return
 52:     if not final_flag: raise RuntimeError("Running --split test requires passing --final explicitly.")
 59:     if entry.get("config_name") == config_name or entry.get("config_hash") == config_hash:
 60:         raise RuntimeError(f"Refusing duplicate TEST run for config {config_name!r} ...")
...
155:     completed_ids = _load_completed_ids(results_path)
159:     if ex.id in completed_ids: continue            # resume cleanly after crash!
```
```python
# src/prreview/nodes/ingest.py
482:     effective_workdir = (
483:         Path(workdir).expanduser() if workdir is not None else settings.prreview_workdir
484:     ).resolve()
```

### 3. Defense line
*"`run_benchmark.py` logs per-run versions and hashes into `run_config.yaml`, flushes `results.jsonl` per example for crash resumability, cuts unused CPU prose (`explain`/`synthesize: false`) in B3/A1/A2, and enforces a single-run `--final` ledger lock on TEST."*

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose you evaluate a small 8-PR toy benchmark (**4 positives**, **4 negatives**):

| PR | True Label (`1`=Pos, `0`=Neg) | `impact_score` | Predicted Outcome on Positive / Negative |
|---|---|---|---|
| `p1` | `1` | `55` | Matched planted bug (`TP`) |
| `p2` | `1` | `42` | Matched planted bug (`TP`) |
| `p3` | `1` | `35` | Matched planted bug (`TP`) |
| `p4` | `1` | `10` | Missed (`FN`) |
| `n1` | `0` | `35` | `1` False Positive (`FP`) |
| `n2` | `0` | `12` | `1` False Positive (`FP`) |
| `n3` | `0` | `5` | Clean (`TN`) |
| `n4` | `0` | `2` | Clean (`TN`) |

1. Compute **Precision**, **Recall**, and **$F_1$** from `TP`, `FP`, `FN`.
2. Sort all 8 examples ascending by `impact_score`, assign 1-based **average ranks** (watch the tie at `35`!), and compute **`ROC-AUC`** using the Mann-Whitney $U$ formula!

---

## Check Questions (Answers at the bottom)

1. Why do `b3.yaml`, `a1.yaml`, and `a2.yaml` set `explain: false` and `synthesize: false` while leaving `triage: true` and/or `verify: true`?
2. Why was Micro F1 (`0.595`) much lower than Macro F1 (`0.836`) on `B1` DEV (`0ff688d`), and why did Verdict Accuracy (`0.958`) still look so high?
3. What did the first `B1` benchmark run reveal about relative `workdir` paths in `ingest_local`, and how was it fixed?

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. `TP = 3`, `FP = 2`, `FN = 1`:
   - **Precision** $= \frac{3}{3 + 2} = \frac{3}{5} = \mathbf{0.600}$
   - **Recall** $= \frac{3}{3 + 1} = \frac{3}{4} = \mathbf{0.750}$
   - **$F_1$** $= \frac{2 \times 0.60 \times 0.75}{0.60 + 0.75} = \frac{0.90}{1.35} = \mathbf{0.6667}$
2. Sorted `(score, label)` with 1-based average ranks (`n1` and `p3` tie at `35`, sharing ranks `5` and `6` → average **`5.5`**):
   - `(2, 0)` → rank `1`
   - `(5, 0)` → rank `2`
   - `(10, 1)` → rank `3` *(Pos)*
   - `(12, 0)` → rank `4`
   - `(35, 0)` → rank `5.5`
   - `(35, 1)` → rank `5.5` *(Pos)*
   - `(42, 1)` → rank `7` *(Pos)*
   - `(55, 1)` → rank `8` *(Pos)*
   - Sum of positive ranks $= 3 + 5.5 + 7 + 8 = 23.5$
   - $U = 23.5 - \frac{4 \times 5}{2} = 23.5 - 10 = 13.5$
   - **ROC-AUC** $= \frac{13.5}{4 \times 4} = \frac{13.5}{16} = \mathbf{0.8438}$

### Check Question Answers
1. Neither `explain` nor `synthesize` can alter finding IDs, categories, locations, severities, `impact_score`, or `verdict` (code owns them all), so turning them off skips ~1–2 minutes of CPU prose generation per PR across 24 benchmark examples without changing a single classification or verdict metric.
2. `AR4_blast_radius` has no labeled positives, so it has no row in `per_category`—meaning `macro` averages only the 6 labeled categories (ignoring the `10` `AR4` FPs), whereas `micro` counts all `10` `AR4` FPs in `extra_fp`. Meanwhile, `verdict_accuracy` (`0.958`) tolerates `"comment"` on controls (`approve_or_comment`) and `AR4` only ever produces `"comment"`, masking the `0.500` FP/negative rate.
3. Passing a relative `workdir` into `git -C repo_dir worktree add` caused Git to create worktrees relative to `repo_dir` (inside `data/repos/...`) instead of the orchestrator's working directory. Calling `.resolve()` on `effective_workdir` in `ingest_local` (`ingest.py:482–484`) made worktree paths absolute before calling Git.

</details>
