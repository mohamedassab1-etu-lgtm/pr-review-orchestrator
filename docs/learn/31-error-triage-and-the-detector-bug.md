# Part 31 — Systematic Error Triage and the `t.TYPE_CHECKING` Detector Bug

In Part 30 (`0ff688d`), we finished the first `B1` DEV run (`Micro F1 = 0.595`, `3` False Negatives, `12` False Positives) and left an **open question**: why did `ar2_layer_violation_03_flask` and `ar6_bypass_03_flask` emit `AR1_cycle` when our independent oracle said no cycle existed?

In **Phase 6** (up to commit tag `dev-freeze`), we systematically triaged every DEV error **before** touching any threshold, discovered a real parser bug in `dependency/parse.py`, and jumped Micro F1 from **`0.595` → `0.703`** (and Macro F1 **`0.836` → `0.967`**) without tuning a single weight!

---

## 1. Error Analysis from Zero — The Four Triage Classes

### 1. In plain words + analogy
When an evaluation run misses a bug (`FN`) or raises a false alarm (`FP`), never rush straight to changing thresholds! First, classify every error into one of **four distinct root-cause classes**:

1. **Detector bug:** Our analyser misunderstood real code or Python semantics (fix the code!).
2. **Oracle / label bug:** Our ground-truth benchmark generator recorded the wrong expected label (fix the manifest/oracle!).
3. **Metric-definition issue:** Both the detector and label behaved sensibly, yet our scoring/table code counted or displayed it misleadingly (fix `eval/metrics.py` / `eval/report.py`!).
4. **Real limitation (or expected miss):** Either an intentional benchmark blind spot (circularity control) or a known heuristic limitation (like `AR4` firing on unchanged-edge hub edits).

**Analogy:** When a thermometer reads `45°C` while a digital sensor reads `22°C`, don't immediately adjust the air conditioner (`tuning`)! Check whether Sensor A is broken (`detector bug`), Sensor B is broken (`oracle bug`), one screen is displaying Fahrenheit vs Celsius (`metric issue`), or the room really is near an oven (`real limitation`).

### 2. Full B1 DEV Error Triage Table (`24` DEV examples, pre-fix `0ff688d`)

| Error IDs (`DEV`) | Observed Symptom | Triage Class | Root Diagnosis & Action Taken |
|---|---|---|---|
| `ar2_layer_violation_03_flask`, `ar6_bypass_03_flask` | Expected `AR2` / `AR6`; detector emitted `AR1_cycle` (`high`) | **1. Detector Bug** *(NOT oracle!)* | `parse.py` missed Flask's `if t.TYPE_CHECKING:` alias → phantom cycle hid `AR2`/`AR6`. Fixed `parse.py`; manifest kept (`SHA-256 e47db9e1...`) |
| `sec_sast_05_flask` (`ctrl_sast_os_popen`) | Missed `SEC_sast` (`verdict=comment` vs `request_changes`) | **4. Expected Miss (by design)** | Deliberate circularity control (`os.popen` omitted from 8 rules). Left untouched (`verdict_accuracy = 23/24 = 0.958`) |
| `10` `AR4_blast_radius` FPs (`5` positives, `2` controls, `3` gold PRs) | `9` Flask `high` (`0.82–0.86`) + `1` Seaborn `med` (`0.39`) with **0 added edges** | **4. Real Heuristic Limitation** | Touching any hub file marks all transitive importers as "dependents". Deferred to frozen DEV tuning (Part 32) |
| Per-type `FP=2` vs Micro `FP=12` | Table summed to `2` while Micro used `12` | **3. Metric-Definition Issue** | Missing `"Other categories"` row in `eval/report.py`. Fixed in Final Protocol (Part 32) |

### 3. Why THIS project needs it
- **Scientific honesty & Invariant 3:** Distinguishing detector bugs from label bugs and metric bugs stops you from blindly "tuning around" a broken parser—and keeping the manifest SHA-256 identical (`e47db9e1bbf74511...`) proves we never rewrote the exam to fit our tool!

### 4. Try it
```bash
git show dev-freeze:eval/datasets/injection_manifest.json | sha256sum
```
Expected output: `e47db9e1bbf74511e500df15b736e1a06ab915cb4a36282ad76f6b98dfa7b1e8  -` — exact proof the benchmark manifest remained byte-identical across Phase 6 triage and tuning!

### 5. What would break if we skipped triage
If we had guessed `"the oracle is wrong"` or `"just raise AR1 severity thresholds"` instead of reading Flask's source files, `dependency/parse.py` would still misread `import typing as t` in every modern Python repository!

### 6. Honest weaknesses
- Triage here inspected DEV failures manually; any unseen Python idiom present *only* in the sealed TEST split (24 PRs) stays hidden until TEST runs—which is normal and honest.

### 7. Defense line
*"Before tuning anything, we triaged every DEV error into detector bug, oracle bug, metric bug, or real limit—proving the two Flask misses were a parser bug in `parse.py`, leaving `sec_sast_05_flask` untouched as a circularity control, and keeping the manifest hash `e47db9e1...` completely frozen."*

---

## 2. Case Study: `t.TYPE_CHECKING`, Phantom Cycles, and Why Independence Paid Off

### 1. In plain words + analogy
First, what is **`TYPE_CHECKING`** in Python?
Python type hints often create cross-file references between modules (`app.py` needs `Request`, `globals.py` wants `Flask` for type annotations). To avoid circular runtime imports, Python's stdlib defines a special boolean constant **`typing.TYPE_CHECKING`** which is **always `False` at runtime** and treated as `True` only by static type checkers (`mypy`). Therefore, anything inside `if TYPE_CHECKING:` **never executes when the program runs** and must **never** become a runtime dependency edge!

Look at how **Flask** actually writes it (`data/repos/pallets__flask`, commit `182ce3dd`):
```python
# src/flask/globals.py (lines 1, 6-12)
import typing as t
...
if t.TYPE_CHECKING:  # pragma: no cover
    from .app import Flask
    ...
    from .wrappers import Request

# src/flask/logging.py (lines 3, 7, 9-10)
import typing as t
from .globals import request
if t.TYPE_CHECKING:  # pragma: no cover
    from .app import Flask
```

Now watch the chain reaction caused by our Phase 2 bug in `src/prreview/agents/dependency/parse.py`:
1. Old `_is_type_checking_condition` checked ONLY `text in ("TYPE_CHECKING", "typing.TYPE_CHECKING")`.
2. Because Flask aliased `import typing as t`, `text` was **`"t.TYPE_CHECKING"`** → old code returned **`False`**!
3. So `parse.py` mistakenly marked Flask's type-only imports (`flask.globals -> flask.app`, `flask.globals -> flask.wrappers`, `flask.logging -> flask.app`, `flask.templating -> flask.app`) as **real runtime edges**!
4. When our injection added `flask.wrappers -> flask.logging` (`AR6_bypass`), `resolve.py` saw **`wrappers -> logging -> globals -> wrappers`** — a **phantom cycle**!
5. Finally, `merge.py` clusters findings sharing that root edge and ranks **`AR1_cycle` (priority 2) ahead of `AR2` (`3`) and `AR6` (`4`)**, hiding the true `AR2` and `AR6` labels!

**Why independence (`eval/oracle.py`) mattered:**
Our independent oracle (`eval/oracle.py`, line 243) already checked `isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"`, so it caught `t.TYPE_CHECKING` cleanly! **Because the independent oracle and our detector disagreed on the same repo, that disagreement immediately surfaced a bug in our detector grounded in true Python runtime semantics!**

**Analogy:** Two translators reading the same legal contract: Translator B (`oracle`) noticed a footnote marked *"For reference only, not legally binding (`t.TYPE_CHECKING`)"*, while Translator A (`parse.py`) only recognized *"For reference only (`TYPE_CHECKING`)"* and treated the footnote as a binding clause—causing a fake contradiction (`AR1_cycle`)!

### 2. The real code (`src/prreview/agents/dependency/parse.py`, lines 52–61; `tests/test_dependency_parse_resolve.py`, lines 33–34, 64)
```python
# src/prreview/agents/dependency/parse.py (fixed at dev-freeze)
 52: def _is_type_checking_condition(cond: Node | None, source: bytes) -> bool:
 53:     if cond is None:
 54:         return False
 55:     text = _node_text(cond, source).strip()
 56:     if text == "TYPE_CHECKING":
 57:         return True
 58:     if text.endswith(".TYPE_CHECKING"):
 59:         prefix = text[: -len(".TYPE_CHECKING")]
 60:         return all(part.isidentifier() for part in prefix.split("."))
 61:     return False
```
- Line `56–57`: handles `if TYPE_CHECKING:` directly (`from typing import TYPE_CHECKING`).
- Line `58–60`: handles **any** dotted identifier chain ending in `.TYPE_CHECKING` (`typing.TYPE_CHECKING`, `t.TYPE_CHECKING`, `mypkg.typing.TYPE_CHECKING`), while safely rejecting arbitrary function calls or expressions (`foo().TYPE_CHECKING` fails `.isidentifier()`).
- **Measured impact of this 5-line bug fix alone (BEFORE any AR4 tuning!):**
  - Micro F1: **`0.595` → `0.703`**
  - Macro F1: **`0.836` → `0.967`**
  - `ROC-AUC`: **`0.8893` → `0.9357`**

### 3. Try it
```bash
git show dev-freeze:src/prreview/agents/dependency/parse.py | sed -n '52,62p'
```
*(Or in your virtualenv: `pytest -q tests/test_dependency_parse_resolve.py::test_parse_all_import_forms_contexts_and_broken_syntax`.)*
Expected output: shows `t.TYPE_CHECKING` (`import enum`) parsed with `typing_only=True`.

### 4. What would break if we removed it
Removing lines `58–60` brings back phantom runtime cycles across any codebase that writes `import typing as t` (Flask, Click, Werkzeug, Jinja), hiding real layer violations (`AR2`) and bypasses (`AR6`) behind false `AR1_cycle` reports.

### 5. Honest weaknesses (Verify explicitly!)
- **What is NOT handled:** `_is_type_checking_condition` checks syntax text (`TYPE_CHECKING` or `<ident>.TYPE_CHECKING`), **not** Python import bindings! Therefore:
  - **`from typing import TYPE_CHECKING as TC` + `if TC:` is NOT handled**—`text` is `"TC"`, so `_is_type_checking_condition` returns **`False`** and treats imports inside `if TC:` as runtime edges! *(Note: `eval/oracle.py`'s `_is_type_checking_if` shares this exact same limitation.)*
  - Compound conditions like `if t.TYPE_CHECKING and sys.version_info >= (3, 11):` also return `False`.

### 6. Defense line
*"The disagreement between `eval/oracle.py` and `dependency/parse.py` on Flask caught a genuine semantic bug: `_is_type_checking_condition` missed `import typing as t` (`if t.TYPE_CHECKING:`), turning type annotations into phantom runtime cycles that masked `AR2`/`AR6`—and fixing just that rule jumped Macro F1 from `0.836` to `0.967`."*

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose `src/app/views.py` contains these four conditional blocks. After our Phase 6 `dev-freeze` fix in `parse.py`, which imports become **runtime dependency edges** (`typing_only=False`) vs **excluded type-only imports** (`typing_only=True`)?

```python
import typing as t
from typing import TYPE_CHECKING as TC

if t.TYPE_CHECKING:
    from app import models        # (1)
else:
    from app import runtime_a     # (2)

if TYPE_CHECKING:
    from app import schemas       # (3)

if TC:
    from app import admin_types   # (4)
```

---

## Check Questions (Answers at the bottom)

1. Why did `ar2_layer_violation_03_flask` emit `AR1_cycle` *instead* of `AR2_layer_violation` before the `parse.py` fix, even though the injected edge `flask.templating -> flask.views` really did violate layers?
2. When `eval/oracle.py` and `analyze_dependencies` disagreed on those 2 Flask PRs, how did we decide which one was buggy without trusting either tool blindly?
3. Does `dev-freeze`'s `_is_type_checking_condition` fix `if TC:` when a file writes `from typing import TYPE_CHECKING as TC`? Explain why or why not from the real code.

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. `(1) from app import models` → **`typing_only=True` (excluded from runtime graph)**, because `t.TYPE_CHECKING` ends with `.TYPE_CHECKING` and `t.isidentifier()` is `True`.
2. `(2) from app import runtime_a` → **`typing_only=False` (runtime edge!)**, because it sits in the `else:` branch (`TYPE_CHECKING` is `False` at runtime, so `else:` executes!).
3. `(3) from app import schemas` → **`typing_only=True` (excluded)**, because `text == "TYPE_CHECKING"`.
4. `(4) from app import admin_types` → **`typing_only=False` (MISSED! Treated as runtime edge)**, because `_is_type_checking_condition` only matches `"TYPE_CHECKING"` or `"<ident>.TYPE_CHECKING"`, not `"TC"`.

### Check Question Answers
1. Missing `if t.TYPE_CHECKING:` caused `parse.py` to treat Flask's type-only annotations (`globals.py`, `logging.py`, `templating.py` → `app.py` / `wrappers.py`) as runtime edges, turning the injected edge into a **phantom cycle**. Then `merge.py`'s `cluster_by_root_edge` collapsed the colliding `AR1` and `AR2` alerts on that root edge and picked `AR1_cycle` (priority 2 beats `AR2` priority 3).
2. We inspected the actual Flask source lines (`src/flask/globals.py` lines 6–12 and `logging.py` lines 9–10) against **Python's language semantics** (`typing.TYPE_CHECKING` is `False` at runtime regardless of module alias `t`), proving the oracle was right and `parse.py` had a bug.
3. **No.** Look at `src/prreview/agents/dependency/parse.py` lines 55–61: it only checks `text == "TYPE_CHECKING"` or `text.endswith(".TYPE_CHECKING")` on an identifier chain—it does not resolve symbol renames like `as TC`, so `if TC:` returns `False`.

</details>
