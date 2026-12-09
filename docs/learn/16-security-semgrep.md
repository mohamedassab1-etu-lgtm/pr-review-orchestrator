# Part 16 — SAST & Offline Semgrep Double-Scan (`rules/python_security.yaml`, `semgrep_runner.py`)

In Phase 3a, the **Security Reviewer** (`src/prreview/agents/security/`) combines two deterministic scanners: **Semgrep** (structural vulnerability patterns, covered here) and an **added-lines secret scanner** (covered in Part 17). Because analysed repositories are untrusted and our Docker sandbox has `--network none` and no `.git`, running Semgrep safely requires vendored rules, subprocess hardening, and a clever **double-scan + multiset fingerprint diff**.

---

## 1. SAST & Semgrep from Zero (`pattern`, Metavariables, `...`, Taint Mode)

### 1. In plain words + analogy
**SAST** (*Static Application Security Testing*) scans source code for security bugs **without running the application** (unlike dynamic testing, which sends live attacks to a running server).

**Semgrep** is a fast, syntax-aware SAST scanner. Instead of brittle regexes, you write YAML rules that look like Python code itself:
- **`pattern:`** matches code structure (ignoring spaces, comments, and line breaks).
- **Metavariables (`$DB`, `$SINK`, `$FUNC`, `$CMD`):** uppercase `$NAME` placeholders that match *any* variable or expression.
- **Ellipsis (`...`):** matches zero or more arguments or lines inside a call or block (e.g., `subprocess.$FUNC(..., shell=True, ...)` catches `shell=True` anywhere in the argument list).
- **`pattern-not:` / `pattern-either:` / `patterns:`:** combine or exclude sub-patterns (AND / OR / NOT logic).
- **Taint mode (`mode: taint`):** tracks untrusted or dynamic data flowing from a **`pattern-sources`** (like `$A + $B` or `f"..."`) through variable assignments into a dangerous **`pattern-sinks`** (like `$DB.execute($SINK, ...)`). In general Semgrep taint mode, an optional **`pattern-sanitizers`** block marks functions that clean tainted data; in our `py-sql-injection` rule, we exclude safe constant literals (`"..." + "..."`) directly via `pattern-not` inside `pattern-sources`.

**Analogy:** Regex is searching a recipe book for the exact word `"fire"`. Semgrep is a **kitchen safety inspector** looking for the *pattern* `"pour [ANY_FLAMMABLE_LIQUID] near [ANY_OPEN_FLAME]"` (`mode: taint`: source -> sink), even if the cook poured it into a bowl named `query` on line 3 before putting it on the stove on line 4!

### 2. Why THIS project needs it
- **Design Invariant 1 & Decision D8:** Vulnerability detection must be deterministic and work offline inside `--network none` Docker.
- **Taint tracking example:** In `toy_repo.py` (`regress/sec-sql-injection`), the vulnerable code assigns `query = "SELECT ... '" + username + "'"` on line 9 and calls `execute_query(dsn, query)` on line 10—only taint mode connects line 9 (`$A + $B`) to line 10 (`execute_query`)!

### 3. The real code (`rules/python_security.yaml`, lines 1–26)
```yaml
 1: rules:
 2:   - id: py-sql-injection
 3:     mode: taint
 4:     languages:
 5:       - python
 6:     severity: ERROR
 7:     message: Potential SQL injection via dynamically formatted SQL string passed to database execution.
 8:     metadata:
 9:       cwe: CWE-89
10:       confidence: "0.85"
11:     pattern-sources:
12:       - patterns:
13:           - pattern-either:
14:               - pattern: 'f"..."'
15:               - pattern: '$A + $B'
16:               - pattern: '$A.format($ARG, ...)'
17:               - pattern: '$A % $B'
18:           - pattern-not: '"..." + "..."'
19:           - pattern-not: '"..." % "..."'
20:           - pattern-not: '"...".format("...")'
21:     pattern-sinks:
22:       - pattern: $DB.execute($SINK, ...)
23:       - pattern: $DB.executemany($SINK, ...)
24:       - pattern: execute_query($DSN, $SINK, ...)
25:       - pattern: execute_query($SINK, ...)
```
- **Line 3 (`mode: taint`):** Tracks data flow from `pattern-sources` into `pattern-sinks`.
- **Lines 14–20:** Flags f-strings, `+`, `.format()`, and `%` formatting, while `pattern-not` ignores harmless string-literal concatenation like `"SELECT a " + "FROM users"`.
- **Lines 22–25:** Catches both standard DB cursors (`$DB.execute`) and custom wrappers like `myapp`'s `execute_query(dsn, query)`.

### 4. Try it
```bash
git show 58730f2:rules/python_security.yaml | grep -E "^\s*(-\s*id:|cwe:|severity:)"
```
Expected behavior: lists all 8 vendored rule IDs, their CWE numbers, and `ERROR`/`WARNING` severities.

### 5. What would break if we removed it
Without `mode: taint`, `query = "..." + username; execute_query(dsn, query)` split across two lines would slip right past a single-line pattern match.

### 6. Honest weaknesses
- `py-sql-injection` treats *any* non-literal `+` / `f"..."` reaching `.execute(...)` as a taint source—even if the interpolated value is a trusted column name or validated integer (`true_positive` vs `false_positive` is why Phase 3b adds LLM triage!).

### 7. Defense line
*"We use Semgrep's structural AST patterns and `mode: taint` so multi-line string-concatenated SQL queries reaching `.execute` or `execute_query` are caught while parameterized queries are ignored."*

---

## 2. The 8 Vendored Rules (`rules/python_security.yaml`) & Why They Are Vendored

### 1. In plain words + analogy
**Vendored** means storing our own local YAML rule file (`rules/python_security.yaml`) right inside the Git repository instead of passing `--config p/python` to download rules from Semgrep's online registry at runtime.

Why vendor our rules?
1. **Offline sandbox (`--network none`):** Containers have zero internet access—online registry fetches would fail immediately.
2. **Determinism (Invariant 1 & D7):** Upstream `p/python` rules update unpredictably; vendoring freezes exact rules across evaluation runs.
3. **Speed & Licensing:** Local rules run in `~0.3s` with zero registry overhead and clean self-authored licensing.

*(Note on `docs/PROJECT_SPEC.md` §10: the spec sketched 5 examples—SQL concat, `shell=True`, unsafe `yaml.load`, `eval`, weak hash—and the real `rules/python_security.yaml` implements **8 rules**, adding `os.system`, `pickle`, and `requests verify=False`.)*

### 2. All 8 Vendored Rules (`rules/python_security.yaml`, lines 1–125)

| Rule ID | CWE | Semgrep Severity -> Ours | Conf. | What It Catches | Positive Example | Negative Example |
|---|---|---|---|---|---|---|
| `py-sql-injection` | `CWE-89` | `ERROR` -> `high` | `0.85` | Tainted string formatting into `execute`/`executemany`/`execute_query` | `cursor.execute(f"DELETE ... {u}")` | `cursor.execute("... %s", (u,))` |
| `py-subprocess-shell-true` | `CWE-78` | `ERROR` -> `high` | `0.90` | `subprocess.*(..., shell=True, ...)` | `subprocess.run(cmd, shell=True)` | `subprocess.run(["echo", c])` |
| `py-os-system-nonliteral` | `CWE-78` | `ERROR` -> `high` | `0.85` | `os.system($CMD)` with non-literal arg | `os.system("ls " + c)` | `os.system("ls -la")` |
| `py-yaml-unsafe-load` | `CWE-502` | `ERROR` -> `high` | `0.90` | `yaml.load` without `SafeLoader`/`CSafeLoader`, or `yaml.unsafe_load` | `yaml.load(s)` | `yaml.load(s, Loader=yaml.SafeLoader)` |
| `py-pickle-loads` | `CWE-502` | `ERROR` -> `high` | `0.85` | `pickle.load`/`loads` or `_pickle.load`/`loads` | `pickle.loads(data)` | `json.loads(data)` |
| `py-eval-exec-nonliteral` | `CWE-95` | `ERROR` -> `high` | `0.85` | `eval`/`exec` on non-literal argument | `eval(code)` | `eval("1 + 2")` |
| `py-weak-hash` | `CWE-327` | `WARNING` -> `medium` | `0.75` | `md5`/`sha1`/`hashlib.new` unless `usedforsecurity=False` | `hashlib.md5(x).hexdigest()` | `hashlib.md5(x, usedforsecurity=False)` |
| `py-requests-verify-false` | `CWE-295` | `WARNING` -> `medium` | `0.90` | `requests.$METHOD(..., verify=False)` or `$SESSION.request(...)` | `requests.get(u, verify=False)` | `requests.get(u)` |

### 3. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_security_agent.py::test_vendored_rules_single_batch_positive_and_negative
```
Expected behavior: scans all 8 positive and 8 negative snippets in a single batch (`SQL` tests 5 forms), passes all assertions, and verifies raw SQL strings never appear in `report.model_dump_json()`.

### 4. What would break if we removed it
Using `--config p/default` online would immediately crash inside `--network none` Docker and change evaluation scores whenever Semgrep Labs edits a rule upstream.

### 5. Honest weaknesses
- Having only 8 rules trades breadth for high precision and ~2.5s speed; vulnerabilities outside these 8 CWEs (like SSRF, path traversal, or `tempfile.mktemp`) are not detected.

### 6. Defense line
*"Vendoring 8 concise YAML rules inside `rules/` makes Semgrep 100% offline inside `--network none` containers, deterministic for evaluation, and fast (`~2.5s` per tree)."*

---

## 3. Double Scan + Multiset Fingerprint Diff & Disk Snippets (`semgrep_runner.py`)

### 1. In plain words + analogy
Why can't we use Semgrep's built-in `semgrep --baseline-commit`?
Because **inside the Docker sandbox, `.git` does not exist!** (Even on the host, detached worktrees point back to host `.git` paths that aren't mounted inside the container.) So Semgrep has no Git history inside Docker.

Our solution (`run_semgrep_double_scan`) scans **both** changed files in `head` and changed files in `base` (mapping `old_path -> new_path` for renames!), and compares them with a **multiset (`Counter`) fingerprint diff**:
1. **Line-independent fingerprint:** `(rule_id, canonical_path, normalized_snippet)` where `normalized_snippet = " ".join(snippet.split())` collapses spaces/indentation and **line numbers are never included**!
2. **Multiset subtraction (`diff_sast_matches`):**
   - **Moved line:** `base` has 1 copy at line 5, `head` moves it to line 40 -> `1 - 1 = 0` -> **NOT reported**!
   - **Duplicated line:** `base` has 1 copy at line 5, `head` keeps line 40 AND pastes a second copy at line 55 -> the first consumes `base`'s count, leaving **`1` new finding** at line 55!
3. **Why read snippets from disk (`_read_snippet_lines`), never `extra.lines`?** Because when Semgrep runs offline without logging into Semgrep App, `extra.lines` often contains the placeholder string `"requires login"`! Reading `[start_line..end_line]` directly from disk via `_resolve_target_path` gives real code to fingerprint—while `Evidence.data` stores only `snippet_sha256` (never raw code text!).
4. **Severity, confidence, and `rule_id` normalization:** `_SEVERITY_MAP` maps `ERROR -> "high"`, `WARNING -> "medium"`, `INFO -> "low"`. Crucially, line 321 does `raw_check_id.rsplit(".", 1)[-1]` to strip the directory prefix (`app.rules.python_security.py-sql-injection` vs `rules.python_security.py-sql-injection`), so Docker and host `--mode none` produce **identical** `rule_id`s and finding IDs!

```
head changed .py files ---> semgrep scan ---> head_matches (rule_id, canonical_path, norm_snippet)
base changed .py files ---> semgrep scan ---> base_matches (old_path mapped to canonical head path!)
                                                  |
                                                  v
                                     Counter(base) subtracted from sorted(head)
                                       - Moved / re-indented match  -> 0 new
                                       - Duplicated match           -> 1 new
                                       - Newly introduced match     -> 1 new
```

**Analogy:** Checking a library before and after a renovation when you don't have the checkout log: take an inventory count of risky books on each shelf (`base` vs `head` `Counter`). Moving a dusty old book from shelf 5 to shelf 40 doesn't change the count; adding a second copy does!

### 2. Why THIS project needs it
- **Design Invariant 3 & Decision D8:** Enforces delta-only judgment inside a `.git`-free container (`docs/PROJECT_SPEC.md` §10).
- **Recorded Flask smoke check:** On `pallets__flask-5063`, Semgrep matched `1` pre-existing issue in `base` and `1` in `head` -> fingerprint diff yielded **`0` new findings**!

### 3. The real code (`src/prreview/agents/security/semgrep_runner.py`, lines 320–365, 439–466)
```python
320:         # Strip host/container rules path prefix so IDs match identically across docker and none.
321:         rule_id = raw_check_id.rsplit(".", 1)[-1]
...
347: def diff_sast_matches(base_matches, head_matches) -> list[SastMatch]:
352:     base_counts = Counter(m.fingerprint for m in base_matches)
353:     remaining = dict(base_counts)
354:     ordered_head = sorted(head_matches, key=lambda m: (m.canonical_path, m.start_line, ...))
358:     new_matches: list[SastMatch] = []
359:     for m in ordered_head:
360:         fp = m.fingerprint
361:         if remaining.get(fp, 0) > 0:
362:             remaining[fp] -= 1
363:             continue
364:         new_matches.append(m)
365:     return new_matches
```
```python
445:         if fd.status in ("A", "M", "R"):
446:             head_targets[norm_head] = norm_head
447:         if fd.status in ("M", "R", "D"):
448:             norm_base = normalize_result_path(fd.old_path or fd.path)
449:             base_targets[norm_base] = norm_head
```
- **Lines 447–449:** For a rename (`old.py` -> `new.py`), `base` scans `old.py` (`norm_base`), tags its `canonical_path` as `new.py` (`norm_head`), and matches it straight against `head`!

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_security_agent.py::test_fingerprint_diff_moved_duplicated_and_renamed
```
Expected behavior: confirms moved/renamed match yields `[]` while duplicated match reports only the second copy at line 55.

### 5. What would break if we removed it
- Using `set` instead of `Counter`: duplicating a vulnerable `md5()` line in the same file would wrongly subtract to `0` instead of reporting the new copy.
- Including `start_line` in `fingerprint`: adding 1 import line at the top of a file would shift every old vulnerability down by 1 line and report the entire file as brand-new bugs!

### 6. Honest weaknesses
- If a PR rewrites formatting *across line breaks* differently or changes variable names around an existing vulnerability, `normalized_snippet` changes slightly and can re-report the edited line as new (actually often desirable when someone edits a vulnerable line!).
- Note `run_semgrep_double_scan` scans only `.py` files listed in `pr.file_details` (changed files), keeping runtime fast (`~2.5s` per tree), though non-Python files aren't scanned.

### 7. Defense line
*"Because `.git` is absent inside our sandbox, we run Semgrep on changed files in both `base` and `head` and subtract matches using a multiset (`Counter`) of `(rule_id, canonical_path, normalized_snippet)` read directly from disk."*

---

## 4. Subprocess Hardening & Partial-Status Safety (`semgrep_runner.py`, `security/agent.py`)

### 1. In plain words + analogy
Invoking an external CLI binary (`semgrep`) on untrusted repository files requires six defensive locks in `semgrep_runner.py`:
1. **`find_semgrep_binary()` (line 106):** looks strictly at `Path(sys.executable).parent / "semgrep"`—never searching arbitrary `$PATH` directories for a spoofed executable.
2. **`_minimal_semgrep_env()` (line 115):** builds the child environment strictly from constants (`PATH`, `HOME=/tmp`, `SEMGREP_SEND_METRICS=off`, `SEMGREP_ENABLE_VERSION_CHECK=0`)—zero host `os.environ` keys copied.
3. **Target prefix `./` (line 181):** passes targets as `./<rel_path>` (`safe_targets`) with `cwd=tree_dir`, so a maliciously named file like `--config=evil.py` becomes `./--config=evil.py` and cannot be parsed by Semgrep as a CLI flag!
4. **`--no-git-ignore` (line 189):** guarantees a repo's `.gitignore` cannot trick Semgrep into silently skipping a file we asked it to scan.
5. **`start_new_session=True` + `os.killpg(proc.pid, signal.SIGKILL)` (lines 205, 214):** `semgrep` spawns child `semgrep-core` OCaml processes. Putting it in its own process group and calling `killpg` on timeout kills the entire process tree instead of leaving orphan `semgrep-core` processes eating host/container RAM!
6. **Skipped files force `"partial"` (`security/agent.py` line 66):** if Semgrep is missing, had a scan error, or skipped *any* file (`semgrep_skipped > 0`), `status` becomes `"partial"`—a skipped file never silently looks clean!

**Analogy:** Calling `semgrep` is like hiring an outside contractor to inspect a building: you verify their badge at your own door (`sys.executable.parent`), give them an empty toolkit with no keys (`_minimal_semgrep_env`), put every address inside a sealed envelope (`./...`), keep a master breaker for their whole crew (`killpg`), and mark the inspection `"partial"` if any room door was locked (`semgrep_skipped > 0`).

### 2. Recorded Numbers & Timings
- **`regress/sec-sql-injection`:** `SEC_sast` `py-sql-injection` (`CWE-89`), severity `high`, confidence `0.85`, `src/myapp/db/repository.py` line `10`.
- **Docker timings:** Security takes `~7s` per PR in Docker (`~2.5s` per tree for Semgrep x 2 trees + overhead).
- **`pallets__flask-5063` & `mwaskom__seaborn-2848`:** `0` new security findings on either (`flask` had `1` Semgrep match in `base` and `1` in `head` -> `new = 0`).

### 3. The real code (`src/prreview/agents/security/semgrep_runner.py`, lines 181–218; `security/agent.py`, lines 66–67)
```python
# semgrep_runner.py
181:     safe_targets = [f"./{normalize_result_path(p)}" for p in sorted(rel_targets)]
182:     cmd = [
183:         str(semgrep_bin), "scan", "--json", "--quiet",
187:         "--metrics=off", "--disable-version-check", "--no-git-ignore",
189:         "--config", str(rules_path), "--timeout", str(SEMGREP_PER_FILE_TIMEOUT_S),
194:         *safe_targets,
195:     ]
197:     proc = subprocess.Popen(cmd, cwd=tree_dir, env=_minimal_semgrep_env(semgrep_bin),
204:                             shell=False, start_new_session=True, ...)
210:     try:
211:         stdout, stderr = proc.communicate(timeout=timeout_s)
212:     except subprocess.TimeoutExpired:
214:         os.killpg(proc.pid, signal.SIGKILL)
```
```python
# security/agent.py
66:     is_partial = (not sast_res.semgrep_available) or sast_res.scan_errors > 0 or sast_res.semgrep_skipped > 0
67:     status: Literal["ok", "partial"] = "partial" if is_partial else "ok"
```

### 4. Try it (light command on `/tmp/teach-toy`, then delete `/tmp/teach-toy`)
```bash
source ~/.venvs/prreview/bin/activate
python scripts/make_toy_repo.py /tmp/teach-toy
BASE=$(git -C /tmp/teach-toy/repo rev-parse main)
HEAD=$(git -C /tmp/teach-toy/repo rev-parse regress/sec-sql-injection)
prreview security --repo /tmp/teach-toy/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
rm -rf /tmp/teach-toy
```
Expected behavior: prints `AgentReport` JSON with one `SEC_sast` finding (`py-sql-injection`, `CWE-89`, `severity: "high"`, `confidence: 0.85`, `src/myapp/db/repository.py` line `10`), `new_sast_findings: 1.0`, `new_secrets: 0.0`, and cleans up worktrees.

### 5. What would break if we removed it
- Without `./` prefixing: a file named `--config=evil.yaml` in a PR turns into a Semgrep CLI flag.
- Without `killpg`: timing out `semgrep` leaves `semgrep-core` running in memory.
- Without `semgrep_skipped > 0 -> "partial"`: a huge or crashing file skipped by Semgrep would falsely look like `status="ok"`, `0` vulnerabilities!

### 6. Honest weaknesses
- Scanning both `base` and `head` runs Semgrep twice (`~2.5s` each = `~5s` just in Semgrep startup/parsing per PR), even when a PR only adds new files (`base_targets` empty skips `base`, saving 2.5s, whereas modifying 1 file runs both).

### 7. Defense line
*"Every Semgrep subprocess is pinned to `sys.executable`'s sibling binary with a constant-only env, `./` target prefixes, process-group `killpg` timeouts, and `status='partial'` whenever any file is skipped."*

---

## 5. Do-It-by-Hand Fingerprint Exercise (Answers at the End!)

Suppose `base` (`src/old_util.py`) has:
- Line 4: `h = hashlib.md5(user_id.encode())`
- Line 20: `val = yaml.load(raw_cfg)`

In the PR (`head`), `src/old_util.py` is **renamed** to `src/new_util.py`, `status="R"`, and now contains:
- Line 12: `h = hashlib.md5(   user_id.encode()   )` *(moved & extra spaces)*
- Line 30: `val = yaml.load(raw_cfg)` *(moved)*
- Line 35: `val = yaml.load(raw_cfg)` *(new duplicated copy)*

**Questions:**
1. What are the `(rule_id, canonical_path, normalized_snippet)` fingerprints in `base` and in `head`?
2. After running `diff_sast_matches(base_matches, head_matches)`, how many findings are reported, and on which exact line(s)?

---

## Check Questions (Answers at the bottom)

1. Why do we use double-scan + fingerprint diff instead of `semgrep --baseline-commit`, and why are line numbers excluded from the fingerprint?
2. Why does `_read_snippet_lines` read source lines directly from disk rather than trusting Semgrep's JSON `extra.lines` field?
3. Why does `_run_semgrep_process` use `start_new_session=True` + `os.killpg` and prefix every target path with `./`?

---

<details>
<summary>Answers to Do-It-by-Hand Exercise & Check Questions</summary>

### Do-It-by-Hand Fingerprint Exercise Answers
1. Because `src/old_util.py` was renamed to `src/new_util.py`, `base_targets` maps `"src/old_util.py" -> canonical "src/new_util.py"`, and `" ".join(snippet.split())` collapses extra whitespace:
   - **`base` multiset (`Counter`):**
     - `("py-weak-hash", "src/new_util.py", "h = hashlib.md5(user_id.encode())")`: **1**
     - `("py-yaml-unsafe-load", "src/new_util.py", "val = yaml.load(raw_cfg)")`: **1**
   - **`head` list (sorted by line):**
     - Line 12: `("py-weak-hash", "src/new_util.py", "h = hashlib.md5(user_id.encode())")`
     - Line 30: `("py-yaml-unsafe-load", "src/new_util.py", "val = yaml.load(raw_cfg)")`
     - Line 35: `("py-yaml-unsafe-load", "src/new_util.py", "val = yaml.load(raw_cfg)")`
2. **Result:** **1 finding** reported—**`py-yaml-unsafe-load` at line 35**! Line 12 matches `base`'s `md5` fingerprint (even with extra spaces and rename), line 30 consumes `base`'s `yaml.load` count (`1 -> 0`), and line 35 remains as `1` new finding.

### Check Question Answers
1. Inside the ephemeral Docker sandbox there is no `.git` directory, so `semgrep --baseline-commit` cannot run. Excluding line numbers from `(rule_id, canonical_path, normalized_snippet)` ensures moving an existing vulnerable line down by 10 lines does not falsely report it as newly introduced.
2. When Semgrep runs offline without being logged in, its `extra.lines` JSON field can contain a `"requires login"` placeholder instead of actual code. Reading `[start_line..end_line]` from disk ensures accurate fingerprints (while storing only `snippet_sha256` in `Evidence.data`).
3. `semgrep` spawns child `semgrep-core` processes, so `start_new_session=True` + `os.killpg` kills the entire process group on timeout instead of leaving orphans. Prefixing every target with `./` prevents a file named `--config=evil.py` from being interpreted as a Semgrep CLI flag.

</details>
