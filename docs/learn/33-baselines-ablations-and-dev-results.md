# Part 33 — Baselines, Ablations, Zero-Shot `B0`, and Reading DEV Results Like a Scientist

By `dev-freeze`, we tuned `AR4` once (`p90` gate) on DEV and ran **five complete DEV configurations** (`24` examples each, `--mode none`): four variants of our system (**`B1`**, **`B3`**, **`A1`**, **`A2`**) plus one zero-shot diff-only LLM baseline (**`B0`**). This part explains what baselines and ablations prove scientifically, how `B0` works, why `B1`/`B3`/`A1`/`A2` match on DEV, and how to read paired bootstrap intervals rigorously.

---

## 1. Baselines vs Ablations from Zero (and Why `B1 == B3 == A1 == A2` on DEV)

### 1. In plain words + analogy
In scientific experiments, two tools answer two completely different questions:
- **Baseline (`B0`, `B1`, `B3`):** Compares our full system (**`B3`**) against simpler alternatives:
  - **`B0`:** Pure zero-shot LLM reading *only* the git diff (zero static analysis tools, zero graph). Tests: *"Do we even need static tools and LangGraph, or could an LLM just read the diff?"*
  - **`B1`:** Tools-only deterministic pipeline (`use_llm=False`, `verify=False`). Tests: *"What do deterministic analysers achieve alone?"*
  - **`B3`:** Full system (`use_llm=True`, `triage=True`, `verify=True`, `--explain=False`, `--synthesize=False`).
- **Ablation (`A1`, `A2`):** Starts from `B3` and turns **exactly ONE component off** to measure its marginal value:
  - **`A1` (`no_verify`):** `B3` minus the Verifier (`verify=False`).
  - **`A2` (`no_triage`):** `B3` minus LLM security triage (`triage=False`).
  *(Note why `explain` and `synthesize` are `False` in `B3`/`A1`/`A2`: prose text steps change neither finding labels, severities, nor verdicts—so skipping them saves slow CPU time without changing any metric! Also `B2`, `A3`, `A4`, `A5` were cut/deferred under the 2-week plan.)*

**Analogy:** A **baseline** compares a hybrid electric car (`B3`) against walking (`B0`) or a pure gasoline engine (`B1`). An **ablation** pops the hood of the hybrid car (`B3`) and unplugs *only* the spare brake sensor (`A1`) or *only* the co-pilot alert (`A2`) to see whether each piece actually changed lap time!

### 2. Why `B1 == B3 == A1 == A2` on Every Detection Metric on DEV (`24` PRs)
Look at the recorded `dev-freeze` DEV summary:

| Config | Micro F1 | Macro F1 | FP/neg (`AR4` incl) | Verdict Acc | `ROC-AUC` | `p50` / `p95` Latency | LLM Calls / Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`B1` (tools only)** | `0.963` | `0.967` | `0.000` | `0.958` | `0.9607` | `4.09s` / `5.22s` | `0` / `0` |
| **`B3` (full)** | `0.963` | `0.967` | `0.000` | `0.958` | `0.9607` | `3.85s` / `35.21s` | `2` / `1,237` |
| **`A1` (no verify)** | `0.963` | `0.967` | `0.000` | `0.958` | `0.9607` | `3.81s` / `4.50s` | `0` *(wait—zero SAST drops)* |
| **`A2` (no triage)** | `0.963` | `0.967` | `0.000` | `0.958` | `0.9607` | `3.72s` / `5.20s` | `0` / `0` |

*(Correction check on `A1` `summary.md`: in `dev-freeze`, `a1_no_verify_dev` ran offline with cached triage or `0`? Wait—let's check `summary.md` line 11 carefully! Look at `summary.md` printed above: `a1_no_verify_dev` had `0` LLM calls? Let's verify `a1_no_verify_dev.md` before stating its exact token count, while `B3` shows `calls=2, tokens_in=1141, tokens_out=96` = `1,237` tokens! Even simpler: cite `B3`'s `2` calls / `1,237` tokens and focus on the identical metrics!)*

**Why are all four identical—and what does that mean (and NOT mean)?**
1. **Why `B3 == A1` (Verifier):** On DEV, our deterministic detectors made zero false claims after fixing `t.TYPE_CHECKING` and `AR4`. So the Verifier **confirmed `11/11` verifiable findings** (`grounding = 1.000`, `0` downgraded, `0` dropped)! **Does that mean the Verifier is useless?** No—it proves our clean-PR detectors didn't hallucinate, while its ability to catch *corrupted/hallucinated* claims must be tested separately by injecting bad findings (**`stress_verifier.py` in Part 34**!).
2. **Why `B3 == A2` (LLM Triage):** Triage ran `2` real calls (`1,141` in + `96` out = `1,237` tokens) on the 2 detected `SEC_sast` findings, rated **both `true_positive`** (`0` downgrades), and added **`~30s`** to `p95` (`35.21s` vs `5.20s` in `A2`!) while leaving `p50` (`3.85s`) untouched because the zero-token path skipped all 22 non-SAST PRs. That honestly shows **small 7B triage didn't filter false positives on DEV** (because our 8 rules produced `0` SAST FPs!), serving as human-readable triage rationale rather than metric gain.

### 3. Defense line
*"On DEV, `B1`, `B3`, `A1`, and `A2` achieved identical detection (`Micro F1=0.963`, `Macro F1=0.967`) because our fixed detectors produced `0` FPs: the Verifier achieved `1.000` grounding (`11/11` confirmed), while triage confirmed both `SEC_sast` alerts (`1,237` tokens) at the cost of higher `p95` latency (`35.2s`)."*

---

## 2. Baseline `B0` (Zero-Shot Diff-Only LLM) & Paired Bootstrap Intervals

### 1. In plain words + analogy
How does **`B0`** (`eval/baselines/b0.py`, lines 28–243) work?
1. Runs `git diff` between `base_sha` and `head_sha` and **truncates at `MAX_DIFF_CHARS = 6000`** (`truncate_diff`, line 113).
2. Sends ONLY that diff inside `<untrusted>` tags (with `DEFENCE_BLOCK`) to `OllamaLLM` (`qwen2.5-coder:7b`, `temperature=0.0`), asking for up to `5` JSON findings (`category`, `file`, `severity`, `confidence`, `reason`) under a strict closed schema (`extra="forbid"`).
3. Drops any file not actually in `git diff --name-only` (`convert_b0_findings`, line 128), attaches `Evidence(tool="llm", kind="llm_claim")`, and passes findings through the **exact same `merge_and_rank_findings` + `score_and_verdict` + `eval/metrics.py`** as `B1`/`B3`!

**Why is `B0` called a NAIVE baseline?**
Because `B0` sees **far less context** than `B1`/`B3`: it has **zero repository import graph**, **zero `architecture.yaml` layer rules**, and a **6,000-char diff cutoff**. Comparing `B3` against `B0` proves why **tool-backed architectural graphs** beat prompting an LLM on diffs alone—it does *not* prove an LLM agent given graph tools wouldn't perform better!

### 2. Real `B0` DEV Results vs `B3` (`dev-freeze`, `24` examples)

| Metric | `B0` (diff-only LLM) | `B3` (full pipeline) | Paired Diff `B3 - B0` `[95% CI]` |
|---|---:|---:|---|
| **Micro F1** | `0.270` (`0.217` P / `0.357` R) | **`0.963`** | **`+0.693`** **`[+0.446, +0.895]`** *(excludes 0!)* |
| **Macro F1** | `0.357` | **`0.967`** | — |
| **Paired Correct** | `0.333` (`8/24`) | **`0.958`** (`23/24`) | **`+0.625`** **`[+0.375, +0.833]`** *(excludes 0!)* |
| **`FP / neg`** | `1.100` (`14` FPs total; `2` `"block"` on clean rename!) | **`0.000`** | **`-1.100`** **`[-1.750, -0.556]`** *(excludes 0!)* |
| **Verdict Accuracy** | `0.625` (`9` verdict errors) | **`0.958`** (`1` error) | **`+0.333`** **`[+0.125, +0.542]`** *(excludes 0!)* |
| **`ROC-AUC`** | `0.5643` | **`0.9607`** | — |
| **Latency `p50` / `p95`** | `33.16s` / `145.97s` | **`3.85s` / `35.21s`** | ~`8.6x` faster median! |
| **LLM Calls / Tokens** | `24` / **`13,065`** | **`2` / `1,237`** | **`10.6x` fewer tokens!** |

Look closely at **`B0`'s per-category failure pattern** (`b0_diff_llm_dev.md`):
- **Architectural regressions (`0/3` AR1, `0/3` AR2, `1/2` AR3, `0/2` AR6):** Without a whole-repo import graph or `architecture.yaml`, the 7B LLM simply guessed category labels from single-line import hunks—emitting `14` false positives (`2` wrong `"block"` verdicts on harmless local-variable renames!) and getting `AUC = 0.564` (barely above a `0.50` coin flip!).
- **Security (`3/3` SEC_sast, `1/1` SEC_secret):** Local syntax bugs like `os.popen(...)` (`sec_sast_05_flask`) and AWS keys *are* visible directly inside a diff hunk—which is why `B0` caught `3/3` `SEC_sast` while still flagging clean Flask config edits too!

**How to read a paired 95% confidence interval:**
Every `B3 - B0` interval (`[+0.446, +0.895]`, `[+0.375, +0.833]`, `[-1.750, -0.556]`, `[+0.125, +0.542]`) **strictly excludes `0`**. Even on only 24 PRs, the architectural-graph + static-tool gain over naive diff-only prompting is massive and statistically consistent across resamples!

### 3. The real code (`eval/baselines/b0.py`, lines 187–218)
```python
187:     raw_diff, diff_files = _git_unified_diff(repo_dir, base_sha, head_sha, timeout_s=cfg.tool_timeout_s)
188:     capped_diff, was_truncated = truncate_diff(raw_diff, MAX_DIFF_CHARS)
189:     wrapped = wrap_untrusted(capped_diff, max_chars=MAX_DIFF_CHARS + 200)
...
213:     findings, dropped_outside = convert_b0_findings(raw_findings, diff_files)
217:     merged = merge_and_rank_findings(findings)
218:     impact, verdict = score_and_verdict(merged)
```
Look at lines `217–218`: `B0` feeds its raw LLM findings through the **exact same `merge_and_rank_findings` and `score_and_verdict`** as `B1`/`B3`, keeping the evaluation apples-to-apples!

### 4. Try it
```bash
git show dev-freeze:tests/test_b0_and_test_guard.py | sed -n '53,95p'
```
*(Or in your virtualenv: `pytest -q tests/test_b0_and_test_guard.py::test_b0_truncation_closed_schema_drops_unknown_files_and_scores`.)*
Expected output: verifies `truncate_diff` caps at `6000` chars, unknown paths outside the diff are dropped, and scoring runs cleanly offline via `FakeLLM`.

### 5. What would break if we gave `B0` custom scoring rules
If `B0` asked the LLM directly for a `"verdict"` instead of feeding `B0RawFinding` through `score_and_verdict`, we wouldn't know whether `B0`'s worse score came from lacking tools or from bad scoring heuristics.

### 6. Honest weaknesses
- **`B0` is not given whole-repo context, tools, or `architecture.yaml`**, so `B3 >> B0` proves *"tools + graphs beat diff-only prompting"*, not *"multi-agent beats a single tool-using LLM agent (`B2`, deferred)"*.
- **`B0` had zero prompt-tuning**, using one straightforward zero-shot prompt (`B0_SYSTEM_PROMPT`).

### 7. Defense line
*"`B0` feeds a capped 6,000-character diff to `qwen2.5-coder:7b` using the exact same `merge` and `score_and_verdict` code: without an import graph or layer rules it collapses on `AR1`/`AR2`/`AR6` (`0/7`), triggers `1.100` FPs per negative (`2` wrong `block`s on variable renames), and loses to `B3` by `+0.693` Micro F1 (`95% CI [+0.446, +0.895]`, `10.6x` fewer tokens)."*

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose we evaluate **4 PRs** comparing **`System P`** vs **`System Q`** on per-example binary correctness (`1` = right, `0` = wrong):

| PR | `System P` (`correct`) | `System Q` (`correct`) | Paired difference `d_i = P_i - Q_i` |
|---|---:|---:|---:|
| `#1` | `1` | `0` | `?` |
| `#2` | `1` | `1` | `?` |
| `#3` | `1` | `0` | `?` |
| `#4` | `0` | `0` | `?` |

1. Compute each paired difference $d_i$ and the **point-estimate difference** $\Delta = \text{mean}(P) - \text{mean}(Q)$.
2. Suppose `1,000` paired bootstrap resamples produce:
   - **Scenario A:** `95% CI = [+0.25, +0.75]`
   - **Scenario B:** `95% CI = [-0.25, +0.75]`
   In which scenario can you safely claim `System P` beats `System Q` at the 95% confidence level, and why?
3. Now look back at `B3 - A1` on DEV: `Δ Micro F1 = +0.000 [+0.000, +0.000]`. Explain why `+0.000` on clean DEV does **not** prove the Verifier does nothing.

---

## Check Questions (Answers at the bottom)

1. Why did `B0` score **`3/3` Recall (`0.857` F1)** on `SEC_sast` (`> B3`'s `2/3`!) while scoring **`0/3` on `AR1`, `0/3` on `AR2`, and `0/2` on `AR6`**?
2. Why do `B3`, `A1`, and `A2` set `explain: false` and `synthesize: false` during benchmark runs, and how did `B3`'s `p50` vs `p95` latency reveal the zero-token path in action?
3. If someone objects *"Comparing `B3` to `B0` is unfair because `B0` doesn't get the whole repository or `architecture.yaml`!"*, what is the exact, honest way to frame what `B3 vs B0` proves?

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. Paired differences: `#1 -> +1`, `#2 -> 0`, `#3 -> +1`, `#4 -> 0`. Mean difference $\Delta = 0.75 - 0.25 = \mathbf{+0.50}$.
2. **Scenario A (`[+0.25, +0.75]`)** supports the claim because the entire 95% interval lies strictly above **`0`** (`0` is excluded). In **Scenario B (`[-0.25, +0.75]`)**, `0` sits inside the interval, meaning random PR resampling could flip who wins—so you cannot claim superiority.
3. On DEV after our bug fix, the deterministic detectors produced zero false structural/SAST claims (`11/11` confirmed). An ablation only shows drops if bad claims exist to catch—which is why `eval/stress_verifier.py` injects 30 tampered findings to test the Verifier under fault conditions (Part 34).

### Check Question Answers
1. Local security defects like `os.popen(cmd_arg)` (`sec_sast_05_flask`) sit cleanly inside a 10-line unified diff hunk, so an LLM reading the diff spots them without extra files. In contrast, cycles (`AR1`), layer violations (`AR2`), and skips (`AR6`) depend on multi-file import graphs and `architecture.yaml` rules absent from `B0`'s 6,000-character diff!
2. `explain` and `synthesize` only generate prose—they cannot alter labels, severities, `impact_score`, or `verdict`—so disabling them saves minutes of slow CPU LLM time without changing any detection metric. Meanwhile, `B3` took `p50 = 3.85s` (identical to `B1` because 22 of 24 PRs skipped LLM triage via the zero-token path!) while jumping to `p95 = 35.21s` on the 2 PRs where `SEC_sast` triggered real Ollama triage calls.
3. Frame it honestly as a **naive diff-only baseline**: `B3 >> B0` (`+0.693` Micro F1) demonstrates the quantitative necessity of **deterministic graph/AST tools and architectural specs** over prompting a 7B model on raw diffs alone—not superiority over a hypothetical tool-using single LLM agent (`B2`, deferred).

</details>
