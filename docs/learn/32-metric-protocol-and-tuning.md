# Part 32 — Frozen Metric Protocol, Overfitting Hygiene, and `AR4` `p90` DEV Tuning

In Part 31, fixing the `t.TYPE_CHECKING` parser bug pushed `B1` DEV Macro F1 from `0.836` → **`0.967`** and Micro F1 from `0.595` → **`0.703`**. Yet `10` `AR4_blast_radius` false positives (`9` in Flask, `1` in Seaborn) remained, dragging Micro Precision down.

In **Phase 6** (`dev-freeze`), we locked down two safeguards *before* touching a single threshold: (1) our **Final Evaluation Protocol** (`docs/EVALUATION.md`), and (2) an **explicit pre-stated tuning rule** choosing cleanly among three `AR4` candidates.

---

## 1. Overfitting to Validation Data & Freezing the Final Protocol First

### 1. In plain words + analogy
In data science, **overfitting to validation data** happens when you tweak knobs over and over on the same examples you evaluate, or invent custom exceptions (*"don't count `AR4` FPs in the table!"*) after seeing bad numbers. Even without touching `TEST`, trying 20 undocumented rules on `DEV` creates a **"garden of forking paths"** where luck picks a rule tailored solely to those 24 PRs.

So before tuning `AR4`, Phase 6c **froze two contracts in writing** inside `docs/EVALUATION.md` (lines 63–85) and `eval/metrics.py`:
1. **Explicit `"other"` row (`micro FP = sum(labeled FP) + other.fp`):** Any `>= medium` alert outside the 6 labeled classes (like `AR4_blast_radius` or `DEBT_complexity`, excluding `DEBT_untested`) appears visibly in an `other` row so Per-Type and Micro totals reconcile identically.
2. **Strict vs Cluster-aware matching:** Headline Precision/Recall/F1 demands **strict** primary-finding matching; **cluster-aware recall** (if the target was collapsed into `merge` `members`) prints side by side—we never hide cluster collapses.
3. **`FP / negative` both ways:** Headline `FP / negative` **includes `AR4_blast_radius`** (no dodging `AR4`!), while an **`AR4 advisory`** column excludes `AR4` side by side (`DEBT_untested` stays separate).
4. **Paired `example_is_correct`, `1,000`-resample paired bootstrap (`seed=42`), verdict errors, and stated limitations** (`0` labeled `AR4` positives, Flask `16/48`, `24` PRs per split, synthetic mutations).

**Analogy:** Writing the Olympic scoring rules and tie-breakers *before* the race starts, instead of changing how hurdles are counted after seeing who tripped.

### 2. Why THIS project needs it
- **Decision D7 & Invariant:** Prevents moving the goalposts (`goodharting`) and ensures `B1`, `B3`, `A1`, `A2`, `B0`, DEV, and TEST are all judged by one identical, immutable `eval/metrics.py`.

### 3. The real code (`eval/metrics.py`, lines 195–235)
```python
195:     other_fp = 0
196:     other_by_cat: Counter[str] = Counter()
197:     for rec in records:
198:         for f in _active_findings(rec.final):          # >= medium, introduced_by_pr=True
199:             f_cat = str(f.get("category", ""))
200:             if f_cat not in pos_cats and f_cat != "DEBT_untested":
201:                 other_fp += 1
202:                 other_by_cat[f_cat] += 1
...
229:         "other": {"tp": 0.0, "fp": float(other_fp), "fn": 0.0, "by_category": dict(sorted(other_by_cat.items()))},
235:         "micro": _prf1(total_tp, total_fp + other_fp, total_fn),
```
Lines `200–202` and `235` make it mathematically impossible for unlabeled alerts like `AR4` to slip out of Micro Precision!

### 4. Try it
```bash
git show dev-freeze:docs/EVALUATION.md | sed -n '63,86p'
```
Expected output: prints all 6 clauses of the frozen `Final protocol`.

### 5. What would break if we skipped freezing the protocol first
Without the `"other"` row and headline `AR4`-included `FP/negative`, someone could accidentally report `Macro F1 = 0.967` while hiding 10 `AR4` false positives completely!

### 6. Honest weaknesses
- Fixing metrics in Phase 6 after inspecting the first `B1` DEV run could look retroactive unless clearly separated from parameter tuning—which is why Phase 6 froze `docs/EVALUATION.md` cleanly *before* evaluating the 3 `AR4` candidates below.

### 7. Defense line
*"Before tuning a single parameter, we froze `Final protocol` in `docs/EVALUATION.md`: an explicit `other` row reconciles every unlabeled false positive into `micro`, `FP/negative` includes `AR4` in the headline, and strict primary matching stays primary alongside cluster-aware recall."*

---

## 2. The Pre-Stated Tuning Rule & Three `AR4` Candidates

### 1. In plain words + analogy
Here was our **pre-stated selection rule** (frozen before trying candidates):
- **Budget:** at most **3** documented changes across allowed knobs (`AR4` policy, merge cluster priority, `W_CAT`, `k`). **No per-repo special-case constants** (`if repo == "flask": ...` forbidden!).
- **Selection rule:** Pick the candidate minimizing **`FP / negative` (`AR4` included)** on DEV **without lowering the Recall of any labeled type on DEV**, while keeping **all 13 toy-repo exit tests green**!

Remember *why* `AR4_blast_radius` fired `10` false positives (`9` Flask `high` ratios `0.82–0.86`, `1` Seaborn `medium` ratio `0.39`) with zero edges added:
In tightly coupled frameworks like Flask, touching almost *any* core file (`cli.py`, `templating.py`, `ctx.py`, `app.py`) reaches `> 30%` of modules via transitive `nx.ancestors`! Notice **three candidates** were tested on DEV:

| Candidate Rule | How it works | DEV `AR4` FPs left | DEV Micro F1 | Accepted? |
|---|---|---:|---:|---|
| **Candidate 1 (`p90` gate)** | Require `ratio > 0.30` **AND** `ratio >= p90(base_blast_ratios)` *(when `len(base_nodes) >= 5`)* | **`0` / 10** | **`0.963`** | **SELECTED** (1 change of 3 allowed!) |
| **Candidate 2** | Require added/removed edges **OR** `ratio >= 0.60` | `4` / 10 *(edge-adding Flask PRs still `>= 0.60`)* | `0.839` | Rejected |
| **Candidate 3** | Lower zero-edge PRs `< 0.60` to `low` severity | `4` / 10 *(edge-adding Flask PRs `0.82–0.86` still `high`)* | `0.839` | Rejected |

Look why **Candidates 2 and 3 failed on Flask**: those `4` edge-adding positive Flask PRs (`ar1_03`, `ar1_04`, `ar2_03`, `ar6_03`) *did* change edges AND had blast ratios **`0.82–0.86` (`>= 0.60`)**, so checking `>= 0.60` or zero-edge checks left `4` FPs (`Micro F1 = 0.839`). Candidate 1 recognizes that in Flask (`p90` is above `0.86`), a `0.84` hub edit is **not an outlier for that codebase**, removing all `10` FPs cleanly while keeping `regress/ar4-blast-radius` green!

And because **1 change** satisfied the goal completely, we left **`W_CAT`, `k=15`, and `merge` priorities untouched** (`1` of `3` tuning changes used!).

**Analogy:** Instead of flagging every car driving over `30 km/h` on a highway (`0.30` fixed floor) OR only flagging `>= 60 km/h` (still catches normal highway flow at `85 km/h`), **Candidate 1** asks: *"Is this car both above `0.30` AND in the **top 10% (`>= p90`)** for this specific road?"*

### 2. The real code (`src/prreview/agents/dependency/layers.py`, lines 356–404)
```python
 21: MIN_MODULES_FOR_AR4_PERCENTILE = 5
 22: AR4_BASE_QUANTILE = 0.90
...
356: def _base_blast_p90(g_base: nx.DiGraph) -> float:
357:     """Compute interpolated 90th-percentile base blast ratio when the repo has >=5 modules."""
358:     n = g_base.number_of_nodes()
359:     if n < MIN_MODULES_FOR_AR4_PERCENTILE:
360:         return 0.0
361:     ratios = sorted(len(nx.ancestors(g_base, mod)) / n for mod in g_base.nodes())
362:     pos = AR4_BASE_QUANTILE * (len(ratios) - 1)
363:     lo, hi = math.floor(pos), math.ceil(pos)
364:     if lo == hi:
365:         return float(ratios[lo])
366:     frac = pos - lo
367:     return float(ratios[lo] * (1.0 - frac) + ratios[hi] * frac)
...
384:     base_p90 = _base_blast_p90(g_base)
387:     if ratio <= thresholds.max_blast_radius_ratio or ratio < base_p90:
388:         return [], ratio
```
- Lines `359–360`: on tiny repos (`< 5` modules), `base_p90` returns `0.0` so the configured threshold (`0.30`) still works cleanly.
- Line `361`: computes `len(nx.ancestors(g_base, mod)) / n` for **every module in the `base` graph** (invariant 3: baseline comes from `base`, never manipulated by the PR!).
- Line `387`: requires **both** `ratio > max_blast_radius_ratio` **AND** `ratio >= base_p90`.

### 3. Before / After Progression Table on `B1` DEV (`24` Examples)

| Stage | Micro `P` | Micro `R` | Micro `F1` | Macro `F1` | `FP/neg` | Verdict Acc | `ROC-AUC` |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Phase 5c (`0ff688d`, raw)** | `0.478` | `0.786` | `0.595` | `0.836` | `0.500` | `0.958` | `0.8893` |
| **Phase 6a (`t.TYPE_CHECKING` fix only)** | — | — | `0.703` | **`0.967`** | — | `0.958` | `0.9357` |
| **Phase 6d (`+ AR4 p90 gate`, `dev-freeze`)** | **`1.000`** | **`0.929`** | **`0.963`** *(CI `[0.867, 1.000]`)* | **`0.967`** | **`0.000`** | `0.958` | **`0.9607`** |

*(On `dev-freeze`, the lone remaining FN and verdict error is `sec_sast_05_flask` = `ctrl_sast_os_popen`, our expected circularity control!)*

### 4. Try it
```bash
git show dev-freeze:src/prreview/agents/dependency/layers.py | sed -n '356,406p'
```
*(Or in your virtualenv: `pytest -q tests/test_dependency_layers_agent.py::test_ar4_repo_relative_p90_suppresses_average_hub_modules`.)*
Expected output: shows `ratio = 0.40` (`< base_p90`) in a 6-module coupled repo suppressed cleanly, returning zero `AR4_blast_radius` findings.

### 5. What would break if we removed the `>= 5` module guard (`lines 359–360`)
On a 3-module toy graph (`[0.0, 0.33, 0.67]`), `p90` would sit near `0.60`, silencing genuine `0.40` blast-radius alerts on tiny unit-test fixtures.

### 6. Honest weaknesses (Be 100% candid with your professor!)
1. **`AR4` now fires ONLY for the top decile (`>= p90`) of each repo:** suppression depends on overall repository coupling rather than proving a module change is risky.
2. **Zero labeled `AR4` positives in the benchmark:** because the 48-PR injection manifest has no labeled `AR4` examples, we cannot prove `AR4` *recall* on Flask/Seaborn—`AR4` retention is verified *only* by the synthetic `regress/ar4-blast-radius` branch in the 13-branch toy exit test!
3. **A repo's `p90` is an empirical heuristic, not a domain law:** if every module in a tangled repo has blast ratio `0.85`, editing a `0.82` core module escapes silently under `< p90`.
4. **DEV numbers (`0.963`) are optimistic by construction:** we chose Candidate 1 *because* it minimized DEV `FP/negative`. Only the held-out **TEST split** (`Part 35`) provides an unbiased measure!

### 7. Defense line
*"Following a pre-stated DEV selection rule (at most 3 edits, no per-repo constants, zero recall loss), gating `AR4` by `ratio > 0.30 AND ratio >= p90(base)` outperformed two alternative heuristics (`0.963` vs `0.839` Micro F1) and dropped `FP/negative` to `0.000` using just 1 of 3 allowed changes."*

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose a `base` repository has **`n = 10` modules** (`>= 5`), and their sorted `base` blast ratios (`len(nx.ancestors(g_base, m)) / 10`) are:
`[0.0, 0.0, 0.1, 0.1, 0.2, 0.2, 0.3, 0.5, 0.6, 0.8]`
And `thresholds.max_blast_radius_ratio = 0.30`.

1. Using `_base_blast_p90` (`pos = 0.90 * (len(ratios) - 1)` with linear interpolation), compute **`base_p90`**.
2. A PR edits **Module X** whose `head` blast ratio is **`0.50`**. Does `AR4_blast_radius` fire? Why?
3. A PR edits **Module Y** whose `head` blast ratio is **`0.80`**. Does `AR4_blast_radius` fire, and with what severity (`medium` vs `high` at `0.60`)?
4. Suppose instead a tiny repo only had **`4` modules** (`[0.0, 0.25, 0.50, 0.75]`). What value does `_base_blast_p90` return, and would a `0.50` edit fire?

---

## Check Questions (Answers at the bottom)

1. Why did **Candidate 2** (`needs edge changes OR ratio >= 0.60`) and **Candidate 3** (`low` severity on zero-edge PRs `< 0.60`) still leave **`4` Flask false positives** (`Micro F1 = 0.839`), while **Candidate 1 (`p90` gate)** eliminated all `10`?
2. Why is it scientifically critical that `docs/EVALUATION.md`'s `"other"` category row and the selection rule were written *before* evaluating the 3 `AR4` candidates?
3. Explain honestly to your professor why `AR4` having **zero labeled positives** in the 48-PR injection benchmark limits what our `Micro F1 = 0.963` on DEV proves about `AR4`.

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. `len(ratios) = 10` → `pos = 0.90 * (10 - 1) = 8.1`. `lo = 8` (`0.6`), `hi = 9` (`0.8`), `frac = 0.1`:
   `base_p90 = 0.6 * (1 - 0.1) + 0.8 * 0.1 = 0.54 + 0.08 = 0.62`.
2. **No (`0` AR4 findings).** Even though `0.50 > 0.30`, **`0.50 < 0.62` (`base_p90`)**, so Module X is below the repository's top decile and is suppressed.
3. **Yes, fires with `severity="high"`.** Both `0.80 > 0.30` and `0.80 >= 0.62` pass, and `0.80 >= 0.60` (`HIGH_BLAST_RATIO`).
4. Because `4 < 5` (`MIN_MODULES_FOR_AR4_PERCENTILE`), `_base_blast_p90` returns **`0.0`**, so `0.50 > 0.30` and `0.50 >= 0.0` **fires**!

### Check Question Answers
1. The 4 edge-adding Flask PRs (`ar1_03_flask`, `ar1_04_flask`, `ar2_03_flask`, `ar6_03_flask`) *did* add an edge AND edited central Flask modules with blast ratios of `0.82–0.86` (`>= 0.60`). So Candidates 2 and 3 still triggered `high` `AR4` alerts on all 4, whereas `p90(base)` in Flask sits above those ratios, suppressing hub alerts across *both* zero-edge and edge-adding PRs without per-repo rules.
2. Pre-registering both the reconciliation metrics (`other` row + `AR4`-included `FP/neg`) and the selection rule prevents cherry-picking the evaluation metric *after* seeing candidate scores (blocking the "garden of forking paths").
3. Because there are no `AR4` positives in `injection_manifest.json`, zeroing out `AR4` alerts on DEV improves `FP/neg` (`0.500 -> 0.000`) with zero risk of losing DEV Recall—meaning real `AR4` *sensitivity* is backed only by the 1 synthetic `regress/ar4-blast-radius` branch in the toy repo, not by real open-source PRs.

</details>
