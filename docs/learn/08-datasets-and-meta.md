# Part 08 — Datasets (`download_datasets.py`), Project Governance (`AGENTS.md`, `DECISIONS.md`, `.agents/`), and `pytest` Markers

The toy repo (`myapp`) tests clean, small cases. To prove our reviewer scales to real open-source Python codebases without exploding in latency or false positives, we also prepare real PRs from **SWE-bench**. At the same time, our repository keeps strict "governance" files (`AGENTS.md`, `DECISIONS.md`, `.agents/`) and `pytest` markers so neither humans nor AI assistants drift away from the rules.

---

## 1. Real Datasets & `scripts/download_datasets.py` (SWE-bench & `triples.json`)

### 1. In plain words + analogy
**SWE-bench** is a public dataset of real GitHub bug-fix pull requests from popular Python libraries (like `flask`, `requests`, `pytest`, `seaborn`). We do **not** run SWE-bench's unit tests or ask if our reviewer "solves the issue." Instead, `scripts/download_datasets.py` turns each SWE-bench row into a `(repo_dir, base_sha, head_sha)` **triple** by applying the gold text patch on top of `base_commit` and committing it to a local branch `gold/<instance_id>`.

Two files separate **reproducibility** from **heavy raw downloads**:
- **`eval/datasets/swebench_subset.json`** (committed to Git): a small frozen list of **60** selected PR IDs (seed `42`, touching `1–5` `.py` files and `<= 200` lines, balanced round-robin across repos).
- **`data/`** (git-ignored): holds the large downloaded `.jsonl` files, **blobless clones** (`--filter=blob:none`, which download commit history now and fetch file contents on demand), and `data/swe-bench/triples.json` (**17** ready-to-analyse triples across 4 cloned repos: `seaborn`, `flask`, `requests`, `pytest`).

```
Hugging Face (SWE-bench_Lite: 300 rows)
   |  download_datasets.py swebench
   v
data/swe-bench/lite.jsonl  (git-ignored)
   |  select-subset --n 60 --seed 42 --max-files 5 --max-lines 200
   v
eval/datasets/swebench_subset.json  (COMMITTED manifest: 60 IDs)
   |  repos --only ...  (blobless git clones into data/repos/)
   |  make-triples --limit 20
   v
data/swe-bench/triples.json  (17 triples: repo_dir, base_sha, head_sha, branch)
```

**Analogy:** `swebench_subset.json` is the **library call-number catalog** (tiny, shared with everyone in Git), while `data/` is the **stack of heavy textbooks** on your personal desk (too big to photocopy into Git, and easily recreated from the catalog).

### 2. Why THIS project needs it
- **Decision D7 & `docs/EVALUATION.md`:** Synthetic toy repos alone can overfit our own assumptions. Real SWE-bench triples let Phase 5 inject regressions into realistic codebases and let Phase 6 measure **false-positive rates and runtime/module scaling** on unmodified real PRs (Cut #2 kept the 10-triple deterministic check!).
- **Safety:** `make-triples` only applies a text patch (`git apply`) and commits it—it **never** imports, installs, or runs tests from those repositories.

### 3. The real code (`scripts/download_datasets.py`, lines 100–126, 146–150, 164–201)

```python
100: def cmd_select_subset(args) -> None:
101:     rows = load_swe(args.variant)
102:     rng = random.Random(args.seed)
103:     by_repo: dict[str, list[dict]] = defaultdict(list)
104:     for r in rows:
105:         st = patch_stats(r["patch"])
106:         py_only = st["files"] and all(p.endswith(".py") for p in st["files"])
107:         if py_only and 1 <= st["n_files"] <= args.max_files and (st["added"] + st["removed"]) <= args.max_lines:
...
117:     repos = sorted(by_repo)
118:     while len(chosen) < args.n and any(by_repo[r] for r in repos):   # round-robin => balanced across repos
```
- **Lines 106–107:** Keeps only pure-Python PRs (`1–5` files, `<= 200` added+removed lines) matching our MVP scope (D1 & bounded CPU time).
- **Lines 117–121:** Picks **round-robin** (`1` from repo A, `1` from repo B, ...) with fixed `seed=42` so huge repos like Django do not crowd out Flask or Requests.

```python
146:         cmd = ["git", "clone", "--no-checkout", url, str(d)]
147:         if not args.full:
148:             cmd.insert(2, "--filter=blob:none")     # blobless: full history, blobs fetched on demand
```
- **Line 146–148:** `--no-checkout` + `--filter=blob:none` makes cloning `flask`, `requests`, `pytest`, and `seaborn` fast and light on disk while preserving full commit history.

```python
183:         try:
184:             run(["git", "worktree", "add", "-b", branch, str(wt), inst["base_commit"]], cwd=d)
185:             run(["git", "apply", "--whitespace=nowarn", str(patch_file.resolve())], cwd=wt)   # only applies a text patch
186:             run(["git", "add", "-A"], cwd=wt)
187:             run(["git", "-c", "user.name=prreview", "-c", "user.email=prreview@example.invalid",
188:                  "commit", "-q", "-m", f"gold patch for {iid}"], cwd=wt)
189:             head = run(["git", "rev-parse", "HEAD"], cwd=wt).strip()
190:             triples[iid] = {"repo": inst["repo"], "repo_dir": str(d.relative_to(ROOT)),
191:                             "base_sha": inst["base_commit"], "head_sha": head, "branch": branch}
```
- **Lines 184–191:** Checks out `base_commit` into a temporary worktree, applies the gold patch as plain text, commits it on `gold/<instance_id>`, records `(repo_dir, base_sha, head_sha)` in `triples.json`, and removes the temporary worktree in `finally:`.
- *(Note: `cmd_codereviewer` in lines 248–276 downloads optional Zenodo hunk-level human comments with MD5 verification; skipped in our 2-week plan per `docs/DATASETS.md`.)*

### 4. Try it (read-only!)
```bash
python3 scripts/download_datasets.py check
python3 -c 'import json; s=json.load(open("eval/datasets/swebench_subset.json")); t=json.load(open("data/swe-bench/triples.json")); print("subset:", len(s["instances"]), "triples:", len(t))'
```
Observed output:
```text
OK  data/swe-bench/lite.jsonl
--  data/swe-bench/verified.jsonl (optional)
OK  eval/datasets/swebench_subset.json (commit this)
OK  data/repos/ (cloned repos)
OK  data/swe-bench/triples.json
--  data/codereviewer/raw/
subset: 60 triples: 17
```

### 5. What would break if we removed it
- Without `eval/datasets/swebench_subset.json`: anyone re-running evaluation could sample a different 60 PRs, making before/after benchmark numbers incomparable.
- Without `triples.json`: running `prreview ingest` on SWE-bench would fail because SWE-bench stores raw `.patch` text, not a committed Git `head_sha`!

### 6. Honest weaknesses
- `cmd_make_triples` deletes each temporary worktree `wt` in `finally:`, yet leaves the `.patch` files (`data/swe-bench/_tmp_worktrees/*.patch`) behind on disk (17 files currently sit there).
- Notice `run()` in `scripts/download_datasets.py` does not pass `-c core.hooksPath=/dev/null` during `git worktree add` (unlike `src/prreview/nodes/ingest.py`), relying instead on cloning well-known public repos (`flask`, `requests`, `pytest`, `seaborn`).
- Because `repos` used `--filter=blob:none`, checking out a brand-new SWE-bench worktree inside `ingest_local()` requires internet access once to fetch missing file blobs (`ingest.py` line 256 explicitly warns about this!).
- `scripts/` is excluded from `ruff` in `pyproject.toml` line 48 (`extend-exclude = ["scripts", "docs"]`).

---

## 2. How `AGENTS.md`, `DECISIONS.md`, `.agents/rules/`, and `.agents/workflows/` Steer the Project

### 1. In plain words + analogy
Building a multi-agent system in 2 weeks with an AI coding assistant can easily drift into scope creep or broken security rules if every session starts from a blank chat. Four markdown layers prevent that:
1. **`DECISIONS.md`** — The **constitution**: records frozen architectural choices (`D1`–`D10`), the 7 design invariants, and the Decision Log table tracking *when* and *why* anything changed (such as D8 switching back to an ephemeral Docker sandbox on Dec 5).
2. **`AGENTS.md`** — The **always-on employee handbook**: summarizes the deadline (`2026-12-14`), architecture, commands, and which docs to read first.
3. **`.agents/rules/`** (5 files) — **Non-negotiable guardrails** automatically loaded into every coding session:
   - `01-design-invariants.md`: invariants 1–7, taxonomy, `u -> v` graph direction.
   - `02-security-sandbox.md`: never execute analysed code, Docker hardening flags, `<untrusted>` tags.
   - `03-coding-standards.md`: Python 3.11+, pure functions, determinism, `logging`, commit style.
   - `04-testing-and-evaluation.md`: `FakeLLM`, toy fixtures, DEV/TEST split hygiene, bootstrap CIs.
   - `05-llm-usage.md`: single `call_json` gate, caching, zero-token path, budget guard.
4. **`.agents/workflows/`** (7 files) — **Slash-command checklists** (`/start-session`, `/implement-task`, `/add-tool`, `/make-toy-repo`, `/run-eval`, `/end-session`, `/log-decision`) ensuring consistent habits like writing tests first, updating `docs/PROGRESS.md`, and never changing a frozen decision without approval.

```
DECISIONS.md (D1-D10 + Log) <=== updated ONLY via /log-decision after user approval
       |
       v
AGENTS.md (always-on context, deadline, commands)
   +--> .agents/rules/*.md       (5 automatic rules: invariants, security, style, tests, LLM)
   +--> .agents/workflows/*.md   (7 step-by-step slash recipes: /implement-task, /end-session...)
```

**Analogy:** If an AI coding assistant is a brilliant but fast-moving contractor, `DECISIONS.md` is the **signed building contract**, `.agents/rules/` are the **building safety codes**, and `.agents/workflows/` are the **inspection checklists** required before signing off each room.

### 2. Why THIS project needs it
- **2-week deadline & Master defense:** Keeps deferred features (`AR5`, `AR7`, `AR8`, `MCP`, `GitHub bot`) out of the codebase until the MVP and evaluation pass, and forces every non-obvious code choice to have a clear `"Design note:"` comment referencing `D#` or an invariant so you can defend it.

### 3. The real files (`.agents/workflows/log-decision.md`, lines 1–9; `.agents/workflows/implement-task.md`, lines 4–14)
```markdown
# .agents/workflows/log-decision.md
4: # /log-decision <decision id and proposed change>
5: 1. Explain what would change, why, alternatives, and which parts of the code/docs are affected.
6: 2. WAIT for my explicit approval.
7: 3. After approval: update the relevant section of `DECISIONS.md` and add a row to the Decision log table
8:    (date, decision, change, reason). Update `docs/PROJECT_SPEC.md` and `AGENTS.md` if they mention it.
9: 4. Never change an invariant or a decision without this workflow.
```
Notice how `/implement-task` enforces: restate goal -> check spec vs installed library API -> plan & wait for approval -> tests first -> implement -> `pytest -q` & `ruff` -> check invariants -> update `docs/PROGRESS.md`.

### 4. Try it
Read the Decision Log at the bottom of `DECISIONS.md` to see how scope evolved cleanly over Days 1–4:
```bash
tail -n 12 DECISIONS.md
```
Expected output: shows the markdown table with dates `2026-11-27` through `2026-12-05` documenting every major change (`D8` removed on Dec 2, `D3` finalized on Dec 3, `D8` restored strictly for the analyser sandbox on Dec 5).

### 5. What would break if we removed it
Without `DECISIONS.md` and `.agents/rules/`:
- Each new chat session would forget why we use Ollama instead of OpenAI, accidentally import analysed code, forget `operator.add` or `evidence` validation, or build deferred features (like MCP servers) before Phase 2–6 exist!

### 6. Honest weaknesses
- Rules and docs are **human/agent text**, not Python runtime enforcement—leftover stale sentences can slip in when docs change fast (such as `docs/PROJECT_SPEC.md` line 6 still mentioning `"no Docker"` or `03-coding-standards.md` saying `type(scope): summary` while commits use `type: summary`).

---

## 3. `pytest` Markers (`integration`, `docker`) & Default Test Configuration

### 1. In plain words + analogy
Not all tests are equal:
- **Unit tests** (~80 tests across `test_smoke.py`, `test_schemas.py`, `test_config_budget.py`, `test_llm.py`, `test_trace.py`, `test_ingest.py`, `test_toy_repo.py`, `test_cli.py`, `test_sandbox.py`) run purely in memory/temp dirs in seconds—zero Ollama, zero Docker needed.
- **`@pytest.mark.integration`** (`test_llm.py` line 180): sends a real HTTP request to local Ollama (`qwen2.5-coder:7b` on `localhost:11434`).
- **`@pytest.mark.docker`** (`test_sandbox.py` lines 358, 383, 417, 453): builds the real Docker image and runs live containers to verify isolation, timeouts, and output caps.

Because Ollama on CPU and `docker build` are slow (or might be stopped during coding), `pyproject.toml` configures `pytest` to **skip both markers by default**.

**Analogy:** Unit tests are **daily tire-pressure and brake-light checks** (takes 3 seconds in the garage). `integration` and `docker` tests are **highway road tests**—you skip them when checking paint, and run them explicitly (`pytest -m docker`) before the big trip!

### 2. Why THIS project needs it
- **Fast edit-test loop:** Running `pytest` dozens of times per day stays under a few seconds instead of blocking on a 7B CPU model or Docker daemon.
- **No false warnings (`markers = [...]`):** Registering `integration` and `docker` in `pyproject.toml` stops `pytest` from emitting `PytestUnknownMarkWarning`.

### 3. The real code (`pyproject.toml`, lines 37–43; `tests/test_llm.py`, lines 180–188)

```toml
# pyproject.toml
37: [tool.pytest.ini_options]
38: testpaths = ["tests"]
39: addopts = "-q -m 'not integration and not docker'"
40: markers = [
41:   "integration: tests that require a running local Ollama instance",
42:   "docker: tests that require a working Docker daemon",
43: ]
```
- **Line 38:** Only scans `tests/` (never `scripts/` or `data/`).
- **Line 39 (`addopts`):** Automatically passes `-q` (quiet) and `-m 'not integration and not docker'` whenever you run bare `pytest`.
- **Running marked tests explicitly:** Passing `-m docker` or `-m integration` on the command line **overrides** the `-m` in `addopts`!

```python
# tests/test_llm.py
180: @pytest.mark.integration
181: def test_ollama_integration_smoke() -> None:
182:     settings = load_settings()
183:     try:
184:         probe = httpx.get(f"{settings.llm_base_url.rstrip('/')}/api/tags", timeout=1.5)
185:     except httpx.RequestError as exc:
186:         pytest.skip(f"Ollama not reachable at {settings.llm_base_url}: {exc}")
```
Notice how even when you *do* run `pytest -m integration` (or `-m docker` in `test_sandbox.py` line 363), each test first probes Ollama/Docker and calls `pytest.skip(...)` cleanly instead of crashing if the service isn't started yet.

### 4. Try it
See which tests would run by default vs with `-m docker` without actually executing any test (`--collect-only`):
```bash
source ~/.venvs/prreview/bin/activate
pytest --collect-only
pytest --collect-only -m docker
```
Expected behavior: `--collect-only` shows the ~80 unit tests selected and the 1 `integration` + 4 `docker` tests deselected; `--collect-only -m docker` shows the 4 Docker tests (`test_docker_ensure_image_reuses_without_rebuild`, `test_docker_selftest_passes_all_isolation_checks`, `test_docker_forced_timeout_raises_and_leaves_no_container`, `test_docker_output_cap_kill_leaves_no_container`) selected.

### 5. What would break if we removed it
Without `addopts = "-q -m 'not integration and not docker'"`:
- Every `pytest` run while editing schemas or ingestion would wait on Docker builds and Ollama probes—slowing down every task and failing if Docker isn't open.

### 6. Honest weaknesses
- Because `pytest` skips `docker` and `integration` silently via `addopts`, a developer can forget to run `pytest -m docker` and `pytest -m integration` after changing `sandbox.py` or `llm.py`—that is why `docs/ROADMAP.md` puts `prreview sandbox selftest` and warm Ollama checks explicitly on the Phase 7 demo checklist!

---

## Check Questions (Answers at the bottom)

1. Why is `eval/datasets/swebench_subset.json` committed to Git while `data/` (including `triples.json` and `data/repos/`) is git-ignored?
2. What does `--filter=blob:none` do when `download_datasets.py repos` clones a GitHub repository, and what side effect does it have later during `ingest_local()`?
3. If `pyproject.toml` sets `addopts = "-q -m 'not integration and not docker'"`, how do you run the 4 live Docker isolation tests in `tests/test_sandbox.py`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `swebench_subset.json` is a tiny frozen manifest (60 instance IDs selected with seed 42) that guarantees anyone can reproduce the exact same evaluation sample. `data/` holds large raw `.jsonl` downloads and cloned Git repositories (hundreds of MB to GB), which do not belong in Git and can always be regenerated from the manifest.
2. `--filter=blob:none` creates a **blobless clone**: Git downloads the commit and tree history immediately, and fetches actual file contents (blobs) on demand only when checked out. Because of that, checking out a brand-new commit worktree in `ingest_local()` requires internet access the first time those blobs are fetched.
3. Run `pytest -m docker` (passing `-m docker` on the CLI overrides the `-m` filter in `addopts`).

</details>
