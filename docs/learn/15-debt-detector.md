# Part 15 — Deterministic Technical-Debt Detector (`complexity.py`, `debt/agent.py`)

In Phase 3a, we added two new parallel analysts alongside Dependency: **Technical-Debt Detector** (`src/prreview/agents/debt/`) and **Security Reviewer**. Remember **Cut #1** (`docs/ROADMAP.md` Dec 5): the Debt Detector stays **100% deterministic** (no LLM calls) to fit the 2-week schedule. This part explains technical debt, cyclomatic complexity, `lizard` + `tree-sitter` class spans, repository-relative percentile thresholds, `DEBT_untested`, and our recorded toy and SWE-bench results.

---

## 1. Technical Debt & Cyclomatic Complexity (`CCN`) from Zero

### 1. In plain words + analogy
**Technical debt** is code that works today but is messy, tangled, or risky to change tomorrow—like functions with too many nested `if`/`for` branches or source edits shipped with no tests.

**Cyclomatic Complexity (`CCN`)** measures **how many independent paths** exist through one function. Start at **`1`** (a straight-line function with no branches), and add **`+1`** for every decision point (`if`, `elif`, `for`, `while`, `except`, `and`, `or`, ternary `a if cond else b`). Note that plain `else:` adds **`0`** (it is just the fallback of an `if`).

Let's count a 10-line function by hand:
```python
def discount_price(price, is_vip, coupon):   # base = 1
    if price <= 0:                           # +1 -> 2
        return 0
    if is_vip and coupon:                    # +1 (if) + 1 (and) -> 4
        return price * 0.7
    elif is_vip or coupon:                   # +1 (elif) + 1 (or) -> 6
        return price * 0.9
    else:                                    # +0 -> 6
        return price
```
Its cyclomatic complexity is **`CCN = 6`** (`1` base + `5` decision points). Meanwhile, **`NLOC`** counts **non-comment, non-blank lines of code** inside the function.

**Analogy:** Imagine driving through a town. A straight highway has `1` route (`CCN = 1`). Every highway fork (`if`, `elif`, `and`) adds another route you must test and maintain (`CCN = 6` means at least 6 paths to keep straight in your head).

### 2. Why THIS project needs it
- **Design Invariant 1 & Cut #1:** Complexity and line counts are measurable numbers—computed fast in code by `lizard` (`~2s` per PR in Docker), zero LLM tokens.
- **Docs vs Code note:** `docs/PROJECT_SPEC.md` §8 (line 216) mentions `"(lizard for multi-language; radon for Python)"`, while our actual implementation uses **`lizard`** for Python too because `lizard` measures `CCN`, `NLOC`, and `parameter_count` per function in one pass.

### 3. The real code (`src/prreview/agents/debt/complexity.py`, lines 176–202)
```python
176: def analyze_source_functions(rel_path: str, source_text: str) -> FileComplexityResult:
177:     """Analyze Python source text in memory with lizard and qualify function names."""
178:     class_spans, has_syntax_error = extract_class_spans(source_text)
179:     analysis = lizard.analyze_file.analyze_source_code(rel_path, source_text)
180:     ordered = sorted(
181:         analysis.function_list, key=lambda fn: (int(fn.start_line), int(fn.end_line), str(fn.name))
182:     )
...
191:         results.append(
192:             FunctionMetrics(
193:                 qualified_name=qname,
194:                 start_line=int(fn.start_line),
195:                 end_line=int(fn.end_line),
196:                 ccn=int(fn.cyclomatic_complexity),
197:                 nloc=int(fn.nloc),
198:                 params=int(fn.parameter_count),
199:             )
200:         )
```
- **Line 179:** Calls `lizard.analyze_file.analyze_source_code(rel_path, source_text)` purely in memory—never executing code and never re-reading disk without `read_worktree_text_safely`.
- **Lines 194–198:** Extracts `start_line`, `end_line`, `cyclomatic_complexity` (`ccn`), `nloc`, and `parameter_count` (`params`).

### 4. Try it
Check our 10-line `discount_price` example with `lizard` in your venv:
```bash
source ~/.venvs/prreview/bin/activate
python -c '
import lizard
code = """def discount_price(price, is_vip, coupon):
    if price <= 0:
        return 0
    if is_vip and coupon:
        return price * 0.7
    elif is_vip or coupon:
        return price * 0.9
    else:
        return price
"""
for fn in lizard.analyze_file.analyze_source_code("demo.py", code).function_list:
    print(fn.name, "CCN=", fn.cyclomatic_complexity, "NLOC=", fn.nloc, "params=", fn.parameter_count)
'
```
Expected behavior: prints `discount_price CCN= 6 NLOC= 9 params= 3`.

### 5. What would break if we removed it
Without `CCN` delta tracking, a PR could paste a 60-line deeply nested function (`generate_everything_report`, `CCN = 20`) and no graph-only detector would warn about maintainability debt.

### 6. Honest weaknesses
- Cyclomatic complexity treats `if x: return 1` identically to 5 levels of nested loops—it counts branch tokens, not nesting depth (`radon` or AST depth isn't added separately).

### 7. Defense line
*"We measure per-function cyclomatic complexity, NLOC, and parameter count deterministically with `lizard` in memory, never executing PR code."*

---

## 2. Qualified Names (`Class::method`, `#2`) & Why Not Match Function Nodes

### 1. In plain words + analogy
`lizard` has one annoying quirk in Python: **it drops the class name!** If `class User:` has `def save(self):` and `class Order:` also has `def save(self):`, `lizard` calls *both* just `"save"`. Worse, `@property` getters and `@value.setter` methods both share the same name `"value"`, and conditional `if True: def cond(): ... else: def cond(): ...` creates two `"cond"` functions.

How do we fix that without breaking on decorators?
- `tree-sitter` walks the file to collect every `class_definition`'s line range (`ClassSpan(name, start_line, end_line)`).
- For each function from `lizard`, `_qualify_name` checks **which `ClassSpan`s contain `lizard`'s `start_line`**!
  - Nested classes produce `Outer::Inner::method`.
  - Nested functions inside functions are already named `fetch.inner` by `lizard`.
  - Duplicate qualified names in the same file (like `@property` + `@value.setter`) get `#2`, `#3` (`Outer::value`, `Outer::value#2`)!
- **Why did we NOT match `lizard` functions directly to `tree-sitter` `function_definition` nodes by `start_line`?** Because **decorators (`@staticmethod`, `@property`) shift line numbers!** `tree-sitter` puts a decorated function's `start_line` on `@staticmethod` (or wraps it in `decorated_definition`), while `lizard` puts `start_line` on `def`! Comparing function start lines would fail to match decorated methods, whereas checking `class_span.start_line <= lizard_start_line <= class_span.end_line` always works cleanly!

```
class Outer:                    # ClassSpan("Outer", 1, 10)
    class Inner:                # ClassSpan("Inner", 2, 10)
        @staticmethod           # <-- tree-sitter decorated_definition starts here (line 3)
        def deep(a, b):         # <-- lizard start_line = 4 (still inside lines 1..10 & 2..10!)
            ...
  ==> enclosing spans sorted outer-to-inner -> "Outer::Inner::deep"
```

**Analogy:** Instead of trying to match each employee's exact desk coordinates across two different floor plans (`decorated_definition` vs `def`), you simply check **which room walls (`class_definition`) surround their desk**—and if two desks share `"Outer::value"`, you label the second one `"Outer::value#2"`.

### 2. Why THIS project needs it
- **Invariant 3 (Base vs Head comparison):** Without class qualification, modifying `User::save` could accidentally compare against `Order::save` in `base`!
- **Determinism:** Sorting functions by `(start_line, end_line, name)` guarantees `#2` suffixes never swap across runs.

### 3. The real code (`src/prreview/agents/debt/complexity.py`, lines 164–191)
```python
164: def _qualify_name(raw_name: str, start_line: int, class_spans: Sequence[ClassSpan]) -> str:
165:     # Design note: lizard omits enclosing class names in Python, whereas decorators shift
166:     # function start lines. Checking which class_definition spans enclose lizard's start_line
167:     # cleanly produces `Outer::Inner::method` and keeps lizard's `outer.inner` for nested defs.
168:     enclosing = [s for s in class_spans if s.start_line <= start_line <= s.end_line]
169:     enclosing.sort(key=lambda s: (s.start_line, -s.end_line, s.name))
170:     if not enclosing:
171:         return raw_name
172:     prefix = "::".join(s.name for s in enclosing)
173:     return f"{prefix}::{raw_name}"
```
- **Line 169:** Sorts outer classes first (`smaller start_line`, `larger end_line` via `-s.end_line`), giving `Outer::Inner::deep`.
- **Lines 188–190 (not shown above):** `seen_counts[base_qname] += 1`, appending `f"#{occ}"` when `occ >= 2`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_debt_agent.py::test_qualified_names_decorated_property_nested_async_and_conditional
```
Expected behavior: verifies `["Outer::Inner::deep", "Outer::value", "Outer::value#2", "fetch", "fetch.inner", "cond", "cond#2"]` in under 1 second.

### 5. What would break if we removed it
Without `_qualify_name`, `Order::validate` and `User::validate` in the same file would overwrite each other in `base_map: dict[str, FunctionMetrics]`, comparing the wrong `ccn_before`!

### 6. Honest weaknesses
- If someone adds a *third* method between two existing `@property` / `@setter` methods of the same name, `#2` could renumber, though in practice overloaded names in Python sit right next to each other.

### 7. Defense line
*"Because `lizard` omits Python class names and decorators shift function start lines, we use `tree-sitter` `class_definition` spans to build `Outer::Inner::method` names and `#2` disambiguators."*

---

## 3. Changed-Range Intersection & New / Deleted / Renamed Functions

### 1. In plain words + analogy
A 500-line file might already have an ugly 15-branch function (`untouched_huge`) that the PR never edited. Per **Invariant 3**, we only analyze functions **touched by the PR**:
- **`ranges_intersect(start_line, end_line, changed_ranges)`:** checks `max(start_line, r_start) <= min(end_line, r_end)` against `PRContext.file_details[i].changed_ranges`. Untouched functions in the same file are skipped!
- **New function:** `head_fn.qualified_name` is missing from `base_map` -> `is_new = True`, `ccn_before = None`, `delta_ccn = head_fn.ccn`.
- **Deleted files/functions:** Deleted files (`status == "D"`) and functions removed from `head` are ignored (removing debt is good, not a regression!).
- **Renamed files (`status == "R"`):** `base_rel = fd.old_path or fd.path` looks up the old file path in `base_dir` so a renamed file matches its old functions (`Worker::run` -> `Worker::run` has `delta_ccn = 1`, NOT treated as a brand-new function!). *(Note: renaming a function inside the same file still treats the new function name as `is_new = True`.)*

**Analogy:** When grading an essay revision, the teacher only grades paragraphs you actually edited (`ranges_intersect`), reads your moved chapter from its old page (`old_path`), and never penalizes you for deleting a bad paragraph.

### 2. Why THIS project needs it
- **Invariant 3 (Delta-only):** Proved in `test_changed_range_intersection_and_untouched_complex_ignored`—`untouched_huge` (`CCN=15`) in the same file produces **0** findings when only `small_helper` was edited!

### 3. The real code (`src/prreview/agents/debt/complexity.py`, lines 322–327, 440–459)
```python
322: def ranges_intersect(start_line: int, end_line: int, changed_ranges: Sequence[tuple[int, int]]) -> bool:
323:     """Return True if inclusive `[start_line, end_line]` overlaps any changed range."""
324:     for r_start, r_end in changed_ranges:
325:         if max(start_line, r_start) <= min(end_line, r_end):
326:             return True
327:     return False
...
440:         base_map: dict[str, FunctionMetrics] = {}
441:         if fd.status in ("M", "R"):
442:             base_rel = fd.old_path or fd.path
443:             base_res = _read_and_analyze_file(base_dir, base_rel)
...
454:         for head_fn in head_res.functions:
455:             if not ranges_intersect(head_fn.start_line, head_fn.end_line, fd.changed_ranges):
456:                 continue
457:             functions_analyzed += 1
458:             base_fn = base_map.get(head_fn.qualified_name)
459:             delta_ccn = head_fn.ccn if base_fn is None else head_fn.ccn - base_fn.ccn
```
- **Line 325:** Standard 1-line inclusive interval overlap test (`[a, b]` overlaps `[c, d]` iff `max(a, c) <= min(b, d)`).
- **Lines 441–442:** Supports both modified (`"M"`) and renamed (`"R"`) files via `fd.old_path`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_debt_agent.py::test_cross_file_rename_matches_old_path_base_function
```
Expected behavior: moving `Svc::run` from `a.py` to `b.py` with `+1` CCN matches `base_map` via `old_path` and emits `[]` (`delta_ccn = 1 < MIN_DELTA = 5`).

### 5. What would break if we removed it
Without `ranges_intersect`, adding 1 blank line at the top of a file would flag every pre-existing complex function in that file. Without `old_path`, moving a complex function to a new module name would falsely blame the PR for creating it from scratch.

### 6. Honest weaknesses
- If a PR renames a function *inside the same file* (`old_name` -> `renamed_method`, as tested in `test_new_deleted_renamed_same_file_and_cross_file_rename`), `base_map.get(...)` misses it and flags `is_new = True`!
- Note also: `analyze_complexity_deltas` scans only `category == "source"` `.py` files (skipping test files, docs, config, and deleted files).

### 7. Defense line
*"We intersect `lizard` function spans with Git `-U0` changed line ranges and match cross-file renames via `old_path`, so untouched legacy functions in the same file are never flagged."*

---

## 4. Repository-Relative Percentile Thresholds, Caps, and `DEBT_untested`

### 1. In plain words + analogy
Why not use one fixed complexity limit like `if ccn >= 10: flag()` everywhere? Because **fixed thresholds punish everyone unfairly**:
- In a clean codebase where 95% of functions have `CCN = 1..3`, jumping to `CCN = 9` is unusually complex; in a compiler or parser codebase where normal functions average `CCN = 12`, flagging every `CCN = 10` edit creates endless noise!

So `complexity.py` measures the **repository's own `base` complexity distribution** (`compute_base_distribution`, scanning up to `MAX_DISTRIBUTION_FILES = 300` non-test `.py` files):
1. Computes linear-interpolated **`p90`** (90th percentile) and **`p95`** (95th percentile) of base CCNs.
2. **Fallback below 20 functions (`MIN_DISTRIBUTION_FUNCTIONS = 20`):** tiny repos don't have enough data for percentiles, so it falls back to `p90_threshold = ABS_FLOOR = 10.0` and `p95_threshold = ABS_P95_FALLBACK = 15.0`.
3. **Floor guard (`max(p90, ABS_FLOOR)`):** even if a clean repo has `p90 = 2.0` (like `myapp`!), `p90_threshold` stays at least `10.0` so normal 3-branch functions aren't flagged!
4. **Flagging & Severity rules (`_evaluate_function_candidate`):**
   - Skip if `head_fn.ccn < p90_threshold`.
   - For **existing** functions (`not is_new`), skip if `delta_ccn < MIN_DELTA` (`5`)—tiny `+1` or `+2` tweaks to an already-complex function are ignored!
   - **Severity:** **`"medium"`** if `head_fn.ccn >= p95_threshold` **AND** `delta_ccn >= HIGH_DELTA` (`8`); otherwise **`"low"`**!
5. **Caps (`MAX_DEBT_FINDINGS = 10`):** sorts complexity findings by `(-delta_ccn, -ccn, path, start_line, qname)`, reserves 1 slot if `DEBT_untested` exists (so max `9` complexity + `1` untested = `10`), and sets `metrics["truncated"] = 1.0` if exceeded.

And what is **`DEBT_untested`** (`agent.py`, lines 16–52)?
- If the PR adds or modifies (`status in ("A", "M")`) at least 1 `"source"` file AND touches **zero** `"test"` files, it emits **one `"low"` severity** `DEBT_untested` finding (`confidence = 0.75`).
- **Crucial honesty:** It **never claims code coverage** (`explanation` explicitly says *"heuristic signal only; does not measure test coverage"*).
- **Why it fires on all 13 toy branches AND every SWE-bench gold PR by design:** Each toy branch modifies 1 source file and 0 test files; and in `scripts/download_datasets.py make-triples`, SWE-bench gold branches intentionally apply ONLY `r["patch"]` (the fix) without `r["test_patch"]` (which SWE-bench stores separately)!

**Analogy:** Grading complexity relative to a repo's `p90`/`p95` is like **grading on a class curve with a passing floor**: you compare a new function against the repo's own 90th/95th percentile, while `ABS_FLOOR = 10` guarantees nobody fails for writing simple `CCN = 3` code.

### 2. Why THIS project needs it
- **Spec §8 (`docs/PROJECT_SPEC.md` lines 217–218):** Explicitly specifies repository-relative base percentiles + minimum delta + `DEBT_untested` without claiming coverage.
- **Invariant 5 (Bounded):** `MAX_DISTRIBUTION_FILES = 300` keeps baseline scans under ~2 seconds even on huge repos, and `MAX_DEBT_FINDINGS = 10` caps report clutter.

### 3. The real code (`src/prreview/agents/debt/complexity.py`, lines 293–314, 341–348; `agent.py`, lines 16–25, 67)
```python
# complexity.py
293:     if len(ccns) < MIN_DISTRIBUTION_FUNCTIONS:
294:         return DistributionBaseline(
295:             p90=float(ABS_FLOOR), p95=float(ABS_P95_FALLBACK),
296:             p90_threshold=float(ABS_FLOOR), p95_threshold=float(ABS_P95_FALLBACK), ...
306:     ordered = sorted(ccns)
307:     p90 = round(_linear_percentile(ordered, 0.90), 4)
308:     p95 = round(_linear_percentile(ordered, 0.95), 4)
309:     return DistributionBaseline(
310:         p90=p90, p95=p95,
312:         p90_threshold=max(p90, float(ABS_FLOOR)),
313:         p95_threshold=max(p95, float(ABS_FLOOR)), ...
...
341:     if head_fn.ccn < baseline.p90_threshold:
342:         return None
343:     if not is_new and delta_ccn < MIN_DELTA:
344:         return None
346:     severity: Severity = (
347:         "medium" if head_fn.ccn >= baseline.p95_threshold and delta_ccn >= HIGH_DELTA else "low"
348:     )
```
```python
# agent.py
16: def _build_untested_finding(pr: PRContext) -> Finding | None:
17:     changed_source_files = sorted(
18:         fd.path for fd in pr.file_details if fd.category == "source" and fd.status in ("A", "M")
19:     )
20:     if not changed_source_files:
21:         return None
22:     changed_test_files = sorted(fd.path for fd in pr.file_details if fd.category == "test")
23:     if changed_test_files:
24:         return None
```
*(Note: in `agent.py` line 28, `DEBT_untested` puts `tool="lizard"` in `Evidence` even though it actually checks `PRContext.file_details`—a small schema reuse quirk.)*

### 4. Walk Through the Recorded Numbers (`regress/ar5-god-module` & `flask-5063`)
Let's verify both recorded results step by step against the code above:

1. **Toy branch `regress/ar5-god-module` (recorded result):**
   - `base` has **22 functions** (`>= 20` minimum!), almost all simple (`CCN = 1..2`), giving `p90 = 2.0` and `p95 = 2.0`.
   - `max(..., ABS_FLOOR)` sets `p90_threshold = 10.0` and `p95_threshold = 10.0`.
   - `head` adds `generate_everything_report` (`is_new=True`, `CCN=20`, `NLOC=58`, `5 params`, `delta_ccn=20`).
   - Check rules: `20 >= 10.0` (flagged!), `20 >= 10.0` AND `delta_ccn 20 >= HIGH_DELTA (8)` -> **`DEBT_complexity` severity `"medium"`**, plus **`DEBT_untested` `"low"`** (1 source file changed, 0 test files).

2. **SWE-bench `pallets__flask-5063` (recorded result):**
   - `routes_command` already existed in `base` with `CCN = 12` and grew to `CCN = 18` (`delta_ccn = +6`).
   - Check rules: `18 >= p90_threshold` AND `delta_ccn = 6 >= MIN_DELTA (5)` (flagged!), **BUT** `delta_ccn = 6 < HIGH_DELTA (8)` -> **`DEBT_complexity` severity `"low"`**, plus **`DEBT_untested` `"low"`** (gold patch omits `test_patch`).
   - Meanwhile `mwaskom__seaborn-2848` had no function exceeding `p90_threshold` & `MIN_DELTA`, so it emitted **`DEBT_untested` only**!

### 5. Try it (light command on `/tmp/teach-toy`, then delete `/tmp/teach-toy`)
```bash
source ~/.venvs/prreview/bin/activate
python scripts/make_toy_repo.py /tmp/teach-toy
BASE=$(git -C /tmp/teach-toy/repo rev-parse main)
HEAD=$(git -C /tmp/teach-toy/repo rev-parse regress/ar5-god-module)
prreview debt --repo /tmp/teach-toy/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
rm -rf /tmp/teach-toy
```
Expected behavior: prints `AgentReport` JSON with `DEBT_complexity` (`medium`, `generate_everything_report`, `ccn_after: 20`, `nloc_after: 58`, `params_after: 5`, `p90: 2.0`, `p95: 2.0`) and `DEBT_untested` (`low`), and deletes worktrees cleanly.

### 6. What would break if we removed it
- Removing `MIN_DELTA = 5`: fixing a 1-line typo inside an existing `CCN=16` function would flag the PR for complexity debt even though `delta_ccn == 0`.
- Removing `ABS_FLOOR = 10`: on `myapp` (`p90 = 2.0`), every normal 2-branch function (`CCN = 3`) would be flagged as technical debt!

### 7. Honest weaknesses
- `MAX_DISTRIBUTION_FILES = 300` takes the *first 300 files alphabetically*, so in huge monorepos (`django`) the baseline ignores directories starting with `m..z`.
- `DEBT_untested` fires on every SWE-bench gold patch (since gold patches omit `test_patch`) and cannot tell whether existing tests already cover a tiny bugfix—which is why it stays `"low"` severity (`W_SEV = 1`).
- Same-file function renames (`old_name` -> `new_name`) look like `is_new = True` rather than matching the old function.

### 8. Defense line
*"We compute `p90` and `p95` CCN percentiles from up to 300 `base` files with an `ABS_FLOOR=10` and `MIN_DELTA=5`, so simple repos aren't over-flagged, complex codebases aren't punished for tiny edits, and `DEBT_untested` stays an honest `"low"` heuristic that never claims coverage."*

---

## 5. Do-It-by-Hand Exercise (Answers at the End!)

Suppose a repository has 30 `base` functions with `p90 = 8.0` and `p95 = 14.0`. Remember `ABS_FLOOR = 10`, `MIN_DELTA = 5`, `HIGH_DELTA = 8`.
An existing function `process_order` had `CCN = 4` in `base`, and in `head` looks like:

```python
def process_order(order, items, apply_tax):   # base = 1
    if not order:
        return 0
    total = 0
    for item in items:
        if item.qty > 0 and item.price >= 0:
            total += item.qty * item.price
    if apply_tax or total > 100:
        if total > 500:
            total *= 1.2
        elif total > 200:
            total *= 1.1
        else:
            total *= 1.05
    if order.vip:
        total -= 10
    return total
```
Suppose the PR also modified `tests/test_orders.py`.

**Tasks:**
1. Compute `process_order`'s new **`CCN`** by hand (`head_fn.ccn`).
2. Compute `p90_threshold`, `p95_threshold`, and `delta_ccn`.
3. Does it trigger `DEBT_complexity`, and with what **severity**? Does it trigger `DEBT_untested`?

---

## Check Questions (Answers at the bottom)

1. Why did `complexity.py` use `tree-sitter` `class_definition` line spans (`ClassSpan`) to prefix `lizard`'s function names instead of matching `lizard` start lines to `tree-sitter` `function_definition` nodes?
2. Why does `compute_base_distribution` enforce `max(p90, ABS_FLOOR)` (`10.0`) and require `delta_ccn >= MIN_DELTA` (`5`) for existing functions?
3. Why does `DEBT_untested` trigger on **every** SWE-bench gold triple and all 13 toy branches, and why must it never claim "0% test coverage"?

---

<details>
<summary>Answers to Do-It-by-Hand Exercise & Check Questions</summary>

### Do-It-by-Hand Exercise Answers
1. **New `CCN`:** Base `1` + `if not order` (`+1` = 2) + `for item` (`+1` = 3) + `if` (`+1` = 4) + `and` (`+1` = 5) + `if apply_tax` (`+1` = 6) + `or` (`+1` = 7) + `if total > 500` (`+1` = 8) + `elif total > 200` (`+1` = 9) + `else` (`+0`) + `if order.vip` (`+1` = 10) = **`CCN = 10`**.
2. **`p90_threshold = max(8.0, 10.0) = 10.0`**, **`p95_threshold = max(14.0, 10.0) = 14.0`**, **`delta_ccn = 10 - 4 = +6`**.
3. **Verdict:** **Triggers `DEBT_complexity` with severity `"low"`**: `head_fn.ccn (10) >= p90_threshold (10.0)` and `delta_ccn (6) >= MIN_DELTA (5)`, while `10 < p95_threshold (14.0)` and `6 < HIGH_DELTA (8)` so it stays `"low"` rather than `"medium"`. **No `DEBT_untested` finding**, because `tests/test_orders.py` was modified.

### Check Question Answers
1. Because decorators (`@property`, `@staticmethod`) cause `tree-sitter` to place `decorated_definition` on the `@` line while `lizard` records `start_line` on the `def` line—matching `function_definition` lines would break on decorated methods. Checking which `ClassSpan` (`start_line..end_line`) encloses `lizard`'s `start_line` cleanly builds `Outer::Inner::method`.
2. In clean repos where `p90` is tiny (like `myapp`'s `2.0`), `ABS_FLOOR = 10.0` prevents flagging normal `CCN = 3` functions. Requiring `delta_ccn >= 5` on existing functions ensures small 1–2 line bugfixes inside an already-complex function aren't penalized.
3. Because every toy branch edits 1 source file and 0 test files, and SWE-bench `make-triples` applies only `r["patch"]` without `r["test_patch"]`. It never claims coverage because touching a test file doesn't prove tests ran or covered the new lines—it is strictly a file-level heuristic.

</details>
