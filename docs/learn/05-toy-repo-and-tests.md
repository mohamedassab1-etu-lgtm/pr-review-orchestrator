# Part 05 — The Deterministic Toy Repo, Layered Architecture, and `pytest` Fixtures

Testing a PR reviewer on giant real repositories like Django or Flask takes too long and makes debugging painful. So Phase 1 built a miniature, **100% deterministic** Python project (`myapp`) inside `tests/fixtures/toy_repo.py` with **10 clean base commits** and **13 labeled PR branches**—one planted test case at a time.

---

## 1. Why a Deterministic Toy Repo & How It Is Generated

### 1. In plain words + analogy
**Deterministic** means running the generator twice produces **byte-for-byte identical files and identical Git commit SHAs** on any computer. Normally, `git commit` hashes the current clock time and your local Git user name/email, so every run creates different SHAs. `toy_repo.py` freezes the clock (`2026-01-01 10:00 UTC + N minutes`), freezes author/committer names, disables GPG signing and OS line-ending conversion, and builds the entire Git repo fresh in a temporary folder during tests (never committing a nested `.git` folder into our project).

**Analogy:** Instead of testing a medical scanner on random patients in a crowded ER, you build a **calibrated crash-test dummy**: same height, same weight, same impact angle every time, so if a test fails you know it was your detector that changed, not the test subject.

### 2. Why THIS project needs it
- **Testing rule (`.agents/rules/04-testing-and-evaluation.md`):** *"Use tiny fixture repos in `tests/fixtures/toy_repo_*` with known structure (layered package, planted cycle, planted layer violation, planted vulnerability, harmless branches)."*
- **Design Invariant 7 (no circularity) & D7:** Labels in `expected.json` come from *how each branch was built*, never from our detectors.
- **Safety:** Never committing `.git` inside `tests/fixtures/` avoids nested Git repo issues (submodules), and `toy_repo.py` never imports or executes `myapp` code.

### 3. The real code (`tests/fixtures/toy_repo.py`, lines 394–443, 853–893)

```python
394: def _commit_env(step: int) -> dict[str, str]:
395:     stamp = (datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC) + timedelta(minutes=step)).isoformat()
396:     return {
397:         "PATH": os.environ.get("PATH", ""),
398:         "LC_ALL": "C",
399:         "GIT_CONFIG_NOSYSTEM": "1",
400:         "GIT_CONFIG_GLOBAL": "/dev/null",
401:         "GIT_TERMINAL_PROMPT": "0",
402:         "GIT_AUTHOR_NAME": "Toy Repo Builder",
403:         "GIT_AUTHOR_EMAIL": "toy@example.invalid",
404:         "GIT_COMMITTER_NAME": "Toy Repo Builder",
405:         "GIT_COMMITTER_EMAIL": "toy@example.invalid",
406:         "GIT_AUTHOR_DATE": stamp,
407:         "GIT_COMMITTER_DATE": stamp,
408:     }
```
- **Line 395:** Increments the commit timestamp by 1 minute per commit (`10:01`, `10:02`, ..., `10:23`), guaranteeing fixed commit dates.
- **Lines 399–400:** Ignores global `~/.gitconfig` and system `/etc/gitconfig` so your personal Git setup cannot alter commit SHAs.
- **Lines 412–425 (`_git`):** Passes `commit.gpgsign=false`, `core.autocrlf=false`, `core.filemode=false`, `core.hooksPath=/dev/null`, and `core.fsmonitor=false`.
- **Lines 439–442 (`_write_text`):** Forces `newline="\n"` (Unix LF line endings) so Windows/WSL never alters file bytes.
- **Lines 853–893 (`build_toy_repo`):** Creates 10 commits on `main` (`_MAIN_COMMIT_GROUPS`), saves `main_sha`, then checks out 13 branches directly from `main_sha`, writes `expected.json`, and returns a frozen `ToyRepo` dataclass.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_toy_repo.py -k deterministic
```
Expected behavior: `test_toy_repo_generation_is_deterministic` builds two separate repos in `tmp_path / "run1"` and `tmp_path / "run2"` and asserts `first.main_sha == second.main_sha` and `first.branches == second.branches`.

### 5. What would break if we removed it
If `GIT_AUTHOR_DATE` or `GIT_AUTHOR_NAME` were left to system defaults:
- Every run would produce different commit SHAs, breaking deterministic caching/snapshot tests, and failing across different developer laptops.
- If `myapp` had been committed as raw files inside `tests/`, creating branches would require checking in a nested `.git` folder (which Git refuses to track cleanly).

### 6. Honest weaknesses
- `build_toy_repo` shells out to `git` ~50 times (10 commits + 13 branches), taking roughly ~0.5–1s once per test session; that is why `conftest.py` uses `scope="session"`.

---

## 2. The Layered Architecture of `myapp`

### 1. In plain words + analogy
A **layered architecture** splits an application into horizontal levels from top (user-facing) to bottom (low-level storage). **The golden rule:** a layer may import modules in **its own layer** or **layers below it**, NEVER a layer **above** it.

Here is `myapp`'s exact 4-layer stack from `TOY_ARCHITECTURE_YAML` (lines 17–34), plus the isolated `legacy` package:

```
Layer 0 (TOP):     interface       [myapp.api, myapp.cli]        (6 modules)
                     |   (allowed: import same or lower)
Layer 1:           application     [myapp.services]              (5 modules)
                     |
Layer 2:           domain          [myapp.domain]                (3 modules)
                     |
Layer 3 (BOTTOM):  infrastructure  [myapp.db, myapp.clients]     (4 modules)

Forbidden target:  myapp.legacy    (2 modules — nobody may add imports to it)
Total non-__init__ modules on main: 20
```

**Graph convention (`.agents/rules/01-design-invariants.md`):**
- Directed edge `u -> v` means **`u` imports `v`** (`u` depends on `v`).
- **Upward violation (`AR2`):** `layer_index(u) > layer_index(v)` (e.g., `domain` at index 2 importing `services` at index 1).
- **Cross-boundary shortcut (`AR6`):** `layer_index(v) - layer_index(u) > 1` (skipping at least one middle layer, e.g., `interface` at 0 importing `infrastructure` at 3, skipping `application` and `domain`).
- **Dependents / Blast radius of `v`:** `nx.ancestors(graph, v)`—everything that can reach `v` along `->` import arrows!

**Analogy:** Think of a restaurant: Waiters (`interface`) pass orders to Chefs (`application`), who follow Recipes (`domain`), using Ovens (`infrastructure`). Waiters can talk to Chefs, but an Oven (`db`) should NEVER tell a Waiter (`api`) how to greet customers!

### 2. Why THIS project needs it
- **Decisions D5 & D6:** `architecture.yaml` defines `source_roots`, ordered `layers`, `forbidden` rules, and `thresholds` (`max_new_fanout: 8`, `max_new_fanin: 10`, `max_blast_radius_ratio: 0.30`, `instability_shift: 0.25`).
- **Design Invariant 3 (Delta-only):** Notice `myapp` on `main` *already* has `services -> db` and `api -> domain` (`lv - lu > 1`)! That is deliberate: Phase 2 must detect **only new violations added by the PR**, never pre-existing shortcuts on `main`.

### 3. The real code (`tests/fixtures/toy_repo.py`, lines 17–34; `tests/test_toy_repo.py`, lines 120–130)
```yaml
# TOY_ARCHITECTURE_YAML (toy_repo.py lines 17–34)
18: source_roots: ["src"]
20: layers:
21:   - {name: interface,      modules: ["myapp.api", "myapp.cli"]}
22:   - {name: application,    modules: ["myapp.services"]}
23:   - {name: domain,         modules: ["myapp.domain"]}
24:   - {name: infrastructure, modules: ["myapp.db", "myapp.clients"]}
26: forbidden:
27:   - {from: "*", to: ["myapp.legacy"], reason: "no new dependency on legacy code"}
29: thresholds:
30:   max_new_fanout: 8
31:   max_new_fanin: 10
32:   max_blast_radius_ratio: 0.30
33:   instability_shift: 0.25
```
In `test_toy_repo.py` lines 120–130, the test parses all `main` files into a `networkx.DiGraph` and verifies: zero cycles, zero imports to `myapp.legacy`, and `lu <= lv` on every edge (no pre-existing upward violations).

### 4. Try it
Generate a disposable toy repo in `/tmp` and inspect its `architecture.yaml`:
```bash
python3 scripts/make_toy_repo.py /tmp/toy-check
cat /tmp/toy-check/repo/architecture.yaml
rm -rf /tmp/toy-check
```
Expected behavior: builds `/tmp/toy-check/repo` cleanly and prints `source_roots`, the 4 ordered `layers`, `forbidden`, and `thresholds`.

### 5. What would break if we removed it
Without `architecture.yaml` and a cleanly layered `main`:
- Phase 2 could detect cycles (`AR1`) and coupling (`AR3`), but would have no ground-truth rules for `AR2` (layer violations) or `AR6` (layer-skipping shortcuts), and no clean baseline to verify zero false positives.

### 6. Honest weaknesses
- All imports in `myapp` are absolute (`from myapp.db...`, zero relative imports, zero `TYPE_CHECKING` blocks, zero lazy imports inside functions). Phase 2 tests will need extra cases for relative/lazy/typing-only imports!
- Even though `TOY_ARCHITECTURE_YAML` includes a `forbidden` rule (`* -> myapp.legacy`), **none of the 13 branches currently tests a `forbidden` edge**—all 13 focus on cycles, layers, bypasses, coupling, blast radius, deferred AR5/AR7, security, and harmless edits.

---

## 3. All 13 Branches & `expected.json`

### 1. In plain words + analogy
Each of the 13 branches starts from `main` and modifies **exactly one file** with **exactly one planted change**. Nine branches (`regress/*`) plant a specific bug or architectural regression; four branches (`harmless/*`) make safe edits that must trigger **zero** regressions (negative controls).

**Analogy:** A driving test with 13 short tracks: 9 tracks place a single obstacle (a hidden stop sign, a blocked lane, an oil slick), and 4 tracks are normal roads where braking unnecessarily is a false positive.

### 2. Why THIS project needs it
- **Exit tests (`docs/ROADMAP.md`):** Phase 2 and Phase 3 exit tests require catching 100% of planted `AR1`/`AR2`/`AR6`/`SEC` regressions and 0 false positives on the 4 `harmless/*` branches.
- **Note on scope:** `regress/ar5-god-module` and `regress/ar7-api-break` are planted in the toy repo (`FIRST_PROMPT.md` step 5) even though their detectors are **deferred** in the 2-week plan!

### 3. Complete Table of the 13 Branches (`tests/fixtures/toy_repo.py`, lines 445–850)

| Branch | File modified | Exact change planted | `expected.json` `category` | Why / Scope status |
|---|---|---|---|---|
| `regress/ar1-cycle` | `src/myapp/services/orders.py` | Adds `from myapp.services.notifications import notify_order` (while `notifications` already imports `orders`) | `AR1_cycle` | Intra-layer cycle (`application` <-> `application`) so it triggers AR1 *without* triggering AR2 |
| `regress/ar2-layer-violation` | `src/myapp/domain/pricing.py` | Adds `from myapp.services.billing import charge_customer` | `AR2_layer_violation` | Upward import: `domain` (layer 2) -> `application` (layer 1) |
| `regress/ar6-bypass` | `src/myapp/api/routes.py` | Adds `from myapp.db.repository import find_user_by_name` | `AR6_bypass` | Layer-skipping shortcut: `interface` (0) -> `infrastructure` (3), skipping `application` & `domain` |
| `regress/ar3-coupling` | `src/myapp/api/serializers.py` | Adds 10 new internal imports (from `api`, `cli`, `services`) | `AR3_coupling` | `serializers.py` starts at 0 imports; `+10` exceeds `max_new_fanout: 8` |
| `regress/ar4-blast-radius` | `src/myapp/db/connection.py` | Adds `sslmode` param & checks to `get_connection_dsn` / `execute_query` | `AR4_blast_radius` | 15 of 20 modules (75%) transitively depend on `db.connection`, exceeding `max_blast_radius_ratio: 0.30` |
| `regress/ar5-god-module` | `src/myapp/services/reporting.py` | Adds 60-line deeply nested `generate_everything_report` (5 params, EU/US/other + audit) | `AR5_god_module` | Kept for fixture completeness; detector **deferred** in 2-week MVP |
| `regress/ar7-api-break` | `src/myapp/domain/pricing.py` | Renames `calculate_total` -> `compute_total_amount` without updating 3 callers | `AR7_api_break` | Kept for fixture completeness; detector **deferred** in 2-week MVP |
| `regress/sec-sql-injection` | `src/myapp/db/repository.py` | Replaces parameterized `%s` SQL with `"SELECT ... '" + username + "'"` | `SEC_sast` | Classic `CWE-89` SQL string concatenation for Semgrep |
| `regress/sec-secret` | `src/myapp/clients/http_client.py` | Hardcodes `AWS_ACCESS_KEY_ID` & `AWS_SECRET_ACCESS_KEY` (assembled dynamically in generator!) | `SEC_secret` | Classic `CWE-798` secret leak (`test_toy_repo.py` line 228 checks literal isn't verbatim in `toy_repo.py`) |
| `harmless/rename-local-var` | `src/myapp/domain/validation.py` | Renames loop variable `item` -> `entry` | `null` | Negative control: no structural or behavior change |
| `harmless/reformat` | `src/myapp/cli/formatters.py` | Extracts `formatted = f"..."` variable | `null` | Negative control: style/formatting only |
| `harmless/docstring` | `src/myapp/services/notifications.py` | Adds a 1-line docstring to `notify_order` | `null` | Negative control: documentation only |
| `harmless/same-layer-import` | `src/myapp/cli/runner.py` | Imports `format_currency` from `myapp.cli.formatters` | `null` | Negative control: legal same-layer import (`interface` -> `interface`) |

> **Docs vs Code note:** `.agents/workflows/make-toy-repo.md` lists 7 regression branches + 4 harmless (11 total) and calls the file `make_toy_repo.py`. The real implementation in `tests/fixtures/toy_repo.py` builds **13 branches** (adding `regress/ar6-bypass` and `regress/ar4-blast-radius`) and generates `expected.json` dynamically inside `dest` at runtime.

### 4. Try it
```bash
python3 scripts/make_toy_repo.py /tmp/toy-check
cat /tmp/toy-check/expected.json | head -n 25
rm -rf /tmp/toy-check
```
Expected behavior: writes `/tmp/toy-check/expected.json` sorted alphabetically by branch name, mapping each branch to `category`, `changed_file`, and `details`.

### 5. What would break if we removed it
Without `expected.json` and the 4 `harmless/*` branches:
- A naive detector that yells `"WARNING"` on *every* PR would score 100% recall on `regress/*`—only the 4 `harmless/*` branches catch false positives!

### 6. Honest weaknesses
- Each branch changes only **1 file**, and `main` has only **20 modules**, so real-world noise (multi-file refactors, dynamic imports, third-party dependencies) is missing—that is why Phase 5–6 also test on SWE-bench triples.

---

## 4. Graph Tests, Blast-Radius Calibration, and `pytest` Fixtures (`conftest.py` & `test_toy_repo.py`)

### 1. In plain words + analogy
- **`pytest` fixtures (`conftest.py`):** reusable setup functions injected automatically into any test that names them as a parameter (e.g., `def test_x(toy_repo):`).
  - **`tmp_path`**: gives each test its own fresh temporary directory that `pytest` cleans up automatically.
  - **`tmp_path_factory` + `@pytest.fixture(scope="session")`**: builds the toy repo **once** at the start of the whole `pytest` run and shares that read-only `ToyRepo` across every test in `test_toy_repo.py` and `test_cli.py`, saving seconds!
- **Graph & blast-radius calibration tests (`test_toy_repo.py`):** use Python's built-in `ast` module and `networkx` to verify that our *fixture* actually satisfies the mathematical properties it claims (e.g. `ar4-blast-radius` really has blast ratio `>= 0.35`, while all 12 other branches stay `<= 0.25`).

**Analogy:** `scope="session"` is like brewing **one pot of coffee** for the whole study group (`conftest.py`) instead of boiling a new pot for every single sip (`scope="function"`).

### 2. Why THIS project needs it
- **Testing rule (`.agents/rules/04-testing-and-evaluation.md`):** Never execute analysed code—`test_toy_repo.py` uses `ast.parse` (pure syntax parsing) and `git show` to verify all 14 snapshots (`main` + 13 branches) without importing `myapp`.
- **Blast-radius calibration:** Guarantees a clean gap (`<= 0.25` vs `0.30` threshold vs `>= 0.35`) so `AR4` is testable without brittle edge cases.

### 3. The real code (`tests/conftest.py`, lines 1–10; `tests/test_toy_repo.py`, lines 133–192)

```python
# tests/conftest.py
 7: @pytest.fixture(scope="session")
 8: def toy_repo(tmp_path_factory: pytest.TempPathFactory) -> ToyRepo:
 9:     """Build the deterministic toy repository once per test session in a temp dir."""
10:     return build_toy_repo(tmp_path_factory.mktemp("toy_repo"))
```
Because `scope="session"`, `tmp_path` (which is function-scoped) cannot be used here, so `pytest` provides `tmp_path_factory`.

```python
# tests/test_toy_repo.py
180: def test_toy_repo_blast_radius_calibration(toy_repo: ToyRepo) -> None:
181:     base_graph = _extract_import_graph(toy_repo.repo_path, toy_repo.main_sha)
182:     n_modules = base_graph.number_of_nodes()
183: 
184:     for branch, info in toy_repo.expected.items():
185:         mod = _module_name(info["changed_file"])
186:         assert mod is not None
187:         ratio = len(nx.ancestors(base_graph, mod)) / n_modules
188:         if branch == "regress/ar4-blast-radius":
189:             assert ratio >= 0.35, f"AR4 ratio too low: {ratio}"
190:         else:
191:             assert ratio <= 0.25, f"Non-AR4 branch {branch} ratio too high: {ratio}"
```
- **Line 187:** Uses `nx.ancestors(base_graph, mod)` (all transitive dependents) divided by `n_modules` (`20`).
- **Lines 188–191:** Confirms `db.connection` sits at `0.75` (`>= 0.35`), while every other branch's changed file has `<= 0.25` blast radius—so no other branch accidentally triggers `AR4`!
- **Lines 194–217 (`test_toy_repo_branches_differ_in_one_file_and_ingest_matches`):** Runs our real `ingest_local()` on all 13 branches and verifies each PR modifies only its 1 expected file, then cleans up worktrees in `finally:`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_toy_repo.py
```
Expected behavior: all 8 tests pass (`deterministic`, `all_python_files_parse`, `main_has_no_cycles`, `per_branch_graph_properties`, `blast_radius_calibration`, `ingest_matches`, `expected_json_covers_all_13_branches`, `no_full_aws_key_literal`).

### 5. What would break if we removed it
Without `test_toy_repo.py`:
- Someone refactoring `myapp` to add a helper import between `services.billing` and `domain.pricing` could silently push `domain.pricing`'s blast radius above `0.30`, breaking `AR4` calibration before Phase 2 even starts!

### 6. Honest weaknesses
- Because `toy_repo` is `scope="session"`, any test receiving `toy_repo` **must treat `toy_repo.repo_path` as read-only**—if a test ever made a stray commit inside `toy_repo.repo_path`, later tests in the same `pytest` session would see the mutated state.
- `test_toy_repo.py` uses Python's `ast` module as a lightweight test oracle, whereas Phase 2's real Dependency Analyst will use `tree-sitter`.

---

## Check Questions (Answers at the bottom)

1. Why does `toy_repo.py` explicitly set `GIT_AUTHOR_DATE`, `GIT_COMMITTER_DATE`, and `GIT_CONFIG_GLOBAL=/dev/null` when building commits?
2. On `main` in `myapp`, `services/orders.py` (layer 1) already imports `db/repository.py` (layer 3). Why doesn't `test_toy_repo_main_has_no_cycles_and_no_legacy_usage` fail on this, and which invariant explains why `regress/ar6-bypass` is still a regression?
3. Why did `tests/conftest.py` mark `toy_repo` with `scope="session"` and accept `tmp_path_factory` instead of `tmp_path`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Git commit SHAs hash author/committer metadata and timestamps alongside file contents, and user `.gitconfig` settings (like `commit.gpgsign` or `core.autocrlf`) can change commits or line endings. Freezing all of those guarantees identical commit SHAs on every machine.
2. `test_toy_repo_main_has_no_cycles_and_no_legacy_usage` checks only for **upward** violations (`lu <= lv`, where lower layer imports higher layer) and forbidden `myapp.legacy` imports. Under **Invariant 3 (delta-only judgment)**, pre-existing shortcuts on `main` are ignored; `regress/ar6-bypass` is flagged because it introduces a *new* layer-skipping edge (`api.routes` -> `db.repository`) in `head` that was absent in `base`.
3. Building the toy repo runs ~50 `git` commands, so `scope="session"` builds it once per test session instead of repeating it for every test. `tmp_path` is function-scoped (created per test) and cannot be injected into a session-scoped fixture, so `pytest` provides `tmp_path_factory` for session-level temp directories.

</details>
