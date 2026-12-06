# Part 04 — Git Internals & Local PR Ingestion (`ingest.py`)

Before any analyst can inspect a pull request, `src/prreview/nodes/ingest.py` has to turn a raw Git repository and two commit IDs into two clean folders (`base_dir`, `head_dir`) and a bounded `PRContext`. Because every file name, file content, and Git hook inside an analysed repository is **untrusted** (`.agents/rules/02-security-sandbox.md`), ingestion is also our first security barrier.

---

## 1. Git Internals from Scratch

### 1. In plain words + analogy
If you only know `git add` and `git commit`, here are the 11 Git building blocks used in `ingest.py`:

1. **Commit:** a complete, frozen snapshot of the whole repository at one moment in time, plus a pointer to its parent commit(s).
2. **SHA (Commit Hash):** the unique 40-character hexadecimal fingerprint (e.g. `b5c7598481...`) identifying one commit; the first 7+ characters (`b5c7598`) are a short alias.
3. **Branch:** just a movable sticky note (a name like `main` or `regress/ar1-cycle`) pointing to one commit SHA.
4. **HEAD:** a pointer telling Git *"which commit or branch is currently checked out in this folder."* When `HEAD` points straight to a SHA instead of a branch name, Git calls that **detached HEAD**.
5. **Worktree:** an extra working folder attached to the same `.git` database, allowing two different commits (`base` and `head`) to sit side-by-side on disk at the same time without copying `.git`.
6. **Ancestor (`--is-ancestor`):** commit `A` is an ancestor of `B` if you can walk backward from `B` through parent links and reach `A`.
7. **`merge-base` and three-dot diff (`base...head`):** if `main` moved forward after a feature branch split off, comparing `base..head` mixes unrelated commits from `main`. **`merge-base`** finds the common split point, and `git diff base...head` compares `merge-base(base, head)` against `head`—showing **only what the PR changed**.
8. **`--name-status`:** asks Git only for each file's single-letter change status (`A` added, `M` modified, `D` deleted, `R` renamed) and path, without printing file contents.
9. **`-M` (rename detection):** tells Git to pair a deleted old file + similar added new file as `R100 old.py new.py` instead of `D old.py` + `A new.py`.
10. **`-U0` hunks:** `-U0` means **0 lines of unchanged context** in a diff. Each changed block starts with a hunk header like `@@ -15,2 +15,3 @@` (meaning: in the new file, 3 lines starting at line 15 changed). If only 1 line changed, Git shortens `+23,1` to `+23`.
11. **`-z` and `core.quotePath=false`:** normally Git wraps non-ASCII filenames (like `my file é.py`) in octal escapes (`"my file \303\251.py"`) and separates lines with newlines. `core.quotePath=false` keeps real UTF-8 characters, and `-z` separates fields with **NUL bytes (`\x00`)**—the one character that can never exist inside a Linux filename.

**Analogy:** Imagine comparing two versions of a house blueprint:
- A **worktree** is laying the old blueprint (`base`) and new blueprint (`head`) side-by-side on two tables in `/home/mohamed/prreview-work/` without disturbing the filing cabinet (`.git`).
- `merge-base` ensures you compare the renovation against the version *when the contractor started*, not a neighbor's later edit.
- `-z` is packing each blueprint sheet into its own sealed envelope so a filename with spaces or accents can never be misread.

### 2. Why THIS project needs it
- **Design Invariant 3 (Delta-only judgment):** We must inspect *both* `base_dir` and `head_dir` side-by-side and know exact changed line ranges (`changed_ranges`) and renames (`old_path` -> `path`).
- **Security (D8):** Analysed repositories can contain malicious `.git/hooks/` scripts, spaces/newlines in filenames, or git CLI flag names like `--output=x`.

### 3. The real commands (`src/prreview/nodes/ingest.py`, lines 194–200, 499–512)
```python
# Check base is an ancestor of head:
_run_git(["merge-base", "--is-ancestor", base_sha, head_sha], ...)

# Get statuses + renames using NUL-byte separation:
["diff", "--name-status", "-M", "-z", "--no-ext-diff", "--no-textconv", f"{resolved_base}...{resolved_head}"]

# Get exact changed line ranges with 0 context lines:
["diff", "-U0", "-M", "--no-ext-diff", "--no-textconv", f"{resolved_base}...{resolved_head}"]
```

### 4. Try it (on THIS repository — read-only!)
```bash
git merge-base --is-ancestor e6ff012 b5c7598 && echo "e6ff012 is ancestor of b5c7598"
git diff --name-status -M e6ff012...56b9028
git diff -U0 e6ff012...56b9028 -- DECISIONS.md | head -n 14
```
Observed output:
```text
e6ff012 is ancestor of b5c7598
M	AGENTS.md
M	DECISIONS.md
M	docs/PROGRESS.md
M	docs/PROJECT_SPEC.md
M	docs/ROADMAP.md
diff --git a/DECISIONS.md b/DECISIONS.md
...
@@ -15,2 +15,2 @@
-| 2 | Agent framework | LangGraph |
-| 3 | LLM provider(s) | Local Ollama (`qwen2.5-coder:7b`, CPU) for both small and large roles; no API key (see D3) |
+| 2 | Agent framework | LangGraph (confirmed by professor: no framework imposed) |
+| 3 | LLM provider(s) | Local Ollama (`qwen2.5-coder:7b`, CPU) for both small and large roles; no API key (see D3; accepted by professor) |
@@ -23 +23 @@
```
Notice `@@ -23 +23 @@`—when 1 line changes, Git omits `,1`!

### 5. What would break if we removed it
- Without `-M`: renaming `old_name.py` to `new_name.py` looks like deleting a module and creating a brand new one, falsely triggering coupling/API spikes.
- Without `-z` and `core.quotePath=false`: a file named `my file é.py` breaks line-based splitting and comes back octal-escaped.
- Without `--is-ancestor`: passing swapped SHAs (`head` then `base`) silently analyzes the *reverse* diff!

### 6. Honest weaknesses
- Requiring `base` to be an ancestor of `head` (`_verify_ancestor`) means if someone passes `main` (which moved ahead) and an un-rebased branch `feat`, `ingest_local` rejects it and tells the user *"base is not an ancestor of head; pass the merge-base"* instead of silently computing `merge-base` automatically.

---

## 2. Safeguards & Hardened Git Subprocesses (`ingest.py`, lines 103–206)

### 1. In plain words + analogy
Every input from an analysed repo—the SHA strings, file paths, `.git/config`, and git hooks—could be crafted by an attacker. So `ingest.py` puts four locks on every `git` call:
1. **`validate_sha`**: rejects anything except 7–40 hex characters (blocks `"--output=x"` or branch names).
2. **`safe_resolve_in_worktree`**: rejects `""`, paths starting with `"-"`, absolute paths (`/etc/passwd`), and `".."` traversal, and verifies resolved non-symlinks stay inside `worktree_root`.
3. **`_minimal_git_env`**: strips all host environment variables (`.env` tokens, `HOME`, etc.) and sets `GIT_TERMINAL_PROMPT=0`, `LC_ALL=C`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`.
4. **`_run_git`**: calls `subprocess.run(..., shell=False, timeout=...)` with an explicit argument list, disabling hooks (`core.hooksPath=/dev/null`), background monitors (`core.fsmonitor=false`), and external diff/textconv plugins (`--no-ext-diff`, `--no-textconv`).

**Analogy:** When inspecting a suspicious package, you do not open it using the sender's own scissors (`core.hooksPath`) or read their instructions (`GIT_CONFIG_*`); you wear gloves (`_minimal_git_env`) and inspect inside a sealed tray (`safe_resolve_in_worktree`).

### 2. Why THIS project needs it
- **Security rule (`.agents/rules/02-security-sandbox.md`) & Decision D8:** Ingestion runs **on the host** (outside Docker!), so hostile git hooks, custom diff drivers (`textconv`), or `../` paths must be neutralized before Docker even starts.
- **Course link:** Ch. 3 (attack vectors on host tools & subprocess safeguards).

### 3. The real code (`src/prreview/nodes/ingest.py`, lines 103–205)

```python
103: def validate_sha(sha: str) -> str:
104:     """Validate that a git SHA is a 7..40 character hex string (rejects option injection)."""
105:     if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
106:         raise IngestError(f"Invalid git SHA {sha!r}: expected 7-40 hex characters")
107:     return sha
```
- **Line 105:** `_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")` guarantees no leading `-` and no spaces/shell chars.

```python
110: def safe_resolve_in_worktree(worktree_root: Path, rel_path: str) -> Path:
111:     """Resolve `rel_path` inside `worktree_root` and reject escapes or flag-like names."""
112:     if not rel_path or rel_path.startswith("-"):
113:         raise IngestError(f"Unsafe relative path rejected: {rel_path!r}")
114:     candidate = Path(rel_path)
115:     if candidate.is_absolute() or ".." in candidate.parts:
116:         raise IngestError(f"Path traversal rejected: {rel_path!r}")
117: 
118:     root_resolved = worktree_root.resolve()
119:     joined = worktree_root / candidate
120:     # Check lexical containment without following symlink target first, and resolved when non-symlink.
121:     if not joined.is_symlink():
122:         resolved = joined.resolve()
123:         if not resolved.is_relative_to(root_resolved):
124:             raise IngestError(f"Path escapes worktree: {rel_path!r}")
125:         return resolved
126:     return joined
```
- **Lines 121–126:** Notice why `if not joined.is_symlink()` is checked *before* `.resolve()`: if `joined` IS a symlink pointing to `/etc/passwd`, calling `.resolve()` would follow it outside, whereas returning `joined` lets `_filter_reason` catch `is_symlink()` cleanly and skip it without crashing the whole PR!

```python
129: def _minimal_git_env() -> dict[str, str]:
130:     # Design note: pass a minimal environment so `.env` tokens/secrets never reach git (D8).
131:     return {
132:         "PATH": os.environ.get("PATH", ""),
133:         "GIT_TERMINAL_PROMPT": "0",
134:         "LC_ALL": "C",
135:         "GIT_CONFIG_NOSYSTEM": "1",
136:         "GIT_CONFIG_GLOBAL": "/dev/null",
137:     }
...
148:     cmd = [
149:         "git",
150:         "-c", "core.hooksPath=/dev/null",
151:         "-c", "core.fsmonitor=false",
152:         "-c", "core.quotePath=false",
153:         *args,
154:     ]
```
- **`LC_ALL=C` (line 134):** Forces English git error/status messages regardless of laptop language.
- **`GIT_TERMINAL_PROMPT=0` (line 133):** Prevents `git` from hanging forever waiting for a username/password prompt.
- **`core.hooksPath=/dev/null` & `core.fsmonitor=false`:** Disables repo hooks (like `post-checkout` triggered by `git worktree add`) and filesystem watcher scripts.
- **Lines 179–205 (`_verify_git_repo`, `_resolve_commit`, `_verify_ancestor`):** Confirm `repo_path` is a real git repo (`rev-parse --git-dir`), normalize short 7-char SHAs into full 40-char commit SHAs (`f"{sha}^{{commit}}"` ensures it is a *commit*, not a tree/blob), and confirm `base` is an ancestor of `head`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
python -c '
from prreview.nodes.ingest import validate_sha, IngestError
for bad in ["--output=x", "main", "abc"]:
    try: validate_sha(bad)
    except IngestError as e: print("Blocked:", e)
'
```
Expected behavior: prints three `Blocked: Invalid git SHA ...` messages.

### 5. What would break if we removed it
If a malicious repo defined a `post-checkout` hook or a `.gitattributes` `diff=mytool` filter and we ran plain `git worktree add` + `git diff`: checking out the PR on the host could execute attacker code immediately!

### 6. Honest weaknesses
- `ingest_local` requires `repo_path` to be a trusted *local* repo directory path (`_verify_git_repo` runs `git rev-parse --git-dir` inside `cwd=resolved`), and while `core.hooksPath=/dev/null` blocks hooks, local `.git/config` inside a malicious cloned repo could still contain repo-local config keys unless cloned safely—which is why `scripts/download_datasets.py` clones public repos cleanly and never accepts untrusted raw `.git` tarballs.

---

## 3. Worktree Management (`_repo_slug`, `ensure_worktree`, `cleanup_worktrees`, lines 208–273)

### 1. In plain words + analogy
To inspect both `base` and `head` files (for `tree-sitter`, `radon`, `Semgrep`), we need both versions checked out on disk simultaneously. `ingest.py` places them inside `PRREVIEW_WORKDIR/<slug>/<full_sha>/`, **reuses** an existing worktree if it is still clean and on the exact commit, **recreates** it if dirty, and removes them cleanly via `cleanup_worktrees`.

```
/home/mohamed/prreview-work/
  └── myapp-9a1b2c3d/               <-- _repo_slug(repo_path): safe name + 8-hex path hash
        ├── <40-char base_sha>/     <-- detached worktree for base
        └── <40-char head_sha>/     <-- detached worktree for head
```

**Analogy:** Instead of re-downloading a whole project every time you switch branches, you keep two labelled **library reading desks** (`base` and `head`). If the last reader left scribbles on desk `head` (`git status --porcelain` non-empty), the librarian wipes and re-issues a fresh desk; if the desk is spotless and holds the right book, you reuse it immediately.

### 2. Why THIS project needs it
- **Speed (`docs/SETUP.md`):** Placing worktrees under `PRREVIEW_WORKDIR` on the fast Linux filesystem avoids slow `/mnt/c` I/O and avoids mutating your working copy of the repo.
- **Invariant 3 & D8:** Both `base_dir` and `head_dir` exist at the same time to be mounted read-only into the Docker sandbox.

### 3. The real code (`src/prreview/nodes/ingest.py`, lines 208–272)

```python
208: def _repo_slug(repo_path: Path) -> str:
209:     name = re.sub(r"[^A-Za-z0-9._-]+", "-", repo_path.name).strip("-") or "repo"
210:     short_hash = hashlib.sha256(str(repo_path).encode("utf-8")).hexdigest()[:8]
211:     return f"{name}-{short_hash}"
```
- **Lines 208–211:** Sanitizes the folder name and appends an 8-hex hash of the full path—so two different repos both named `app` never collide in `PRREVIEW_WORKDIR`.

```python
226: def ensure_worktree(repo_path: Path, commit_sha: str, wt_dir: Path, timeout_s: int) -> Path:
227:     """Create or reuse a clean detached git worktree for `commit_sha`."""
228:     if wt_dir.exists():
229:         head_proc = _run_git(["rev-parse", "--verify", "HEAD"], cwd=wt_dir, timeout_s=timeout_s, check=False)
235:         status_proc = _run_git(["status", "--porcelain"], cwd=wt_dir, timeout_s=timeout_s, check=False)
241:         head_ok = head_proc.returncode == 0 and head_proc.stdout.decode("utf-8").strip() == commit_sha
242:         clean_ok = status_proc.returncode == 0 and status_proc.stdout == b""
243:         if head_ok and clean_ok:
244:             return wt_dir
245:         _remove_worktree_dir(repo_path, wt_dir, timeout_s)
...
249:         _run_git(["worktree", "add", "--detach", str(wt_dir), commit_sha], cwd=repo_path, timeout_s=timeout_s)
```
- **Lines 241–244:** Reuses `wt_dir` ONLY if *both* `HEAD == commit_sha` and `git status --porcelain` is empty bytes (`b""`).
- **Line 245:** Otherwise calls `_remove_worktree_dir` (`git worktree remove --force`, fallback `shutil.rmtree`, then `git worktree prune`) and checks out a fresh detached worktree (`--detach`).
- **Lines 261–272 (`cleanup_worktrees`):** Force-removes listed worktrees and runs `git worktree prune` so Git's internal `.git/worktrees/` metadata doesn't accumulate dead entries.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_ingest.py -k worktree
```
Expected behavior: runs `test_ingest_local_worktree_reuse_dirty_recreation_and_cleanup`, proving (1) a dirty `.reuse_marker` file triggers recreation, (2) a clean worktree keeps the exact same directory inode (`st_ino`), and (3) `cleanup_worktrees` deletes both folders.

### 5. What would break if we removed it
- Without reuse checks: reusing a dirty worktree left over from a crash could include leftover temporary files in Semgrep/tree-sitter scans.
- Without `cleanup_worktrees` / `prune`: Git refuses to re-create a worktree path if stale metadata lingers in `.git/worktrees/`.

### 6. Honest weaknesses
- Worktree directories are created with default `umask` permissions (writable by the host user), and Git itself rejects checking out the *exact same commit* into two worktrees unless `--detach` is used—which is fine here because `base` and `head` are normally distinct commits (if `base_sha == head_sha`, `base_wt` and `head_wt` resolve to the exact same `wt_dir` path and `ensure_worktree` cleanly reuses it!).

---

## 4. Diff Parsing, Filtering, Categories & Caps (`ingest.py`, lines 275–452)

### 1. In plain words + analogy
Once Git produces the raw byte streams, four pure helper groups clean them up:
1. **Diff parsers (`_parse_name_status_z`, `_parse_changed_ranges_u0`, `_unquote_git_path`):** turn Git's `R100\0old\0new\0` bytes and `@@ -a,b +c,d @@` headers into structured `(status, path, old_path)` tuples and `[(start, end), ...]` line ranges.
2. **Filters (`_filter_reason`):** drop symlinks, vendor folders (`vendor`, `node_modules`, `.venv`), binary files (containing `\x00` in first 8 KB), files `> 512 KB`, generated files (`_pb2.py` or `"auto-generated"` header), minified files (`.min.js` or any line `> 2000` chars), and unsupported non-Python code extensions (`.js`, `.go`, `.rs`, etc., logging a visible warning per D1).
3. **Classifier (`_classify_kept_file`):** tags each kept file as `"build"`, `"test"`, `"docs"`, `"config"`, or `"source"`.
4. **Caps (`_apply_caps`):** enforces `MAX_CHANGED_FILES = 200` and `MAX_CHANGED_LINES = 10_000` (Invariant 5), keeping the largest-diff files first and recording dropped ones in `skipped_files`.

**Analogy:** This is a **factory sorting conveyor belt**:
1. Unpack labels (`-z` and `-U0`).
2. Toss out hazardous or unreadable packages (`symlink`, `binary`, `vendored`, `generated`, `unsupported language`).
3. Stamp a bin label (`source`, `test`, `docs`, `config`, `build`).
4. If more than 200 boxes arrive, load the heaviest 200 boxes onto the truck (`_apply_caps`) and log the rest on the missed-delivery sheet (`skipped_files`).

### 2. Why THIS project needs it
- **Decision D1:** MVP is Python-only; non-Python code files are skipped with a visible warning (`logger.warning`) and recorded in `skipped_files`.
- **Invariant 5 & Spec §6:** Bounds files (`200`), file size (`512 KB`), and changed lines (`10,000`) so huge PRs never stall the pipeline.

### 3. The real code (`src/prreview/nodes/ingest.py`, lines 286–348, 373–451)

```python
286: def _parse_name_status_z(raw: bytes) -> list[tuple[GitStatus, str, str | None]]:
287:     tokens = [tok.decode("utf-8", errors="surrogateescape") for tok in raw.split(b"\x00") if tok]
288:     entries: list[tuple[GitStatus, str, str | None]] = []
289:     idx = 0
290:     while idx < len(tokens):
291:         raw_status = tokens[idx]
292:         status = _map_git_status(raw_status)
293:         if raw_status[0] in ("R", "C"):
...
296:             old_path = tokens[idx + 1]
297:             new_path = tokens[idx + 2]
298:             entries.append((status, new_path, old_path if status == "R" else None))
299:             idx += 3
300:         else:
...
303:             entries.append((status, tokens[idx + 1], None))
304:             idx += 2
```
- **Lines 293–304:** Notice why a `while` loop with `idx += 3` vs `idx += 2` is necessary! A normal entry (`M`, `A`, `D`) consumes **2** NUL tokens (`status`, `path`), whereas a rename/copy (`R100`, `C100`) consumes **3** NUL tokens (`status`, `old_path`, `new_path`). Also `_map_git_status` maps Git's `"C"` (copy) to `"A"` and `"T"` (type change) to `"M"`.

```python
340:         elif line.startswith("@@ ") and current_path is not None:
341:             match = _HUNK_RE.match(line)
342:             if match:
343:                 new_start = int(match.group(1))
344:                 new_count = int(match.group(2)) if match.group(2) is not None else 1
345:                 if new_count > 0:
346:                     ranges_by_path[current_path].append((new_start, new_start + new_count - 1))
```
- **Lines 343–346:** Pure deletion hunks have `new_count == 0` (`@@ -10,3 +9,0 @@`), so `if new_count > 0` avoids creating invalid reversed intervals like `(9, 8)`. When lines *are* added/modified, `start + count - 1` produces an inclusive 1-based range (e.g. start 10, count 1 -> `(10, 10)`).

```python
373: def _classify_kept_file(rel_path: str) -> FileCategory:
378:     if name in BUILD_FILENAMES:
379:         return "build"
380:     if suffix == ".py":
...
388:         return "test" if is_test else "source"
389:     if name.lower().startswith("requirements") and suffix == ".txt":
390:         return "config"
391:     if suffix in DOCS_EXTENSIONS:
392:         return "docs"
393:     if suffix in CONFIG_EXTENSIONS:
394:         return "config"
395:     return "config"
```
- **Lines 381–388:** Tags `.py` files under `tests/` or `test/`, or named `test_*.py`, `*_test.py`, `conftest.py` as `"test"` (used later in Phase 3 for the `DEBT_untested` heuristic!); all other `.py` files become `"source"`.
- **Lines 426–451 (`_apply_caps`):** Sorts candidates by `(-_changed_line_count(item), item.path)` (biggest changes first, tie-break alphabetically by path), cuts at `MAX_CHANGED_FILES` (`over_file_cap`), then walks down adding lines until `MAX_CHANGED_LINES` (`over_line_cap`), and finally returns the kept items sorted alphabetically by `path` for deterministic `PRContext` output.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_ingest.py
```
Expected behavior: all 10 unit/parametrized tests pass, verifying non-ASCII filenames (`my file é.py`), renames, deletions, symlink/binary/generated/unsupported filtering, and cap tie-breaking (`big.py`, `small_a.py` kept; `small_b.py` skipped with `over_file_cap`).

### 5. What would break if we removed it
- Without `_filter_reason`: analyzing a PR that commits `node_modules/` or a 20 MB compiled `.bin` file would crash tree-sitter or exceed memory/timeouts.
- Without `_apply_caps`: a PR touching 2,000 generated files would blow past Phase 2–4 budgets.

### 6. Honest weaknesses
- **All symlinks skipped:** `_filter_reason` rejects *every* symlink (`return "symlink"`), even harmless symlinks pointing inside the same worktree (stricter than `.agents/rules/02-security-sandbox.md`, which says *"ignore symlinks that leave it"*).
- **Fallback category:** Anything unrecognised at line 395 (for example `Dockerfile` or `.png` if somehow non-binary, like `.svg`) falls into `"config"` because `ChangedFile.category` dropped `"other"`.
- **Languages counted before filtering:** In `ingest_local()` line 525, `language_counts[ext] += 1` runs *before* `_filter_reason`, so `PRContext.languages` includes skipped extensions like `".js"` and keys by extension (`".py"`) rather than `"python"`.
- **Constants vs `.env`:** `MAX_CHANGED_FILES = 200` is a module constant (`ingest.py` line 23) rather than reading `settings.max_files_per_agent`, so changing `MAX_FILES_PER_AGENT` in `.env` does not change ingestion's cap yet.

---

## 5. `ingest_local()` + Complete Worked Example (Diff -> `PRContext`)

### 1. How `ingest_local()` stitches everything together (`ingest.py`, lines 454–565)
1. Loads `Settings` (`tool_timeout_s`, `prreview_workdir`).
2. Runs `_verify_git_repo`, `_resolve_commit` (base & head), `_verify_ancestor`.
3. Ensures `base_dir` and `head_dir` worktrees exist (with `try ... except` cleaning up created worktrees if `cleanup_on_error=True`).
4. Runs both `git diff` commands (`--name-status -M -z` and `-U0 -M`).
5. Loops through sorted diff entries:
   - Uses `inspect_root = base_dir if status == "D" else head_dir` (because a deleted file no longer exists in `head_dir`!).
   - Validates paths via `safe_resolve_in_worktree`.
   - Filters via `_filter_reason` -> `skipped` or `ChangedFile(...)`.
6. Applies `_apply_caps(candidates, skipped)`, sorts `skipped`, and returns `PRContext`.

### 2. Worked Example: From a Git Diff to the Exact `PRContext`

Suppose a tiny repo `/tmp/demo` has:
- `base_sha = "1111111..."` and `head_sha = "2222222..."`
- Diff changes:
  1. `src/app.py` modified on line 3 (`M`)
  2. `src/old.py` renamed to `src/new.py` with line 5 added (`R`)
  3. `vendor/lib.py` added (`A`) -> skipped as `"vendored"`
  4. `logo.bin` added containing `\x00` (`A`) -> skipped as `"binary"`

**Raw Git outputs:**
```text
git diff --name-status -M -z ...
  A\0logo.bin\0M\0src/app.py\0R100\0src/old.py\0src/new.py\0A\0vendor/lib.py\0

git diff -U0 -M ...
  diff --git a/src/app.py b/src/app.py
  --- a/src/app.py
  +++ b/src/app.py
  @@ -3 +3 @@
  -return 1
  +return 42
  diff --git a/src/old.py b/src/new.py
  rename from src/old.py
  rename to src/new.py
  @@ -4,0 +5 @@
  +EXTRA = 1
```

**Exact `PRContext` produced by `ingest_local()`:**
```json
{
  "repo": "/tmp/demo",
  "pr_number": null,
  "base_sha": "1111111...",
  "head_sha": "2222222...",
  "base_dir": "/home/mohamed/prreview-work/demo-a1b2c3d4/1111111...",
  "head_dir": "/home/mohamed/prreview-work/demo-a1b2c3d4/2222222...",
  "changed_files": [
    "src/app.py",
    "src/new.py"
  ],
  "languages": {
    ".bin": 1,
    ".py": 3
  },
  "title": "",
  "description": "",
  "file_details": [
    {
      "path": "src/app.py",
      "old_path": null,
      "status": "M",
      "category": "source",
      "changed_ranges": [[3, 3]]
    },
    {
      "path": "src/new.py",
      "old_path": "src/old.py",
      "status": "R",
      "category": "source",
      "changed_ranges": [[5, 5]]
    }
  ],
  "skipped_files": [
    {"path": "logo.bin", "reason": "binary"},
    {"path": "vendor/lib.py", "reason": "vendored"}
  ]
}
```
Look at every detail reflected in that JSON:
- `changed_files` holds only the kept files (`src/app.py`, `src/new.py`), sorted alphabetically.
- `languages` counted all 4 diffed extensions (`.bin: 1`, `.py: 3`) before filtering.
- `src/new.py` preserves `old_path: "src/old.py"` and `status: "R"` so Phase 2 can map module renames cleanly.
- `vendor/lib.py` and `logo.bin` are safely excluded and transparently reported in `skipped_files`.

---

## Check Questions (Answers at the bottom)

1. Why does `ingest.py` run `git diff` with **both** `-z` and `-c core.quotePath=false`, and why does it use `base...head` (three dots) instead of `base..head`?
2. Look at `ingest_local()` line 519 (`inspect_root = base_dir if status == "D" else head_dir`). Why can't we inspect `head_dir` for every file?
3. What happens during `ensure_worktree()` if a previous crashed run left an untracked temporary file inside the `head` worktree folder?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `-z` separates diff records with NUL (`\x00`) bytes instead of newlines, and `core.quotePath=false` stops Git from turning UTF-8 characters (like `é`) into octal escapes—together guaranteeing filenames with spaces or accents parse accurately. Three dots (`base...head`) diff from the `merge-base` (common ancestor) to `head`, isolating only the PR's changes rather than unrelated edits on `main` (though `_verify_ancestor` already enforces `base` is an ancestor of `head`).
2. A deleted file (`status == "D"`) no longer exists in `head_dir`! Checking `head_dir / rel_path` would see `not is_file()` and wrongly skip it as `"not_a_regular_file"`, so `ingest_local` switches `inspect_root` to `base_dir` for deleted files.
3. `ensure_worktree()` runs `git status --porcelain` inside the existing worktree. Because the untracked file makes stdout non-empty (`clean_ok == False`), it deletes and recreates the worktree via `_remove_worktree_dir()` + `git worktree add --detach` instead of reusing dirty state.

</details>
