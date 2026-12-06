# Part 01 — Tooling, Packaging, Environment, and Git Workflow

Before writing a single agent, a Python project needs a clean "workshop": a file that declares its libraries, an isolated Python environment, secret management, automated quality checkers, and disciplined version control. This part explains every tool surrounding `src/prreview/`.

---

## 1. `pyproject.toml` (Every Section)

### 1. In plain words + analogy
`pyproject.toml` is the single standard configuration file (written in **TOML**, a human-readable key-value format) that describes a Python project. It tells tools how to install the package, which third-party libraries it needs, what terminal commands it creates, and how tests and linters behave.

**Analogy:** It is the **birth certificate and instruction manual** inside a furniture box: it lists the product name, the required screws, which tools you need to assemble it, and the safety rules.

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** Python 3.11+ with `src` layout, `ruff`, and `pytest`.
- **Reproducibility & Scope (D1, D2, D8):** Pins minimum library versions (`pydantic`, `langgraph`, `tree-sitter`, `networkx`, `httpx`) and separates optional tools like `semgrep` (`security` extra) and Hugging Face `datasets` (`data` extra) so you only install what you need.
- **Course link:** Supports **Ch. 1 & Ch. 3** hygiene—reproducible builds and clear separation between core orchestrator tools and heavy extras.

### 3. The real code (`pyproject.toml`, lines 1–51)

```toml
 1: [build-system]
 2: requires = ["setuptools>=68"]
 3: build-backend = "setuptools.build_meta"
 4:
 5: [project]
 6: name = "prreview"
 7: version = "0.1.0"
 8: description = "Multi-agent PR review and architectural regression detection"
 9: requires-python = ">=3.11"
10: # Lower bounds only. After `pip install -e ".[dev]"`, run `pip freeze > requirements.lock` and keep it committed.
11: dependencies = [
12:   "pydantic>=2.6",
13:   "networkx>=3.2",
14:   "tree-sitter>=0.22",
15:   "tree-sitter-python>=0.21",
16:   "lizard>=1.17",
17:   "radon>=6.0",
18:   "pyyaml>=6.0",
19:   "httpx>=0.27",
20:   "typer>=0.12",
21:   "python-dotenv>=1.0",
22:   "packaging>=23.0",
23:   "langgraph>=0.2",
24: ]
```

- **Lines 1–3 (`[build-system]`):** Tells `pip` which tool builds this package (`setuptools`, version 68 or newer).
- **Lines 5–9 (`[project]`):** Declares the package name (`prreview`), version (`0.1.0`), short description, and minimum Python version (`3.11` or newer).
- **Lines 11–24 (`dependencies`):** Core libraries installed automatically whenever anyone installs `prreview`:
  - `pydantic` (data contracts), `networkx` (dependency graphs), `tree-sitter` + `tree-sitter-python` (parsing Python without executing it), `lizard` + `radon` (complexity metrics), `pyyaml` (`architecture.yaml`), `httpx` (HTTP calls to Ollama), `typer` (CLI), `python-dotenv` (`.env` files), `packaging` (version checks), `langgraph` (workflow graph).

```toml
26: [project.optional-dependencies]
27: dev = ["pytest>=8.0", "ruff>=0.5", "mypy>=1.8", "import-linter>=2.0"]
28: security = ["semgrep"]            # runs inside the Linux analyser container (SANDBOX_MODE=docker) or WSL2 (none)
29: data = ["datasets>=2.19", "huggingface_hub>=0.23"]
30:
31: [project.scripts]
32: prreview = "prreview.cli:app"
33:
34: [tool.setuptools.packages.find]
35: where = ["src"]
```

- **Lines 26–29 (`[project.optional-dependencies]`):** Optional "extras" you request with brackets, like `pip install -e ".[dev,data,security]"`:
  - `dev`: test, lint, type-check, and independent architecture oracle (`import-linter`).
  - `security`: `semgrep` static security scanner.
  - `data`: Hugging Face libraries used only by `scripts/download_datasets.py`.
- **Lines 31–32 (`[project.scripts]`):** Creates a real terminal command named `prreview` that runs the `app` object inside `src/prreview/cli.py`.
- **Lines 34–35 (`[tool.setuptools.packages.find]`):** Tells `setuptools` that Python packages live inside `src/` (the **`src` layout**), not directly in the repo root.

```toml
37: [tool.pytest.ini_options]
38: testpaths = ["tests"]
39: addopts = "-q -m 'not integration and not docker'"
40: markers = [
41:   "integration: tests that require a running local Ollama instance",
42:   "docker: tests that require a working Docker daemon",
43: ]
44:
45: [tool.ruff]
46: line-length = 110
47: target-version = "py311"
48: extend-exclude = ["scripts", "docs"]
49:
50: [tool.ruff.lint]
51: select = ["E", "F", "I", "B", "UP"]
```

- **Lines 37–43 (`[tool.pytest.ini_options]`):** Default settings for `pytest`: look only in `tests/`, run quietly (`-q`), skip tests marked `integration` (needs Ollama) or `docker` (needs Docker daemon) unless asked, and register both custom markers so `pytest` does not warn about unknown markers.
- **Lines 45–51 (`[tool.ruff]` & `[tool.ruff.lint]`):** Configures `ruff`: lines max 110 chars, Python 3.11 syntax, skip `scripts/` and `docs/`, and enable 5 rule groups: `E` (style errors), `F` (unused imports/undefined names), `I` (import sorting), `B` (common bug patterns), `UP` (modern Python syntax upgrades).

### 4. Try it
```bash
python3 -c 'import tomllib; print(list(tomllib.load(open("pyproject.toml","rb")).keys()))'
```
Expected output: `['build-system', 'project', 'tool']` (shows Python's built-in TOML reader parsing the file cleanly).

### 5. What would break if we removed it
Without `pyproject.toml`: `pip install -e .` would fail, the `prreview` command would not exist, `from prreview.schemas import Finding` would raise `ModuleNotFoundError`, and every developer would have to pass long flags manually to `pytest` and `ruff`.

### 6. Honest weaknesses
- Dependency constraints are loose lower bounds (`>=`), not upper bounds—so a fresh `pip install` months later could pull a breaking major version (that is why `requirements.lock` exists).
- `mypy` has no `[tool.mypy]` section here, so it runs with default settings rather than project-pinned strictness.

---

## 2. Virtual Environment (`~/.venvs/prreview`)

### 1. In plain words + analogy
A **virtual environment** (**venv**) is a self-contained folder holding its own `python` executable and its own installed libraries, completely isolated from the operating system's global Python.

**Analogy:** Instead of throwing all your kitchen spices and lab chemicals into one shared drawer, you keep a separate sealed toolbox just for this project.

### 2. Why THIS project needs it
- Linux (`apt`) uses system Python for OS tools; installing packages globally can break Ubuntu or conflict with other Master projects.
- Putting the venv at `~/.venvs/prreview` (in your Linux home, **outside** the repo folder) avoids accidentally committing gigabytes of libraries, keeps `git status` fast, and avoids mixing Windows vs Linux binaries (`docs/SETUP.md` §2).

### 3. The real config (`.gitignore`, lines 1–5; `AGENTS.md`, lines 66–67)
```gitignore
 1: # secrets and environments
 2: .env
 3: .venv/
 4: venv/
```
Even though our venv lives outside the project (`~/.venvs/prreview`), `.gitignore` lines 3–4 still guard against anyone creating `.venv/` or `venv/` inside the repo.

```
System Python (/usr/bin/python3)       Isolated Venv (~/.venvs/prreview)
  - OS packages only                     - python 3.11+
  - Untouched by pip                     - prreview (editable)
                                         - pytest, ruff, mypy, langgraph...
```

### 4. Try it
Activate the venv and verify which `python` and `prreview` binaries are active:
```bash
source ~/.venvs/prreview/bin/activate
which python && which prreview
```
Expected output: paths inside `/home/mohamed/.venvs/prreview/bin/python` and `/home/mohamed/.venvs/prreview/bin/prreview` (not `/usr/bin/python`).

### 5. What would break if we removed it
Installing `langgraph`, `semgrep`, and `datasets` into global system Python either fails with PEP 668 (`externally-managed-environment`) on modern Ubuntu or mixes incompatible library versions across different projects.

### 6. Honest weaknesses
- If you forget `source ~/.venvs/prreview/bin/activate` in a new terminal, `prreview` says "command not found" and `python` runs system Python without your libraries.

---

## 3. Editable Install (`pip install -e`)

### 1. In plain words + analogy
Normally, `pip install` *copies* a library into the venv's `site-packages` folder. An **editable install** (`pip install -e ".[dev,data,security]"`) instead puts a lightweight link in `site-packages` pointing straight back to your live `src/` folder—so every time you edit a file in `src/prreview/`, Python sees the change immediately without reinstalling.

**Analogy:** Instead of photocopying a textbook every time you write a margin note, you put a **bookmark** that points directly to the live notebook on your desk.

### 2. Why THIS project needs it
- You edit `src/prreview/` dozens of times a day while running `pytest` and `prreview ...`.
- Because we use the **`src` layout** (`src/prreview/` instead of `prreview/` at the root), `python` will NOT import `prreview` accidentally from the repo root—it forces you to install the package properly, which catches broken imports before packaging or Docker builds.

### 3. The real code (`pyproject.toml`, lines 31–35)
```toml
31: [project.scripts]
32: prreview = "prreview.cli:app"
33:
34: [tool.setuptools.packages.find]
35: where = ["src"]
```
When you run `pip install -e ".[dev,data,security]"`:
1. `setuptools` reads lines 34–35 and creates `src/prreview.egg-info/` (already ignored by `.gitignore` line 9: `*.egg-info/`).
2. `pip` installs a small launcher script `~/.venvs/prreview/bin/prreview` that calls `prreview.cli:app` (lines 31–32).
3. `pip` links `~/.venvs/prreview/lib/python.../site-packages` to `/home/mohamed/pr-review-orchestrator/src`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pip show prreview
```
Expected output: metadata showing `Name: prreview`, `Version: 0.1.0`, and an `Editable project location:` pointing to `/home/mohamed/pr-review-orchestrator`.

### 5. What would break if we removed it
If you ran a normal non-editable `pip install .`, editing `src/prreview/cli.py` would have zero effect when you run `prreview` or `pytest`—Python would keep running the stale copy hidden inside `site-packages`!

### 6. Honest weaknesses
- Editable installs rely on `.egg-info` / `.pth` hooks on your machine; inside the Docker sandbox (`docker/Dockerfile.sandbox`), we do NOT editable-install—instead we copy `src/` into `/app/src` and set `PYTHONPATH=/app/src`.

---

## 4. `requirements.lock` vs `pyproject.toml`

### 1. In plain words + analogy
`pyproject.toml` lists **what you directly want** with flexible minimum versions (`pydantic>=2.6`). `requirements.lock` (generated by `pip freeze > requirements.lock`) records **every single installed package**—including indirect sub-dependencies—with exact `==` versions so anyone can rebuild the identical environment later.

**Analogy:** `pyproject.toml` is a **shopping list** ("fresh tomatoes, pasta"); `requirements.lock` is the **supermarket receipt** ("Roma tomatoes 500g brand X, Barilla #5 1kg") proving the exact ingredients used on defense day.

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`) & Spec §15 ("tool version drift"):** `tree-sitter`, `langgraph`, `semgrep`, and `pydantic` APIs change frequently. Pinning exact versions prevents mysterious breakage before the deadline and guarantees reproducible evaluation runs (D7).
- `docker/requirements.sandbox.txt` was directly extracted from `requirements.lock` (Phase 1.5).

### 3. The real code (`requirements.lock`, lines 78–84, 110–115)
```text
 78: protobuf==7.36.2
 79: -e git+ssh://git@github.com/mohamedassab1-etu-lgtm/pr-review-orchestrator.git@6bcced5e99dde1bd3ff3a5c92ce410e034876837#egg=prreview
 80: pyarrow==26.0.1
 81: pycparser==3.12
 82: pydantic==2.14.4
 83: pydantic-settings==2.16.3
 84: pydantic_core==2.50.5
...
110: tomli==2.4.1
111: tree-sitter==0.27.0
112: tree-sitter-python==0.25.0
113: truststore==0.10.5
114: typer==0.29.3
115: typing-inspection==0.4.5
```
Compare this to `pyproject.toml`:
- `pyproject.toml` only says `pydantic>=2.6` and `tree-sitter>=0.22` (17 direct packages across base + extras).
- `requirements.lock` freezes all **125** packages actually resolved in the venv (`pydantic==2.14.4`, `tree-sitter==0.27.0`, `langgraph==1.2.25`, `semgrep==1.188.0`, etc.).

### 4. Try it
```bash
wc -l requirements.lock && grep -E "^(pydantic|langgraph|tree-sitter|semgrep)==" requirements.lock
```
Expected output:
```text
125 requirements.lock
langgraph==1.2.25
pydantic==2.14.4
semgrep==1.188.0
tree-sitter==0.27.0
```
*(You can run `wc -l` and `grep` safely without activating the venv.)*

### 5. What would break if we removed it
If a grader clones your repo on another laptop and runs `pip install -e ".[dev]"`, `pip` could install `tree-sitter 0.28` or `langgraph 2.0` with a changed API, breaking your code or changing evaluation scores during live grading.

### 6. Honest weaknesses
- Look closely at `requirements.lock` line 79: `pip freeze` emitted `-e git+ssh://git@github.com/.../pr-review-orchestrator.git@6bcced5...#egg=prreview` (pointing to an older commit `6bcced5` via SSH). A reviewer running `pip install -r requirements.lock` without SSH access to that repo—or wanting local `HEAD`—would hit an error on line 79 unless they strip that line or run `pip install -e .` locally.
- Also, `requirements.lock` was generated on Dec 3 (`docs/PROGRESS.md`), while `pyproject.toml` was updated slightly on Dec 5 when Docker was added (no new Python deps were added on the host, so versions still match).

---

## 5. `.env` vs `.env.example` vs `.gitignore`

### 1. In plain words + analogy
- `.env` holds your **machine-specific settings and secrets** (paths, model choice, API keys). It lives only on your disk.
- `.env.example` is a **safe, public template** committed to Git showing which variable names exist, with harmless defaults or blank placeholders.
- `.gitignore` tells Git which files and folders it must **never** track or upload (`.env`, datasets, caches, build artifacts).

**Analogy:** `.env.example` is a **blank hotel check-in form** printed for everyone; `.env` is your **filled-in form** with your passport number; `.gitignore` is the **shredder rule** saying "never photocopy filled-in forms into the public archive."

### 2. Why THIS project needs it
- **Security rule (`.agents/rules/02-security-sandbox.md`):** *"Secrets only in `.env` (git-ignored). Provide `.env.example` with placeholders. Never print, log or commit keys."*
- **Decision D3 & D8:** Different machines have different paths (`PRREVIEW_WORKDIR=/home/mohamed/prreview-work`), and any future `GITHUB_TOKEN` must never leak to GitHub.

### 3. The real code (`.env.example`, lines 1–33; `.gitignore`, lines 1–21)

```ini
# .env.example
 1: # .env.example — copy to .env (cp .env.example .env). NEVER commit .env.
 2: # config.py must read exactly these variable names (python-dotenv).
...
 8: LLM_MODEL_SMALL=qwen2.5-coder:7b
 9: LLM_MODEL_LARGE=qwen2.5-coder:7b
...
24: PRREVIEW_WORKDIR=/home/mohamed/prreview-work
25: TRACE_DIR=reports/traces
26:
27: # --- Analyser sandbox (decision D8) ---
28: SANDBOX_MODE=docker
29: SANDBOX_IMAGE=prreview-sandbox:latest
30: SANDBOX_TIMEOUT_S=180
31:
32: # --- GitHub (optional, stretch only; leave empty) ---
33: GITHUB_TOKEN=
```
Notice how every variable matches a field in `Settings` (`src/prreview/config.py`), and `GITHUB_TOKEN=` is blank.

```gitignore
# .gitignore
 1: # secrets and environments
 2: .env
 3: .venv/
 4: venv/
...
14: # project data and generated output (never commit raw datasets or cloned repos)
15: data/*
16: !data/.gitkeep
17: reports/
18: .cache/
19: trace*.jsonl
```
- **Line 2:** Guarantees `git add .` can never stage `.env`.
- **Lines 15–16:** Ignores everything inside `data/` (hundreds of MB of cloned repos), *except* `!data/.gitkeep` so the empty directory exists after `git clone`.
- **Lines 17–19:** Ignores generated reports, LLM disk caches, and JSONL traces.

### 4. Try it
```bash
git check-ignore -v .env data/repos .cache/llm
```
Expected output:
```text
.gitignore:2:.env	.env
.gitignore:15:data/*	data/repos
.gitignore:18:.cache/	.cache/llm
```
*(This proves Git actively ignores `.env`, `data/repos`, and `.cache/llm` and explains which exact `.gitignore` line triggered each rule.)*

### 5. What would break if we removed it
If `.env` were missing from `.gitignore`, a single `git add . && git push` would publish your `GITHUB_TOKEN` (and your personal filesystem paths) to GitHub permanently in commit history. If `.env.example` did not exist, nobody cloning the repo would know which variables `config.py` expects.

### 6. Honest weaknesses
- `.gitignore` only stops *untracked* files from being added. If someone ever force-added `.env` (`git add -f .env`), `.gitignore` alone would not remove it—you would have to rewrite Git history.
- Notice `.env` has file permissions `-rwxr-xr-x` (world-readable mode `755`) in the workspace, likely inherited from Windows/WSL filesystem permissions; on a multi-user machine, `chmod 600 .env` is safer once a real token is added.

---

## 6. `pytest`, `ruff`, and `mypy` — What Each One Checks

### 1. In plain words + analogy
These three tools form a **three-stage quality gate** run before every commit:
1. **`ruff`** is a super-fast **linter and formatter**: it checks code style, unused imports, formatting, and common Python traps *without* running your code.
2. **`mypy`** is a **static type checker**: it reads all your type annotations (`str`, `int | None`, `Path`) and checks that functions are not passed the wrong type (for example, passing a `str` where a `Path` is expected)—again *without* running your code.
3. **`pytest`** is the **test runner**: it actually *executes* your test functions in `tests/` and checks that every `assert` passes.

**Analogy:** Imagine building a car:
- **`ruff`** checks that the paint is neat and no loose bolts are lying on the floor (style & cleanliness).
- **`mypy`** checks the blueprints before assembly to ensure a round tire isn't drawn for a square axle (type safety).
- **`pytest`** puts the engine on a test bench and turns the key to prove it actually runs (behavior).

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`) & Testing rule (`04-testing-and-evaluation.md`):** *"A task is not done until `pytest -q` and `ruff check .` pass."* Type hints are required everywhere so Pydantic contracts and LangGraph node signatures match cleanly.
- **Speed on a 2-week deadline:** Because `pyproject.toml` excludes `integration` (Ollama) and `docker` tests by default, the unit test suite runs in seconds on CPU without waiting for an LLM or Docker.

```
Code edit in src/prreview/
   |
   +--> ruff check .   (style, unused imports, sorting, bug patterns)
   +--> mypy src tests (type hints match across callers & schemas)
   +--> pytest -q      (runs fast unit tests; skips integration & docker by default)
```

### 3. The real code (`pyproject.toml`, lines 37–51; `tests/test_smoke.py`, lines 9–18)
`pyproject.toml` configures `pytest` and `ruff` (already explained in Section 1), and here is our simplest test in `tests/test_smoke.py`:
```python
 9: def test_package_version() -> None:
10:     assert prreview.__version__ == "0.1.0"
11:
12:
13: def test_cli_help() -> None:
14:     runner = CliRunner()
15:     result = runner.invoke(app, ["--help"])
16:     assert result.exit_code == 0
17:     assert "prreview" in result.output.lower()
18:     assert "architectural regression" in result.output.lower()
```
- **Lines 9–10:** Any function starting with `test_` inside `tests/test_*.py` is automatically discovered by `pytest`. Notice `-> None` satisfies `mypy`!
- **Lines 13–18:** Invokes the CLI in memory with `--help` and asserts exit code `0` and expected help text.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
ruff check .
mypy src tests
pytest tests/test_smoke.py
```
Expected output:
- `ruff check .` prints `All checks passed!` (exit code 0).
- `mypy src tests` prints `Success: no issues found in ... source files` (exit code 0).
- `pytest tests/test_smoke.py` prints `2 passed` in under 1 second.

### 5. What would break if we removed it
- Without `ruff`: unused imports, inconsistent formatting, and subtle bugs like mutable default arguments (`B006`) silently creep in.
- Without `mypy`: changing a field in `PRContext` (say `base_dir: Path` vs `str`) breaks 5 files at runtime instead of failing instantly before running anything.
- Without `pytest`: refactoring `ingest.py` or `sandbox.py` could silently break security checks (like path traversal) without anyone noticing until the live demo!

### 6. Honest weaknesses
- Neither `ruff` nor `mypy` guarantees logical correctness—a function with valid types and clean style can still compute the wrong answer (`pytest` catches that).
- Running `pytest -q` alone skips `@pytest.mark.integration` and `@pytest.mark.docker`, so you must remember to run `-m docker` before the live demo (`docs/ROADMAP.md` Phase 7 checklist).
- Note on `pyproject.toml` line 48: `extend-exclude = ["scripts", "docs"]` means `ruff` does NOT lint `scripts/download_datasets.py` or `scripts/make_toy_repo.py`, and `mypy` uses default non-strict settings because `[tool.mypy]` is not configured.

---

## 7. Git Basics We Used & Why We Commit in Small Steps

### 1. In plain words + analogy
**Git** tracks snapshots of your repository over time. Here are the 4 daily commands we use:
- `git status`: shows which files are modified, staged (ready to commit), or untracked.
- `git diff`: shows the exact line-by-line edits you made since the last commit.
- `git commit -m "..."`: saves a permanent snapshot of staged changes with a short message explaining *why*.
- `git push`: uploads your local commits to the remote backup on GitHub (`origin/main`).

**Analogy:** Writing code without small commits is like climbing a mountain without placing safety anchors—if you slip on step 6, you fall all the way back to the bottom instead of back to step 5.

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** Requires small commits with descriptive prefixes (`feat`, `fix`, `test`, `docs`, `refactor`, `chore`).
- **Two-week schedule & AI-assisted coding (`AGENTS.md`):** We build one layer at a time (Skeleton -> Schemas -> Infrastructure -> Ingestion -> Toy Repo -> CLI -> Sandbox), running `pytest` + `ruff` + `mypy` at every step. If an edit breaks something, `git diff` or `git revert` isolates the exact 1-step change.

### 3. The real history (`git log --oneline -n 13`)
Look at the actual commit history of this repository:
```text
b5c7598 (HEAD -> main, origin/main) feat: Docker analyser sandbox (ephemeral container, selftest, cleanup); D8 revised
56b9028 docs: professor answers, LangGraph confirmed, deadline 2026-12-14, Verifier in MVP
e6ff012 feat: prreview ingest CLI, toy repo script, Phase 1 closed
621f6f8 test: deterministic toy repo generator with 13 labelled branches
4364223 feat: local-mode ingestion with worktrees, filtering and safeguards
d0841ec docs: log final D3 decision (local Ollama)
0b997fe feat: config, budget guard, LLM wrapper with cache/retry, JSONL tracing
a4bb1c1 feat: pydantic contracts (schemas.py) with deterministic finding ids and tests
df3d0fb feat: package skeleton, smoke test and ruff config
5c7cf27 docs: align rules and spec with 2-week, no-Docker plan; add PRContext ingestion fields
6bcced5 data: freeze SWE-bench subset manifest
405f8ca chore: bootstrap workspace (rules, workflows, specs, dataset script)
841c652 chore: bootstrap workspace (rules, workflows, specs, dataset script)
```
Notice how **every single Phase 1 step from `FIRST_PROMPT.md`** maps cleanly 1-to-1 to its own commit (`df3d0fb` -> `a4bb1c1` -> `0b997fe` -> `4364223` -> `621f6f8` -> `e6ff012`), followed by `b5c7598` for Phase 1.5!

> **Docs vs Code discrepancy note:** `.agents/rules/03-coding-standards.md` specifies `type(scope): summary` (with parentheses, e.g. `feat(ingest): ...`), whereas the actual commits use `type: summary` without a scope (e.g. `feat: ...`, `docs: ...`, `test: ...`). Both are clean conventional prefixes; just be aware of that slight mismatch if asked.

### 4. Try it
```bash
git log --oneline -n 6
git show --stat b5c7598
```
Expected output (verified on this repo):
- `git log` prints the 6 most recent commits starting with `b5c7598` (`feat: Docker analyser sandbox...`).
- `git show --stat b5c7598` lists the 18 files touched in Phase 1.5 (`1587 insertions(+), 99 deletions(-)`), showing cleanly how Phase 1.5 was isolated in one focused commit.

### 5. What would break if we removed it
If all of Phase 1 and Phase 1.5 had been dumped into one giant commit (or never committed until Dec 14):
- Finding which change broke `ingest_local()` would mean reading 3,000 lines of diff instead of 1 focused commit.
- Worse, in our own project (`ingest.py`), `git` IS the input format we analyze (`base_sha` vs `head_sha`)—having clean commit history lets you demo `prreview` on your own repo too!

### 6. Honest weaknesses
- Two identical bootstrap commits appear at the start (`841c652` and `405f8ca` have the same message)—that often happens when re-initializing or resolving an early push.
- Commit `b5c7598` touched 18 files at once because updating docs/decisions for D8 was bundled with the Phase 1.5 sandbox code; ideally docs/decision updates sit in their own commit like `56b9028` and `d0841ec`.

---

## Check Questions (Answers at the bottom)

1. Why does `pyproject.toml` use `[project.scripts]` with `prreview = "prreview.cli:app"`, and why do we install with `-e`?
2. What is the difference between `pyproject.toml` and `requirements.lock`, and what happens if you ignore `.env` in `.gitignore` *after* it was already committed?
3. Look at `pyproject.toml` line 39 (`addopts = "-q -m 'not integration and not docker'"`). Which tests are skipped by default when you run `pytest`, and why?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `[project.scripts]` tells `pip` to generate the `prreview` terminal command pointing to the Typer `app` inside `src/prreview/cli.py`. Installing with `-e` (editable mode) links `site-packages` directly to `src/` instead of copying files, so edits to `src/prreview/` take effect immediately without re-running `pip install`.
2. `pyproject.toml` declares direct dependencies with flexible lower bounds (`>=`), whereas `requirements.lock` freezes all 125 transitive packages at exact `==` versions for reproducibility. `.gitignore` only ignores *untracked* files; if `.env` was already committed, `.gitignore` will not untrack or hide it—you have to remove it from Git tracking (`git rm --cached .env`) and purge/rotate any leaked secrets.
3. Tests decorated with `@pytest.mark.integration` (live Ollama calls) and `@pytest.mark.docker` (live Docker daemon calls) are skipped by default. That keeps `pytest -q` fast, offline, and runnable in seconds on CPU during everyday coding.

</details>
