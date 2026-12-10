# Part 27 — Evaluation Principles, Circularity Guards, and the Independent Oracle (`eval/oracle.py`)

This is the part your professor will examine hardest during your defense. In Phase 5b (commit `0ff688d`), we built our evaluation benchmark because **none of SWE-bench, CodeReviewer, or GitHub PR data comes with labels for architectural regressions (`AR1`–`AR6`)**. Without ground-truth labels, how do you measure precision, recall, or false positives honestly?

> **Scope note (`0ff688d`):** All code excerpts and counts below read commit `0ff688d` directly (before Phase 6 updates).

---

## 1. Ground Truth from Zero: Labels by Construction & Data Leakage

### 1. In plain words + analogy
In supervised machine learning, you normally start with an existing labeled dataset (`(X, y)`). Here, no dataset tells you *"this real PR created an `AR1` cycle on line 14"*.

So Decision **D7** uses **fault injection / mutation testing** to generate **labels by construction**:
1. Start from a clean commit (`base_sha`) in either our toy repo or a real SWE-bench repository (`flask`, `requests`, `seaborn`).
2. Programmatically inject **one** controlled fault (e.g., insert `from pkg import top` into `mid2` to create an `AR2` upward import), OR **one** harmless edit (e.g., add a docstring), alongside **8 unmodified real SWE-bench gold PRs**.
3. Because *we* chose the exact fault before running our tool, **the ground-truth label (`category`, `file`, `edge`, `layers`, `expected_min_verdict`) is known at creation time**, never guessed by our detectors!

**Equally important — the frozen 50/50 DEV/TEST split & Data Leakage:**
We split the `48` examples (`seed=42`) using **stratified sampling** (preserving proportional category ratios within `±1` example) into **`24` DEV** and **`24` TEST** examples (`InjectionManifest` in `eval/oracle.py`).
- **Rule:** You may inspect errors, adjust weights (`W_CAT`), or refine prompts on **DEV only**.
- **Data leakage:** If you look at TEST failures and tweak your code afterward, TEST becomes contaminated—you end up measuring memorization rather than generalization! TEST stays untouched until one clean final run per configuration.

**Analogy:** Designing an exam for a new metal detector by burying 12 known coins (`positives`) and 12 plastic bottle caps (`negatives`) in a sandbox yourself (`labels by construction`)—and locking half the field behind a curtain (`TEST split`) until the final live grading!

### 2. Why THIS project needs it & Course Link
- **Decision D7 & Course Ch.1 (§7):** Follows the course principle of **objective, code-computed evaluation** rather than noisy 1–5 subjective LLM-as-judge ratings.
- **Code vs `docs/EVALUATION.md`:** `docs/EVALUATION.md` (`line 6`) originally targeted `~60–80 examples` (and `~15` SEC templates / `10–15` AR3 edges / `import-linter` cross-check on `line 31`). Under the 2-week schedule (`0ff688d`), we froze **`48` examples** (`24 DEV` / `24 TEST`), default `AR3` `k=9`, `5` `SEC_sast` + `3` `SEC_secret`, and used our own `ast` + `networkx` oracle directly instead of `import-linter`.

### 3. The 60-Second Defense Answer: *"How do you know it works without ground-truth labels?"*
> *"Professor, no public dataset labels architectural regressions—using our own detector to label PRs would be circular tautology.*
>
> *Instead, Decision D7 uses **mutation injection (labels by construction)**: starting from clean commits in `flask`, `requests`, `seaborn`, and our toy repository, our generator injects one unambiguous defect (or a harmless control) and verifies it with an **independent oracle** (`eval/oracle.py`) forbidden by unit test from importing any `prreview` detector.*
>
> *To prevent cherry-picking, we split the 48 examples 50/50 by seed (`seed=42`, stratified) into DEV (24) and TEST (24), include 8 unmodified real SWE-bench PRs, and plant deliberate `SEC_sast` circularity controls (`40%`) that our Semgrep rules miss by design—so recall is a real, honest measurement."*

---

## 2. The Circularity Trap & Our Three Guards Against It

### 1. In plain words + analogy
Suppose you write a bug detector `D`, and then evaluate `D` by writing a benchmark generator that calls `D` to check whether injected bugs "worked." That is **circularity**: `D` will score `100%` recall purely because you threw away every case `D` missed!

We block circularity with **three explicit engineering guards** at `0ff688d`:
1. **Guard 1 — Independent Oracle + Import Test (`test_import_independence_guard`):** `eval/oracle.py` and `eval/make_injections.py` are **forbidden** from importing `prreview.agents`, `prreview.graph`, `prreview.synthesis`, or `prreview.llm_steps`. A unit test parses both files' ASTs and fails if any banned import appears!
2. **Guard 2 — `SEC_sast` Circularity Controls (`40%` = 2 of 5 `SEC_sast`):** If we only injected patterns we *knew* our 8 Semgrep rules matched, Semgrep would trivially score `100%` recall. So 2 of the 5 `SEC_sast` injections (`1` in DEV, `1` in TEST) plant real unsafe patterns that our narrow vendored rules **deliberately miss**:
   - `ctrl_sast_aliased_subprocess`: `from subprocess import run as r; r(..., shell=True)` (aliasing foils the simple pattern match).
   - `ctrl_sast_os_popen`: `os.popen(cmd)` (missing from `rules/python_security.yaml`).
   Expecting and reporting those misses measures *true* coverage gaps honestly!
3. **Guard 3 — DEV / TEST Split:** All Phase 5 development (`B1`) runs exclusively on the `24` DEV examples; `TEST` (`24`) remains sealed.

```
[make_injections.py]  --->  NO imports from prreview.agents / graph / synthesis / llm_steps
        |                    (enforced automatically by test_import_independence_guard!)
        v
   [eval/oracle.py]   --->  Accepts ONLY unambiguous, single-label, valid-syntax edits
        |
        v
 [injection_manifest.json] (48 examples: 24 DEV + 24 TEST, stratified, seed=42)
```

### 2. The real code (`tests/test_benchmark_gen.py`, lines 23–41 & 127–131)
```python
# tests/test_benchmark_gen.py
 23: def test_import_independence_guard() -> None:
 24:     forbidden_prefixes = (
 25:         "prreview.agents",
 26:         "prreview.graph",
 27:         "prreview.synthesis",
 28:         "prreview.llm_steps",
 29:     )
 30:     for mod_path in (Path("eval/oracle.py"), Path("eval/make_injections.py")):
 31:         tree = ast.parse(mod_path.read_text(encoding="utf-8"))
 32:         ...
 38:         for name in imported:
 39:             assert not name.startswith(forbidden_prefixes)
...
127:     sast_examples = [e for e in manifest.examples if e.kind == "SEC_sast"]
128:     ctrl_sast = [e for e in sast_examples if e.notes == "circularity_control"]
129:     assert len(ctrl_sast) / len(sast_examples) >= 0.30
```

### 3. Try it
```bash
git show 0ff688d:tests/test_benchmark_gen.py | sed -n '23,42p'
```
*(Or inside your activated virtualenv: `pytest -q tests/test_benchmark_gen.py::test_import_independence_guard`.)*
Expected output: confirms `eval/oracle.py` and `eval/make_injections.py` contain zero imports from any detector, orchestrator, or LLM module.

### 4. What would break if we removed it
Without `test_import_independence_guard` and circularity controls, someone could accidentally reuse `analyze_dependencies` inside `make_injections.py` or only inject `subprocess.run(..., shell=True)`, turning `F1` into meaningless self-agreement.

### 5. Honest weaknesses
- Note that `make_injections.py` *was* written knowing what our 8 Semgrep rules match, which is why the explicit `>= 30%` circularity control quota (`40%` actual) is essential—and why `AR4` is hard to inject cleanly without causing collateral cycle/layer alerts.

### 6. Defense line
*"An AST-enforced import firewall forbids `eval/oracle.py` and `make_injections.py` from touching any detector or orchestrator code, while 40% intentional `SEC_sast` circularity controls prevent us from engineering an artificially clean 100% recall score."*

---

## 3. How `eval/oracle.py` Validates Each Mutation Step by Step

### 1. In plain words + analogy
Whenever `make_injections.py` proposes a mutation on `head_dir`, **`verify_mutation()`** (`eval/oracle.py`, lines 341–470) puts it through three strict gates:
1. **Dual syntax check (`check_syntax_ast_and_ts`, lines 175–193):** parses the modified file with **both** Python's stdlib `ast.parse` *and* `tree-sitter-python` (checking for `ERROR` or `is_missing` nodes). Remember `tree-sitter` recovers quietly from broken code, whereas `ast` raises `SyntaxError`—passing *both* guarantees clean, runnable Python syntax.
2. **Independent import graph (`build_ast_import_graph`, lines 311–331):** walks `source_roots` using `ast` (skipping tests, docs, examples, and `if TYPE_CHECKING:`), computes `added` and `removed` edge sets between `base_dir` and `head_dir`, and finds cycles via `networkx`.
3. **Strict "Single Regression Type Only" check (`lines 384–462`):**

| Kind | Allowed Graph Delta | Extra Rules Enforced by `verify_mutation` |
|---|---|---|
| `AR1_cycle` | `+1` added, `0` removed | `base` had path `v -> u`; `head` closes a cycle through `(u, v)`; **must NOT** trigger `AR2`, `AR6`, or `forbidden` |
| `AR2_layer_violation` | `+1` added, `0` removed | `0` new cycles; edge goes upward (`lu > lv`), **NOT** `AR6` |
| `AR6_bypass` | `+1` added, `0` removed | `0` new cycles; edge skips `>=2` layers downward (`lv - lu >= 2`), **NOT** `AR2` |
| `AR3_coupling` | `+expected_k` (default `9`), `0` removed | All edges from **one** source module; `0` new cycles; `0` layer/forbidden violations |
| `SEC_sast`, `SEC_secret`, `ctrl_rename_var`, `ctrl_reformat`, `ctrl_docstring` | `0` added, `0` removed | Must **not** change the import graph or introduce any cycle! |
| `ctrl_same_layer_import` | `+1` added, `0` removed | `0` new cycles; both modules in the **exact same layer** (`lu == lv`), not forbidden |

Look at why **`0` ambiguity** matters (proven in `test_oracle_accepts_valid_and_rejects_double_regressions`, lines 82–103 of `test_benchmark_gen.py`): if adding `low -> top` creates *both* an upward layer violation (`AR2`) *and* a cycle (`low -> top -> mid -> low`), the oracle **rejects it for both `AR1` and `AR2`** so every benchmark example has **one unambiguous ground-truth label**!

### 2. The real code (`eval/oracle.py`, lines 384–417)
```python
384:     if kind == "AR1_cycle":
385:         if len(added) != 1 or removed:
386:             reasons.append(f"AR1 expects 1 added and 0 removed edges, got +{len(added)}/-{len(removed)}")
...
391:             if not (g_base.has_node(u) and g_base.has_node(v) and nx.has_path(g_base, v, u)):
392:                 reasons.append(f"Base graph lacked return path {v} -> {u}")
...
397:                 if is_ar2 or is_ar6 or is_forb:          # reject double regressions!
398:                     reasons.append(f"AR1 edge {(u, v)} also triggers layer/forbidden violation ...")
403:     elif kind == "AR2_layer_violation":
...
412:             if new_cycles:
413:                 reasons.append("AR2 mutation also created a cycle")
414:             is_ar2, is_ar6, _forb = _check_ar2_ar6(u, v)
415:             if not is_ar2 or is_ar6:
416:                 reasons.append(f"Edge {(u, v)} is not purely AR2 ...")
```

### 3. Try it
```bash
git show 0ff688d:tests/test_benchmark_gen.py | sed -n '69,104p'
```
*(Or in your virtualenv: `pytest -q tests/test_benchmark_gen.py::test_oracle_accepts_valid_and_rejects_double_regressions`.)*
Expected output: shows `mid2 -> top` accepted as pure `AR2`, while `low -> top` (which also closes a cycle through `mid`) is rejected for both `AR1` and `AR2`.

### 4. What would break if we removed it
If the oracle allowed double regressions (one edge causing both `AR1` and `AR2`), a PR labeled `AR2` where `merge.py` prioritizes `AR1` would unfairly score as an `AR2` false negative + `AR1` false positive—making benchmark evaluation ambiguous!

### 5. Honest weaknesses (Threats to Validity!)
Be upfront with your professor about every limit of this design:
1. **Synthetic mutations:** `40` of the `48` items are generated mutations rather than natural human architectural mistakes (only `8` are real unmodified SWE-bench PRs).
2. **Small split size (`24` DEV / `24` TEST):** small sample size yields wide 95% bootstrap confidence intervals (`[0.350, 0.789]` on B1 DEV F1!).
3. **Host repo skew:** `pallets/flask` accounts for `16` of `48` examples (`33%`), so Flask-specific package structure affects aggregate metrics disproportionately.
4. **No labeled `AR4` positives:** `AR4_blast_radius` has `0` injected positive examples in the manifest, so `AR4` only appears on the false-positive side.
5. **Oracle can have subtle bugs too:** Although `eval/oracle.py` never imports `prreview.agents`, both use Python AST/import reasoning written by us—if `oracle.py` misses a cycle in `flask` (or `resolve.py` invents one!), the disagreement still needs human inspection (as seen in Phase 5c!).

### 6. Defense line
*"`eval/oracle.py` enforces dual `ast` + `tree-sitter` syntax validity and rejects any edge that breaks more than one rule—ensuring each injected benchmark example carries one clean, unambiguous ground-truth label."*

---

## Check Questions (Answers at the bottom)

1. Name the **three separate guards** in Phase 5b that stop our evaluation from becoming circular tautology.
2. Suppose `top` imports `mid`, `mid` imports `low`, and we try to inject `low -> top` as an `AR2_layer_violation` example. What does `verify_mutation` return and why?
3. Why must we keep the `24` TEST examples completely untouched while diagnosing `B1` errors on the `24` DEV examples?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. **(a)** `test_import_independence_guard` verifies by AST parsing that `eval/oracle.py` and `eval/make_injections.py` never import `prreview.agents`, `graph`, `synthesis`, or `llm_steps`; **(b)** `40%` (`2/5`) of `SEC_sast` examples are deliberate circularity controls (`ctrl_sast_aliased_subprocess`, `ctrl_sast_os_popen`) that our vendored rules do not match; **(c)** a frozen 50/50 stratified DEV/TEST split (`seed=42`) separates tuning from final evaluation.
2. **`valid=False` (rejected).** Although `low -> top` moves upward in layers (`AR2`), it also closes the cycle `low -> top -> mid -> low` (`new_cycles` is non-empty), violating the oracle's strict *"single regression type only"* invariant (`line 413: "AR2 mutation also created a cycle"`).
3. Inspecting TEST examples to tune thresholds, weights, or prompts causes **data leakage**: subsequent TEST scores would reflect overfitting to those exact 24 PRs rather than honest generalization on unseen data.

</details>
