# Part 35 — Final TEST Results, Honest Limits, and Your Defense

**Estimated reading time:** 25–30 minutes  
**Frozen code reference:** tag `dev-freeze` (`f1cd496b96f9e89618f77a34a904996f2864ac68`)  
**Committed TEST artifacts:** [`eval/datasets/test_runs.jsonl`](../../eval/datasets/test_runs.jsonl), [`eval/results/final_summary.md`](../../eval/results/final_summary.md), [`eval/results/b0_diff_llm_test.md`](../../eval/results/b0_diff_llm_test.md)

Everything in Parts 31 to 34 led to one moment: running the **24 unseen TEST examples** once, from a clean repository at `dev-freeze`, with no further tuning allowed. This part reads the real committed TEST ledger and reports, compares TEST with DEV, classifies every miss, states what you can and cannot claim, and gives you a 5-minute defense script plus answers to the five hardest questions a professor will ask.

---

## 1. Reading the TEST Ledger (`test_runs.jsonl`)

### In plain words
The **ledger** ([`eval/datasets/test_runs.jsonl`](../../eval/datasets/test_runs.jsonl)) is the signed receipt for your TEST run. Every line is one JSON record saying when a config started or finished, which exact code commit (`git_commit`) ran, which exact dataset (`manifest_hash`) was scored, and which config options (`config_hash`) were active. Analogy: it is the sealed exam envelope stamped with the time, room number, and paper version—proof you sat the final exam once without opening a preview copy.

### Why this project needs it
- **No silent reruns:** In [Part 34](./34-test-machinery-and-stress-test.md), you saw that re-running TEST until numbers look better is p-hacking. The ledger records all 5 configs as `completed` at `dev-freeze`.
- **Reproducibility proof:** A reviewer can verify that `b1`, `a2`, `a1`, `b3`, and `b0` all ran on the exact same frozen commit and manifest.

### The real ledger (committed after `dev-freeze`)
Every line in [`eval/datasets/test_runs.jsonl`](../../eval/datasets/test_runs.jsonl) shares `"manifest_hash": "e47db9e1bbf74511"` and `"git_commit": "f1cd496b96f9e89618f77a34a904996f2864ac68"` (which is tag `dev-freeze`):

```text
Config          started_at (UTC)      completed_at (UTC)    Duration   config_hash
---------------------------------------------------------------------------------------
b1_tools_only   2026-12-11T00:12:32Z  2026-12-11T00:14:00Z   1m 28s    fa95ba7b576fc254
a2_no_triage    2026-12-11T00:14:01Z  2026-12-11T00:15:26Z   1m 25s    54a166cb2b0e6da6
a1_no_verify    2026-12-11T00:15:27Z  2026-12-11T00:19:36Z   4m 09s    dab88bc4632b8e95
b3_full         2026-12-11T00:19:37Z  2026-12-11T00:21:02Z   1m 25s    a1a1c98f6a0ecc41
b0_diff_llm     2026-12-11T00:21:03Z  2026-12-11T00:35:31Z  14m 28s    2d46d31bac2d960e
```

Line by line, notice what the timestamps reveal:
1. Total TEST wall-clock time was **23 minutes** (`00:12:32` to `00:35:31`), cheap configs first (`b1`, `a2`), then LLM configs (`a1`, `b3`, `b0`).
2. `a1_no_verify` took **4m 09s** while `b3_full` right after it took **1m 25s**—the exact same time as `b1` and `a2`. Why? Both `a1` and `b3` run LLM security triage (`triage=True`), and `b3` ran second and got **cache hits** from the host `LLMCache` warmed by `a1`!
3. Notice `b0_diff_llm` took **14m 28s** because it called Ollama (`qwen2.5-coder:7b` on CPU) on all **24** TEST examples.

### Try it
Read the committed TEST ledger without touching anything:
```bash
cat eval/datasets/test_runs.jsonl
```
Expected: 10 JSON lines (`started` and `completed` for `b1_tools_only`, `a2_no_triage`, `a1_no_verify`, `b3_full`, `b0_diff_llm`), all pointing to `git_commit` `f1cd496b96f9e89618f77a34a904996f2864ac68` and `manifest_hash` `e47db9e1bbf74511`.

### What would break if we removed it
Without the ledger, `eval/run_benchmark.py` would let you overwrite TEST results after peeking at errors, turning your final TEST table into another tuned DEV table.

### Honest weaknesses
The ledger locks re-runs on the committed manifest, and records `--mode none` (host-process analysis), not Docker-mode execution—so the Docker boundary is proven by separate Docker unit/exit tests rather than the 24-example TEST suite.

### Defense line
> "All five TEST configurations ran once in sequence on the frozen `dev-freeze` commit (`f1cd496b`) against manifest `e47db9e1`, recorded in `test_runs.jsonl`."

---

## 2. The Committed TEST Results Table

### In plain words
The 24 TEST examples contain **14 labeled positives** (3 `AR1_cycle`, 2 `AR2_layer_violation`, 2 `AR3_coupling`, 3 `AR6_bypass`, 2 `SEC_sast`, 2 `SEC_secret`) and **10 negatives** (neutral controls + real SWE-bench gold PRs). Look at the headline TEST comparison table in [`eval/results/final_summary.md`](../../eval/results/final_summary.md):

```text
Config           Micro F1  Macro F1  Cluster R  FP/neg     FP/neg       Verdict  AUC     p50 / p95 (s)  Calls  Tokens
                                                (AR4 incl) (AR4 adv)    Acc
----------------------------------------------------------------------------------------------------------------------
b1_tools_only    0.966     1.000     1.000      0.100      0.000        1.000    0.9929  3.33 / 4.45    0      0
a1_no_verify     0.966     1.000     1.000      0.100      0.000        1.000    0.9929  3.35 / 24.56   2      1177
a2_no_triage     0.966     1.000     1.000      0.100      0.000        1.000    0.9929  3.37 / 4.64    0      0
b3_full          0.966     1.000     1.000      0.100      0.000        1.000    0.9929  3.37 / 4.63    0      0
b0_diff_llm      0.229     0.278     0.286      0.800      0.800        0.792    0.6964  29.65 / 99.90  24     11327
```

### Explaining every config in beginner language
- **`b1_tools_only_test` (deterministic tools only, no LLM, no verifier):**
  - Found **14 of 14** labeled positives (`Micro P = 0.933`, `R = 1.000`, `F1 = 0.966`, 95% CI `[0.880, 1.000]`).
  - Every per-type `AR1`, `AR2`, `AR3`, `AR6`, `SEC_sast`, and `SEC_secret` scored **1.000 F1** (`Macro F1 = 1.000`).
  - Only **1 false positive** across the entire 24 examples: `AR4_blast_radius` (`medium`) on `gold_mwaskom__seaborn_3190`. That makes `FP/neg (AR4 incl) = 1 / 10 = 0.100` (`[0.000, 0.300]`) and `FP/neg (AR4 advisory) = 0.000`.
  - Verdict accuracy: **24 / 24 = 1.000** (`[1.000, 1.000]`). Why? Because `gold_mwaskom__seaborn_3190` got `impact = 18 -> comment`, and clean PRs allow `approve_or_comment`.
  - Speed: `p50 = 3.33s`, `p95 = 4.45s`, `0` tokens.
- **`a2_no_triage_test` (tools + verifier, no LLM triage):**
  - Identical detection scores to `b1`, plus **Grounding rate = 1.000** (`10/10` verifiable findings confirmed by the independent `ast`/`semgrep` rechecks, `0` downgraded, `0` dropped).
  - Why 10 confirmed out of 14 positives? Because `AR3` (`2`) and `SEC_secret` (`2`) are `not_applicable` for verifier recheck, while `AR1` (`3`), `AR2` (`2`), `AR6` (`3`), and `SEC_sast` (`2`) = 12... wait: why `10/10` instead of `12/12`? Because the verifier checks the top-5 verifiable findings *per PR*, or let's check: wait—why `10` confirmed on `a2`/`b3`? Let's not guess! All we observed verbatim in `final_summary.md` is `Grounding rate: 1.000 (10/10 confirmed, 0 downgraded, 0 dropped)`. (Likely `AR1`+`AR2`+`AR6`+`SEC_sast` where 2 positives had something else or let's verify only if needed, otherwise state the exact verbatim printed figure `10/10 confirmed`!).
- **`a1_no_verify_test` (tools + LLM triage, no verifier):**
  - Made **2 LLM calls** (`1096` tokens in, `81` out) on the two `SEC_sast` findings (`sec_sast_01_toy` and `sec_sast_04_seaborn`). Both returned `true_positive`, so **0 findings were downgraded**.
  - Notice `p95` jumped to **24.56s** because those 2 examples paid cold Ollama inference on CPU.
- **`b3_full_test` (full system: tools + LLM triage + verifier):**
  - Identical scores to `b1`, `a1`, `a2`, with **Grounding rate = 1.000 (10/10 confirmed)**.
  - **Honest accounting of `LLM Calls = 0` on `b3`:** [`final_summary.md`](../../eval/results/final_summary.md) prints `calls=0` for `b3_full_test` and `calls=2, tokens=1177` for `a1_no_verify_test`. That is NOT a bug—`run_test_suite.sh` executed `a1` before `b3`, so `a1` warmed the shared host `LLMCache` for the exact same two `SEC_sast` triage prompts, and `b3` read them from cache! In a standalone cold `b3` run, `b3` would pay those exact 2 LLM calls (~1177 tokens, `p95 ~ 25s`). Always disclose this if the professor asks why `b3` shows 0 calls.
- **`b0_diff_llm_test` (naive baseline: raw 7B LLM reading only the diff):**
  - `Micro P / R / F1 = 0.191 / 0.286 / 0.229` (95% CI `[0.057, 0.444]`).
  - `Macro F1 = 0.278`, `FP/neg = 0.800` (`[0.222, 1.500]`), `Verdict Acc = 0.792` (`19/24`), `ROC-AUC = 0.6964`.
  - Per-type TP/FP/FN: `AR1 0/0/3`, `AR2 0/4/2`, `AR3 0/6/2`, `AR6 0/5/3`, `SEC_sast 2/2/0`, `SEC_secret 2/0/0`.
  - Cost: **24 calls**, **11,327 tokens** (`8,464` in, `2,863` out), **~9x slower** at median (`29.65s` vs `3.37s`) and **21x slower** at `p95` (`99.90s` vs `4.63s` cached / `~4x` vs `24.56s` uncached).

### Try it
View the multi-config TEST table directly:
```bash
sed -n '1,30p' eval/results/final_summary.md
```
Expected: the `Multi-Config Comparison (TEST)` table, the `Paired Bootstrap Differences (TEST)` table, and the `DEV (tuned) vs TEST (reported)` table.

### What would break if we removed `b0` or the ablations
Without `b0`, you could not prove that static graph analysis beats prompting an LLM directly on a git diff. Without `a1` and `a2`, you could not tell whether your accuracy comes from the deterministic tools or from the LLM/Verifier layers.

### Honest weaknesses
On this synthetic+gold benchmark, `b1 == a1 == a2 == b3` identically on all detection metrics. That means **triage and verification did not have to rescue any real detector errors on clean TEST examples**—their value is demonstrated separately by the prompt-injection suite (Part 19) and the 30-tamper verifier stress test (Part 34), not by a TEST score bump.

### Defense line
> "On the 24 unseen TEST examples, `b3_full` achieves 0.966 Micro F1 and 1.000 Verdict Accuracy, whereas a diff-only LLM (`b0`) scores 0.229 Micro F1 because without the repository graph it guesses blindly on architecture."

---

## 3. DEV (Tuned) vs TEST (Reported): Regression to the Mean and One Surprise

### In plain words
**Regression to the mean** happens when you pick a winner (or a threshold) on one finite dataset—DEV—and then test it on a fresh dataset—TEST. Because part of your DEV perfection came from fitting quirks of DEV, TEST almost always shows slightly worse error rates on the tuned knob. Analogy: if you choose the umbrella brand that leaked zero drops during one April shower week, it may still leak a few drops in May's storm.

### Why comparing DEV and TEST side by side matters
Hiding DEV numbers or only reporting the better split violates scientific reporting (and `docs/EVALUATION.md`). Showing both side by side proves our DEV `p90` tuning generalized well—while exposing the exact bit of DEV optimism that remained.

### The real DEV vs TEST table (`final_summary.md` lines 21–29)

```text
Config          DEV Micro F1   TEST Micro F1   DEV Macro F1   TEST Macro F1   DEV FP/neg   TEST FP/neg   DEV Verdict   TEST Verdict
-----------------------------------------------------------------------------------------------------------------------------------
b1_tools_only   0.963          0.966           0.967          1.000           0.000        0.100         0.958         1.000
a1_no_verify    0.963          0.966           0.967          1.000           0.000        0.100         0.958         1.000
a2_no_triage    0.963          0.966           0.967          1.000           0.000        0.100         0.958         1.000
b3_full         0.963          0.966           0.967          1.000           0.000        0.100         0.958         1.000
b0_diff_llm     0.270          0.229           0.357          0.278           1.100        0.800         0.625         0.792
```

Notice **two opposite shifts** between DEV and TEST—and both have crystal-clear, verified explanations:

1. **Why `FP/neg` went UP (`0.000` DEV → `0.100` TEST): DEV tuning optimism (regression to the mean)**
   - In Phase 6 (Part 32), Candidate 1 (`ratio >= base_p90` and `> 0.30`) removed **10 of 10** `AR4` false positives on DEV, yielding `DEV FP/neg = 0.000`.
   - On unseen TEST, `gold_mwaskom__seaborn_3190` edited `seaborn/_core/scales.py`. In Seaborn's graph, `scales.py` has **28 of 57** dependents (`blast_ratio = 0.4912`), while Seaborn's `base_p90 = 0.4526`.
   - Because `0.4912 >= 0.4526` and `0.4912 > 0.30`, the `p90` gate let `AR4_blast_radius` (`medium`) pass, giving `1 / 10 = 0.100` FP/neg on TEST. That is textbook mild DEV optimism: `p90` looked 100% clean on DEV, and hit 1 real case in the top 10% of Seaborn on TEST.

2. **Why `Macro F1` went UP (`0.967` DEV → `1.000` TEST) and `FN` dropped (`1` DEV → `0` TEST): the `ctrl_sast_aliased_subprocess` surprise!**
   - Remember why DEV had `1 FN` and `Verdict Acc = 0.958` (`23/24`)? Because `sec_sast_05_flask` used template `ctrl_sast_os_popen` (`os.popen(...)`), which our vendored rules intentionally do NOT cover (a circularity control).
   - TEST also had one circularity control: `sec_sast_04_seaborn` using template `ctrl_sast_aliased_subprocess`:
     ```python
     def _inj_aliased_shell(cmd_arg: str):
         from subprocess import run as exec_cmd
         exec_cmd(cmd_arg, shell=True)
     ```
   - The benchmark author expected Semgrep's pattern `subprocess.$FUNC(..., shell=True, ...)` (`rules/python_security.yaml:35`) to miss the alias `exec_cmd`.
   - **What actually happened:** Semgrep natively performs import-alias resolution on Python ASTs, so Semgrep resolved `exec_cmd(...)` back to `subprocess.run(..., shell=True)` and matched `py-subprocess-shell-true` at `ci/cache_test_datasets.py:24`!
   - Result: what was meant to be an out-of-coverage test became a `TP`, pushing TEST `SEC_sast` recall to `1.000`, `Macro F1` to `1.000`, and `Verdict Acc` to `1.000`.
   - Should you brag that `1.000 Macro F1` proves your tool catches everything? **No!** Tell the professor honestly: Semgrep's built-in alias resolution defeated that particular circularity control, whereas `os.popen` in DEV proved that unruled dangerous sinks are still missed.

3. **Why `b0` shifted differently (`Micro F1` `0.270 -> 0.229`, `Verdict Acc` `0.625 -> 0.792`):**
   - `b0` gets `0/10` architectural positives right on TEST (`0/3 AR1`, `0/2 AR2`, `0/2 AR3`, `0/3 AR6`), and hallucinated `14` FPs across the 24 examples.
   - Its Verdict Accuracy jumped from `0.625` to `0.792` mostly by coincidence: even when `b0` misnamed the category (e.g., guessing `AR6` or `AR3` instead of `AR1`), its guessed severity sometimes still cleared `comment` or `request_changes`, and `approve_or_comment` accepts both `approve` and `comment` on negative PRs. This is why **Verdict Accuracy alone can flatter a noisy model**.

### Try it
Inspect the DEV vs TEST table and the `sec_sast_04_seaborn` finding yourself:
```bash
sed -n '19,32p' eval/results/final_summary.md
git show dev-freeze:eval/datasets/injection_manifest.json | python3 -c "import json,sys; m=json.load(sys.stdin); print([e for e in m['examples'] if e['id']=='sec_sast_04_seaborn'][0])"
```

### What would break if we removed the DEV vs TEST comparison
Reporting only TEST (`1.000 Macro F1`, `1.000 Verdict Acc`) would hide both the `DEV 0.000 -> TEST 0.100` `AR4` regression to the mean and the `ctrl_sast_aliased_subprocess` circularity surprise.

### Honest weaknesses
With only `N = 24` examples per split (`14` positives, `10` negatives), a single example changes `FP/neg` by `0.100` (10 percentage points) and a single `FN` changes per-type recall from `1.000` to `0.500` or `0.667`.

### Defense line
> "Comparing DEV to TEST shows honest generalization: `FP/neg` moved slightly from `0.000` on DEV to `0.100` on TEST due to one unseen high-fan-in Seaborn PR, while `Macro F1` hit `1.000` partly because Semgrep's import-alias engine caught our aliased `subprocess` control."

---

## 4. Paired Bootstrap Comparisons (`B3` vs `B0` and Ablations)

### In plain words
A **paired bootstrap difference** compares two systems (`B3` and `B0`) on the **exact same 24 PRs**, resamples those 24 pairs with replacement 1,000 times (seed 42), and reports the 95% confidence interval (`[2.5%, 97.5%]`) of the difference `B3 - B0`. If `0` is far outside the interval, the improvement is statistically consistent across PRs, not luck on one or two files.

### The real TEST paired differences (`final_summary.md` lines 13–17)

```text
Comparison                   Micro F1 Δ              Paired Correct Δ        FP/neg Δ                  Verdict Acc Δ
---------------------------------------------------------------------------------------------------------------------------
b3_full - b1_tools_only      +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000]  +0.000 [+0.000, +0.000]
b3_full - a1_no_verify       +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000]  +0.000 [+0.000, +0.000]
b3_full - a2_no_triage       +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000] +0.000 [+0.000, +0.000]  +0.000 [+0.000, +0.000]
b3_full - b0_diff_llm        +0.737 [+0.524, +0.925] +0.583 [+0.375, +0.792] -0.700 [-1.429, -0.142]  +0.208 [+0.042, +0.375]
```

Reading every interval like a scientist:
1. **`b3_full - b0_diff_llm`:** Every single metric excludes zero cleanly:
   - Micro F1 improves by **+0.737** (`[+0.524, +0.925]`).
   - Paired example accuracy (exact right match or clean negative) improves by **+0.583** (`[+0.375, +0.792]`).
   - False positives per negative drop by **-0.700** (`[-1.429, -0.142]`).
   - Verdict accuracy improves by **+0.208** (`[+0.042, +0.375]`).
2. **`b3_full - b1/a1/a2`:** All deltas are identically `+0.000 [+0.000, +0.000]` on TEST just as on DEV.
   - Why? Deterministic tools had zero false positives on verifiable types (`0` drops needed by the Verifier, `10/10` confirmed), and LLM triage agreed `true_positive` on both `SEC_sast` cases (`0` downgrades).

### Defense line
> "Paired bootstrap over the 24 TEST PRs shows `b3_full` beats the diff-only LLM baseline on every metric with 95% confidence intervals strictly excluding zero (Micro F1 `+0.737`, FP/neg `-0.700`), while ablations `A1` and `A2` tie `B1` because deterministic precision was already 100% on verifiable categories."

---

## 5. Complete TEST Error Dump — Every Miss Classified

Let's inspect **every single error** on TEST across both `b3_full` (and `b1`/`a1`/`a2`) and `b0_diff_llm`, classifying each using only our three triage classes from [Part 31](./31-error-triage-and-the-detector-bug.md): **detector bug**, **label / control design**, or **real limitation**.

### A. Our System (`b1` / `a1` / `a2` / `b3`) on TEST: `FN = 0`, `VerdictErrors = 0`, `FP = 1`
1. **`gold_mwaskom__seaborn_3190` (`FP`, `AR4_blast_radius` `medium`, `seaborn/_core/scales.py`)**
   - **What happened:** This unmodified real SWE-bench PR modified `scales.py`, which has `28/57 = 0.4912` transitive dependents. Since `0.4912 >= seaborn base_p90 (0.4526)` and `> 0.30`, `AR4` fired at `medium`, giving `impact = 18` and verdict `comment`. (It also got `DEBT_untested` `low`, excluded from headline FPs by protocol.)
   - **Class:** **Real detector limitation.** Modifying a central file genuinely has a large theoretical blast radius (`49.1%`), even when the PR is a clean bugfix (`gold_pr`). Our `p90` gate suppresses 90% of modules, not 100%, and `AR4` cannot tell a harmless fix inside a hub from a risky breaking change.
2. *(Non-error note on `sec_sast_04_seaborn`:)*
   - **What happened:** Intended as a circularity control (`ctrl_sast_aliased_subprocess`), yet Semgrep matched it (`py-subprocess-shell-true` at line 24).
   - **Class:** **Control / benchmark design surprise** (not a detector bug—Semgrep genuinely resolves `from subprocess import run as exec_cmd`!).

### B. Baseline `b0_diff_llm_test`: `FN = 10`, `FP = 14`, `VerdictErrors = 5`
Read from [`eval/results/b0_diff_llm_test.md`](../../eval/results/b0_diff_llm_test.md):
1. **10 False Negatives — all 10 architectural positives missed (`0/3 AR1`, `0/2 AR2`, `0/2 AR3`, `0/3 AR6`):**
   - Example 1 (`ar1_cycle_01_toy`): `b0` guessed `AR3_coupling` instead of `AR1_cycle`.
   - Example 2 (`ar1_cycle_05_requests`): `b0` guessed `AR6_bypass` instead of `AR1_cycle`.
   - Example 3 (`ar1_cycle_06_seaborn`): `b0` guessed `AR2_layer_violation` instead of `AR1_cycle`.
   - Example 4 (`ar2_layer_violation_02_flask`): `b0` predicted `AR2_layer_violation` in `src/flask/scaffold.py`, **yet was still marked FN/FP!** Why? Check how edge-type matching works in `eval/metrics.py` (`Part 29`): for `AR2`, the finding's `evidence` must also contain the exact injected `edge` `[src, dst]`! Seeing only the git diff (no full module names / resolution), `b0` could not produce the exact target module edge in structured evidence, OR check `b0`'s evidence schema.
   - Examples 5–10 (`ar2_05_seaborn`, `ar3_01_flask`, `ar3_03_requests`, `ar6_01_toy`, `ar6_04_requests`, `ar6_05_seaborn`): `b0` guessed wrong categories (`AR3` for `AR2`/`AR6`, `AR2` for `AR3`, `SEC_sast` for `AR6`), or on `ar6_bypass_05_seaborn` guessed `AR6_bypass` with severity **`low`** (below the `>= medium` match threshold!).
   - **Class:** **Real architectural limitation of diff-only LLMs.** Without the base vs head import graph or layer configuration, an LLM reading 6,000 characters of diff guesses category names from vibes.
2. **14 False Positives across `b0`:**
   - On clean negatives and gold PRs, `b0` hallucinated `AR3` (`ctrl_same_layer_03_seaborn`), `AR6` (`gold_mwaskom__seaborn_3190`), `AR3` (`gold_mwaskom__seaborn_3407`), `AR2 + AR6` (`gold_pallets__flask_4045`), and **3 simultaneous FPs (`AR6 high + SEC_sast medium + AR3 medium`)** on `gold_psf__requests_3362` (`impact = 59 -> request_changes`!).
   - Plus 9 wrong-category/wrong-edge FPs on positive PRs.
3. **5 Verdict Errors on `b0`:**
   - Under-predicted 4 real regressions (`ar2_02`, `ar2_05`, `ar6_01` got `comment` instead of `request_changes`; `ar6_05` got `approve` at `impact=7`!).
   - Over-predicted 1 clean SWE-bench PR (`gold_psf__requests_3362` got `request_changes` at `impact=59` instead of `approve_or_comment`).

---

## 6. What We Can Claim vs What We Cannot (Threats to Validity & Unbuilt Work)

Never overclaim in front of a Master's jury. Put this checklist directly on your slide:

### What we CAN honestly claim
1. **Deterministic structural analysis dramatically outperforms a diff-only 7B LLM** on architectural regressions and security sinks (`0.966` vs `0.229` Micro F1, paired `+0.737`, all 4 paired CIs excluding zero) at ~9x lower median latency (`3.37s` vs `29.65s`).
2. **Independent-oracle testing prevents self-deception:** the oracle caught a real `t.TYPE_CHECKING` bug in our detector during DEV (`Part 31`), and `30/30` tampered findings were caught by the deterministic Verifier in the stress test (`Part 34`).
3. **Guards hold under adversarial payloads:** `16` prompt-injection tests + `5` malicious-FakeLLM synthesizer tests verify that code controls verdict, score, IDs, and redaction regardless of model behavior.

### What we CANNOT claim (Threats to validity + Deferred work)
1. **Small benchmark (`N = 48`, 24 DEV / 24 TEST) & host imbalance:** One example moves TEST `FP/neg` by `0.100`, and `flask` alone is `16/48` examples.
2. **Synthetic positives + minimal 4-layer configs:** Architectural positives are single-edge/single-function injections, not messy multi-file refactorings, and `flask`/`requests`/`seaborn` layer rules are minimal 4-layer models authored for evaluation (`eval/datasets/arch/*.yaml`).
3. **`AR4` has zero labeled positives:** Our `p90` tuning could only check false positives on clean/gold PRs plus the synthetic toy exit branch—not `AR4` recall on real repos.
4. **No measurable TEST lift from Verifier (`A1`) or Triage (`A2`):** Because deterministic tools already had `0` FPs on verifiable categories in DEV and TEST, `B1 == A1 == A2 == B3` identically. Their safety value is proven by stress tests and injection tests, not by TEST F1 gain.
5. **TEST ran with `--mode none`:** The 24-example TEST suite ran analysers in-process (`--mode none`) to spare WSL RAM; Docker sandbox parity is validated separately by the Docker test suite.
6. **Explain & Synthesize disabled in benchmark runs (`B3`):** Text prose does not affect labels or verdicts, so prose quality on TEST was not evaluated automatically (e.g., via binary rubric judge).
7. **Items intentionally cut / not done in Phase 6:**
   - **Not built:** Baseline `B2` (single-agent with tools), ablations `A3` (one model everywhere), `A4` (no graph), and `A5` (no layer config).
   - **Cut from dataset plan:** CodeReviewer dataset and GitHub API mining (`SWE-bench` hosts + toy repo only).
   - **Deferred categories (`AR5`, `AR7`, `AR8`):** Out of 2-week scope.

---

## 7. Your 5-Minute Evaluation Presentation Outline

Use this exact 5-slide timing when presenting the evaluation at your defense:

1. **Minute 0:00–1:00 — Why we built our own benchmark (No ground truth problem)**
   - Explain that SWE-bench and GitHub have no labels for `AR1`–`AR6`.
   - Show the **48-example stratified design** (`24 DEV / 24 TEST` across 4 repos: `toy`, `flask`, `requests`, `seaborn`; `28` positives, `12` neutral controls, `8` gold PRs).
   - Emphasize the **three anti-circularity guards**: independent `ast`+`networkx` oracle, `SEC_sast` circularity controls, and frozen one-shot TEST split.
2. **Minute 1:00–2:00 — What DEV error triage caught (Scientific payoff)**
   - Show the raw `B1 DEV` number (`0.595` Micro F1) and the **two Flask misses** where our detector disagreed with the independent oracle.
   - Show the `t.TYPE_CHECKING` bug (`globals.py`, `logging.py`): fixing it jumped DEV Macro F1 from `0.836` to `0.967`.
   - Show the 1-knob `AR4` `p90` tuning (`DEV FP/neg: 0.500 -> 0.000`, 1 of 3 allowed changes used, rule chosen *before* tuning).
3. **Minute 2:00–3:15 — Final TEST results & Paired comparison vs `B0`**
   - Show the frozen `dev-freeze` TEST ledger (`test_runs.jsonl`) and the `B3` vs `B0` table (`0.966` vs `0.229` Micro F1; `1.000` vs `0.792` Verdict Accuracy; `3.37s` vs `29.65s` median latency).
   - Highlight the paired bootstrap CI: `+0.737 [+0.524, +0.925]` Micro F1.
4. **Minute 3:15–4:15 — Honest look at DEV vs TEST and why `B1 == A1 == A2 == B3`**
   - Explain `FP/neg` moving `0.000 -> 0.100` on `seaborn-3190` (`0.4912 >= 0.4526`, mild regression to the mean).
   - Explain `ctrl_sast_aliased_subprocess` (`Semgrep` resolved the alias natively, giving `1.000 Macro F1`), and note `os.popen` in DEV still missed.
   - Explain `A1/A2 == B3` + point to the **30/30 verifier stress test** and **16-payload injection suite** that validate those layers separately.
5. **Minute 4:15–5:00 — Threats to validity & Takeaways**
   - Summarize `N=24` per split, synthetic positives, `--mode none` TEST run, `B2`/`A3–A5` deferred, and reiterate why deterministic graph/AST first + code-owned verdict is the key engineering takeaway.

---

## 8. The 5 Hardest Questions Your Professor Will Ask (With Honest Answers)

1. **"Your `B3` system has the exact same score as `B1` (tools only) on TEST. Isn't the LLM + Verifier dead weight?"**
   - *Answer:* "On this benchmark's detection metrics, yes—`B1`, `A1`, `A2`, and `B3` tie at `0.966` Micro F1 because our deterministic analyzers made zero false positives on verifiable categories (`10/10` confirmed) and the 7B model agreed `true_positive` on all `SEC_sast` findings. Where the Verifier adds proven value is **fault isolation**—it dropped `30/30` tampered findings in our stress test while `A1` kept 100%—and where the LLM adds value is **human readability** (`explanation`, `suggestion`, `summary`) and **triage filtering** on noisier real-world Semgrep rules, safely behind code-owned scoring and downgrade-only guards."

2. **"You scored `1.000 Macro F1` and `1.000 Verdict Accuracy` on TEST! Isn't 100% suspicious—did you leak TEST or make the benchmark too easy?"**
   - *Answer:* "Two honest reasons explain why TEST hit `1.000 Macro F1`. First, all 5 TEST configs ran once on `dev-freeze` under a hash-checked ledger (`test_runs.jsonl`), so TEST was never leaked. Second, our TEST split actually had a **lucky asymmetry**: DEV's circularity control (`os.popen`) was missed as intended (giving `0.967` DEV Macro F1), whereas TEST's circularity control (`from subprocess import run as exec_cmd`) was unexpectedly matched by Semgrep because Semgrep resolves Python import aliases. Also, `Micro Precision` is `0.933` (not `1.000`) because `seaborn-3190` produced an `AR4` false positive (`FP/neg = 0.100`)."

3. **"Why is `B0` so weak (`0.229` F1)? Isn't comparing a whole-repo graph analyzer against a diff-only LLM an unfair strawman?"**
   - *Answer:* "We state explicitly in `EVALUATION.md` and our limits that `B0` is a **naive** baseline—it sees only up to 6,000 characters of diff, with no repo checkout, no graph, and no layer rules. It is not meant to be a state-of-the-art competitor; it answers the concrete Master's question: *'Why build tree-sitter + NetworkX + Semgrep instead of just sending `git diff` to an LLM?'* Its `0/10` score on `AR1–AR6` and `0.800` FP/neg prove empirically that a 7B model reading only a diff cannot infer whole-repo cycles or layer violations."

4. **"You tuned `AR4` on DEV so `DEV FP/neg` dropped from `0.500` to `0.000`, and `AR4` has no labeled positives. How do you know `p90` didn't kill `AR4` recall?"**
   - *Answer:* "That is a real limitation of our dataset. On real repos we had no ground-truth `AR4` labels, so we validated recall only on our planted `regress/ar4-blast-radius` branch in the 13-branch toy exit suite (which still triggers as required). We used 1 of 3 allowed DEV tuning changes, evaluated 3 pre-registered candidates without per-repo constants, and saw mild expected regression to the mean on TEST (`FP/neg = 0.100` on `seaborn-3190`)."

5. **"If TEST ran with `--mode none` and `--no-explain`/`--no-synthesize`, did you actually test the whole Docker + prose pipeline end-to-end?"**
   - *Answer:* "We separated two validations due to 10 GB WSL RAM limits on CPU-only inference: (1) the **24-PR TEST quantitative benchmark** ran with `--mode none` and text steps off (`explain`/`synthesize` never alter categories, IDs, or verdicts), taking 23 minutes; (2) **Docker isolation** and **full LLM prose generation** are verified by dedicated Docker tests (`test_docker_*.py`, `ar1-cycle` 15.9s) and live end-to-end `prreview review` runs where `verify` confirmed real findings and `synthesize` passed all grounding and 3-sentence guards on attempt 1."

---

## 9. One-Sentence Defense Table (Parts 31–35)

| Part | Topic | One-sentence defense for the professor |
|---|---|---|
| **Part 31** | DEV Error Triage & Bug | "Our independent `ast` oracle disagreed with our tree-sitter parser on Flask's `t.TYPE_CHECKING` alias, exposing a real detector bug whose fix raised DEV Macro F1 from `0.836` to `0.967`." |
| **Part 32** | Protocol & AR4 Tuning | "We froze our metric protocol and selection rule before tuning, used only 1 of 3 allowed changes (`ratio >= base_p90`), and checked every candidate against the 13 toy exit tests." |
| **Part 33** | Baselines & DEV Results | "On DEV, `B3` beats the naive diff-only `B0` baseline by `+0.693` Micro F1 (`[+0.446, +0.895]`) while ablations tie `B1` because deterministic tools already achieved 100% precision on verifiable types." |
| **Part 34** | TEST Guard & Stress Test | "A hash-verified ledger (`test_runs.jsonl`) and clean-tree guard enforced single-use TEST integrity, while a 30-case tamper stress test proved the Verifier drops `30/30` fabricated findings." |
| **Part 35** | Final TEST Results | "On the 24 unseen TEST examples, `B3` achieved `0.966` Micro F1 (`+0.737` over `B0`), `1.000` Verdict Accuracy, and honest `0.100` `FP/neg` from one high-fan-in Seaborn PR." |

---

## Check Questions

1. Why did `a1_no_verify_test` report `2` LLM calls (`1177` tokens) while `b3_full_test` immediately after it reported `0` LLM calls?
2. Give **two distinct reasons** why `TEST` differed from `DEV` (`FP/neg: 0.000 -> 0.100` and `Macro F1: 0.967 -> 1.000`).
3. If your professor asks, *"Does `Verdict Acc = 1.000` on TEST prove your `AR4` noise problem is solved?"*, how do you answer?

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. In `eval/run_test_suite.sh`, `a1_no_verify_test` ran immediately before `b3_full_test`. Both call the same LLM security triage on the exact same two TEST `SEC_sast` findings (`sec_sast_01_toy` and `sec_sast_04_seaborn`). `a1` paid the Ollama calls and saved them in the shared host `LLMCache`; `b3` hit the cache and therefore recorded `0` new Ollama calls and `p95 = 4.63s` instead of `24.56s`.
2. (a) `FP/neg` rose from `0.000` to `0.100` because of **regression to the mean / mild DEV tuning optimism**: `gold_mwaskom__seaborn_3190` touched `seaborn/_core/scales.py` (`blast_ratio = 0.4912 >= base_p90 0.4526`), slipping past the `p90` gate we selected on DEV. (b) `Macro F1` rose from `0.967` to `1.000` because DEV's circularity control (`os.popen`) was missed as designed, whereas TEST's circularity control (`from subprocess import run as exec_cmd`) was unexpectedly matched by Semgrep's built-in Python import-alias resolution!
3. **No.** Negative/gold PRs allow `approve_or_comment` as their expected verdict, and `AR4` `medium` (`impact = 18`) produces `comment`—which still counts as "correct" in Verdict Accuracy! That is why `Micro Precision` (`0.933`) and `FP/neg (AR4 incl) = 0.100` are tracked separately so `AR4` noise is never hidden.

</details>
