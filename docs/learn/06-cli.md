# Part 06 — The Command-Line Interface (`cli.py`, `__main__.py`, and CLI Tests)

Every tool you build—ingestion, sandbox management, and later `prreview review`—is launched from the terminal. This part explains how **Typer** builds the `prreview` CLI, why separating **STDOUT** from **STDERR** is critical for JSON automation, how exit codes and `__main__.py` work, and why we test with both `CliRunner` and a real subprocess.

---

## 1. Typer, Commands, Sub-Apps, and Options (`cli.py`)

### 1. In plain words + analogy
**Typer** turns regular Python function signatures and type hints into a full command-line tool with `--help`, flag parsing, and type validation.
- **`@app.command()`** registers a top-level subcommand like `prreview ingest`.
- **`app.add_typer(sandbox_app, name="sandbox")`** nests a whole second group of commands underneath it: `prreview sandbox build`, `prreview sandbox selftest`, and `prreview sandbox cleanup`.
- **`Annotated[Path, typer.Option("--repo", help=...)]`** tells Typer that `--repo` is a required CLI option whose string should automatically become a `pathlib.Path`.

**Analogy:** Typer is a **receptionist with a clipboard**: you define the form fields once as Python function arguments (`repo: Path`, `cleanup: bool = False`), and Typer prints `--help`, checks missing flags, and converts types before your function even starts.

### 2. Why THIS project needs it
- **Decision D9:** Delivery surface is a clean CLI producing machine-readable JSON (`PRContext`, and later `FinalReview`).
- **Setup (`pyproject.toml` line 32):** `prreview = "prreview.cli:app"` points the terminal command directly to the `app` object in `src/prreview/cli.py`.

### 3. The real code (`src/prreview/cli.py`, lines 31–40, 58–98)

```python
31: app = typer.Typer(
32:     name="prreview",
33:     help="Multi-agent PR review and architectural regression detection.",
34:     no_args_is_help=True,
35: )
36: sandbox_app = typer.Typer(
37:     help="Manage and verify the ephemeral analyser Docker sandbox.",
38:     no_args_is_help=True,
39: )
40: app.add_typer(sandbox_app, name="sandbox")
```
- **Lines 34 & 38 (`no_args_is_help=True`):** Typing bare `prreview` or `prreview sandbox` displays the help menu instead of silently failing.
- **Line 40:** Attaches `sandbox_app` as a nested subcommand group under `prreview`.

```python
58: @app.callback()
59: def main() -> None:
60:     """PR Review Orchestrator CLI."""
61: 
62: 
63: @app.command()
64: def ingest(
65:     repo: Annotated[Path, typer.Option("--repo", help="Path to the local git repository.")],
66:     base: Annotated[str, typer.Option("--base", help="Base commit SHA ...")],
...
90:     cleanup: Annotated[bool, typer.Option("--cleanup", help="Remove base/head worktrees...")] = False,
97: ) -> None:
```
- **Line 58 (`@app.callback()`):** Required in Typer when you have multiple subcommands or nested typers, giving the root `prreview` command its top-level callback/docstring.
- **Line 90:** Giving `cleanup` a default `= False` makes `--cleanup` an optional boolean flag (`False` unless `--cleanup` is passed). Without a default (`repo`, `base`, `head`), Typer treats them as required options.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
prreview --help
prreview sandbox --help
```
Expected behavior: prints the command list (`ingest`, `sandbox`) and then the 3 sandbox subcommands (`build`, `selftest`, `cleanup`) with their descriptions.

### 5. What would break if we removed it
Without Typer and `app.add_typer`:
- You would have to write nested `argparse` subparsers manually for `prreview ingest` and `prreview sandbox <subcommand>`, plus custom `--help` text and type conversions.

### 6. Honest weaknesses
- `cli.py` line 149 uses `# type: ignore[assignment]` when validating `--mode` (`docker`/`none`) instead of using a Typer `Enum` or `cast`, which hides a type-narrowing check from `mypy`.

---

## 2. STDOUT vs STDERR, Exit Codes, and Clean Error Formatting

### 1. In plain words + analogy
Every terminal program has **two separate output pipes**:
- **STDOUT (Standard Output, pipe 1):** the **data result** (pure valid JSON here).
- **STDERR (Standard Error, pipe 2):** **human logs, warnings, and error messages**.

And every command returns an **exit code** (an integer to the operating system): **`0`** means success; **non-zero (`1` or `2`)** means failure.

```
prreview ingest ...
   ├── STDOUT (pipe 1) ---> Pure PRContext JSON  ---> safe to pipe into jq / Python!
   └── STDERR (pipe 2) ---> "WARNING ... Skipping extra.js"
                            "INFO prreview.cli: Ingested 1 changed file(s)"
                            (or on failure: "Error: Invalid git SHA ...") + exit code 1
```

**Analogy:** **STDOUT** is the sealed envelope containing your bank statement; **STDERR** is the teller telling you *"The branch closes at 5 PM"* or *"Invalid PIN."* If the teller scribbled notes directly onto your bank statement, the automated scanner (`PRContext.model_validate_json(stdout)`) would reject the envelope!

### 2. Why THIS project needs it
- **Design Invariant 7 & Pipeline Composability:** Scripts, Docker wrappers, and tests parse `stdout` directly with `PRContext.model_validate_json(result.stdout)`. A single `WARNING: Skipping web.js` printed to `stdout` would corrupt the JSON.
- **Security & UX:** Collapsing errors into one capped line (`<= 300` chars) and hiding raw Python stack traces (`from None`) prevents leaking internal paths or overwhelming users.

### 3. The real code (`src/prreview/cli.py`, lines 43–56, 99–113, 176–183)

```python
43: def _configure_stderr_logging() -> None:
44:     """Send all logging output strictly to STDERR so STDOUT stays valid JSON."""
45:     logging.basicConfig(
46:         level=logging.INFO,
47:         format="%(levelname)s %(name)s: %(message)s",
48:         stream=sys.stderr,
49:         force=True,
50:     )
51: 
52: 
53: def _format_single_line_error(exc: Exception) -> str:
54:     collapsed = " ".join(str(exc).split())
55:     return f"Error: {collapsed}"[:MAX_STDERR_ERROR_CHARS]
```
- **Lines 48–49 (`stream=sys.stderr, force=True`):** By default, Python's `logging` already writes to `stderr`, *except* if another library configured logging earlier (`force=True` guarantees our handler resets to `sys.stderr`).
- **Lines 53–55:** `.split()` without arguments collapses newlines, tabs, and repeated spaces into single spaces, then truncates to `MAX_STDERR_ERROR_CHARS = 300`.

```python
 99:     _configure_stderr_logging()
100:     try:
101:         ctx = ingest_local(repo, base, head, workdir=workdir, cleanup_on_error=cleanup)
...
107:         typer.echo(ctx.model_dump_json(indent=2))
108:         if cleanup:
109:             cleanup_worktrees(repo, [Path(ctx.base_dir), Path(ctx.head_dir)])
110:     except (IngestError, ValidationError, ValueError, OSError) as exc:
111:         typer.echo(_format_single_line_error(exc), err=True)
112:         raise typer.Exit(code=1) from None
```
- **Line 107:** `typer.echo(...)` writes pure JSON to `STDOUT`.
- **Lines 110–112:** Catches expected domain/IO errors, writes `Error: ...` to `STDERR` (`err=True`), and exits with code `1` (`from None` hides the noisy traceback).
- **Lines 176–179 (inside `sandbox_selftest`):** Notice `except typer.Exit: raise`! Because `typer.Exit` is an exception in Typer, if `sandbox_selftest` raises `typer.Exit(code=1)` when `not report.passed`, catching `typer.Exit` first ensures it isn't swallowed or formatted as `"Error: 1"`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_cli.py -k "stdout or errors"
```
Expected behavior: verifies `result.stdout` parses cleanly as `PRContext` even when `extra.js` triggers a `WARNING` on `stderr`, and verifies invalid SHAs return `exit_code == 1`, empty `stdout`, and a single-line `stderr` `<= 300` chars without `"Traceback"`.

### 5. What would break if we removed it
If `logging` or error messages wrote to `STDOUT`:
- `prreview ingest ... | jq .` or `PRContext.model_validate_json(proc.stdout)` would crash with `JSONDecodeError` whenever a repository had a `.js` file (because `ingest.py` logs a `WARNING`).
- If `except ...` didn't raise `typer.Exit(code=1)`, shell scripts checking `if prreview ingest ...; then` would see exit code `0` even on failure!

### 6. Honest weaknesses
- Calling `logging.basicConfig(..., force=True)` resets root logging handlers globally; if another Python script ever imports and invokes `cli.ingest(...)` inside the same process, it overrides the caller's logger setup.
- Truncating errors to 300 chars keeps `STDERR` tidy, though very long underlying git error tails might be cut off.

---

## 3. `__main__.py` and `scripts/make_toy_repo.py`

### 1. In plain words + analogy
- **`src/prreview/__main__.py`** is a tiny 6-line bridge that runs when you type `python -m prreview ...`. Python looks for `__main__.py` inside a package whenever you use `-m <package>`.
- **`scripts/make_toy_repo.py`** is a standalone helper script you run directly (`python scripts/make_toy_repo.py /tmp/toy`) to create a fresh copy of the `myapp` toy repository on disk for manual experiments or live demos.

**Analogy:** `prreview` (the installed command) is the **front door** to the store; `python -m prreview` (`__main__.py`) is the **side door** tied to a specific Python interpreter (`sys.executable`) so you never accidentally call the wrong venv's `prreview`.

### 2. Why THIS project needs it
- **`__main__.py`:** Lets `test_cli.py` (and `sandbox_entry.py` via `python -m prreview.sandbox_entry`) invoke the exact current Python interpreter (`sys.executable -m prreview`) without relying on shell `$PATH`.
- **`scripts/make_toy_repo.py`:** Gives you one safe command to build `/tmp/toy-repo` for `README.md`'s quick-start and your professor's live demo, while refusing to overwrite a non-empty folder.

### 3. The real code (`src/prreview/__main__.py`, lines 1–6; `scripts/make_toy_repo.py`, lines 9–36, 50–51)

```python
# src/prreview/__main__.py
1: """Module entrypoint enabling `python -m prreview`."""
2: 
3: from prreview.cli import app
4: 
5: if __name__ == "__main__":
6:     app()
```
Lines 5–6 ensure `app()` runs only when executed as `python -m prreview`, not if someone merely imports `prreview.__main__`.

```python
# scripts/make_toy_repo.py
 9: ROOT = Path(__file__).resolve().parent.parent
10: TESTS_DIR = ROOT / "tests"
11: if str(TESTS_DIR) not in sys.path:
12:     sys.path.insert(0, str(TESTS_DIR))
13: 
14: from fixtures.toy_repo import build_toy_repo  # noqa: E402
...
24:     dest: Path = args.dest.expanduser().resolve()
25:     if dest.exists():
26:         if not dest.is_dir():
27:             print(f"Error: destination exists and is not a directory: {dest}", file=sys.stderr)
28:             return 1
29:         if any(dest.iterdir()):
30:             print(f"Error: destination directory is not empty: {dest}", file=sys.stderr)
31:             return 1
...
50: if __name__ == "__main__":
51:     raise SystemExit(main())
```
- **Lines 9–14:** Because `tests/` is not an installed package in `site-packages`, the script adds `ROOT / "tests"` to `sys.path` before importing `fixtures.toy_repo`. (`# noqa: E402` silences ruff's "import not at top of file" warning.)
- **Lines 25–31:** Safety check—refuses to write into a regular file or a non-empty directory so you can never accidentally overwrite your home folder!
- **Line 51:** `raise SystemExit(main())` passes `0` or `1` cleanly as the OS exit code.

### 4. Try it
```bash
python3 scripts/make_toy_repo.py --help
```
Observed output:
```text
usage: make_toy_repo.py [-h] dest

Build the deterministic myapp toy git repository with 13 test branches.

positional arguments:
  dest        Empty or non-existent target directory.

options:
  -h, --help  show this help message and exit
```

### 5. What would break if we removed it
- Without `__main__.py`: `python -m prreview` fails with `No module named prreview.__main__; 'prreview' is a package and cannot be directly executed`.
- Without `scripts/make_toy_repo.py`: generating the demo repo manually would require writing Python one-liners modifying `sys.path`.

### 6. Honest weaknesses
- `scripts/make_toy_repo.py` uses `argparse` while `src/prreview/cli.py` uses `typer` (two CLI libraries, though `argparse` keeps `scripts/make_toy_repo.py` zero-dependency so even system `python3` can run it!).

---

## 4. `CliRunner` Tests vs the Subprocess Test (`tests/test_cli.py`)

### 1. In plain words + analogy
`tests/test_cli.py` tests the CLI in two completely different ways:
1. **`CliRunner` (in-process):** Typer's test helper simulates calling `prreview` inside the same Python process (`runner.invoke(app, [...])`). It is super fast and allows `monkeypatch` to replace internal functions (like simulating a diff crash).
2. **Real subprocess (`subprocess.run([sys.executable, "-m", "prreview", ...])`):** spawns a brand-new OS process from scratch, reading real OS `STDOUT` and `STDERR` pipes.

**Analogy:** `CliRunner` is testing a car engine on an **indoor simulator** (fast, lets you fake a broken sensor with `monkeypatch`). The subprocess test is **turning the key on a real asphalt road**: it proves the ignition wiring (`__main__.py`), dashboard (`STDOUT`), and warning lights (`STDERR`) all work outside the simulator.

### 2. Why THIS project needs it
- **Phase 1 Exit Test (`docs/ROADMAP.md`):** `test_cli_ingest_all_13_toy_branches_exit_test` runs `prreview ingest` on all 13 toy branches and validates `PRContext` JSON for every single one.
- **Real-world safety:** `CliRunner` captures `sys.stdout` / `sys.stderr` inside the test process—occasionally masking buffering, `logging` handler order, or `__main__.py` bugs that only appear in a real subprocess.

### 3. The real code (`tests/test_cli.py`, lines 17–44, 243–271)

```python
 17: def test_cli_ingest_all_13_toy_branches_exit_test(toy_repo: ToyRepo, tmp_path: Path) -> None:
 18:     runner = CliRunner()
...
 22:     try:
 23:         for branch, branch_sha in toy_repo.branches.items():
 24:             result = runner.invoke(app, ["ingest", "--repo", str(toy_repo.repo_path), ...])
 37:             assert result.exit_code == 0, f"{branch} failed: {result.stderr}"
 38:             ctx = PRContext.model_validate_json(result.stdout)
 39:             created_worktrees.extend([Path(ctx.base_dir), Path(ctx.head_dir)])
...
 42:     finally:
 43:         cleanup_worktrees(toy_repo.repo_path, list(dict.fromkeys(created_worktrees)))
```
Notice `finally:` cleans up every worktree created during the loop, even if an assertion fails mid-loop!

```python
243: def test_module_subprocess_stdout_stderr_separated(toy_repo: ToyRepo, tmp_path: Path) -> None:
246:     proc = subprocess.run(
247:         [sys.executable, "-m", "prreview", "ingest", ..., "--cleanup"],
262:         capture_output=True,
263:         text=True,
264:         timeout=30,
265:         check=False,
266:     )
267:     assert proc.returncode == 0
268:     ctx = PRContext.model_validate_json(proc.stdout)
...
270:     assert "Ingested" not in proc.stdout
271:     assert "Ingested" in proc.stderr
```
- **Lines 248–250:** Uses `sys.executable` (the active venv's Python) rather than hardcoding `"python"`, so it always runs in the exact test venv.
- **Lines 268–271:** Proves real OS pipe separation: `PRContext.model_validate_json(proc.stdout)` succeeds while `"Ingested"` appears strictly in `proc.stderr`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_cli.py
```
Expected behavior: all 6 tests in `test_cli.py` pass, covering all 13 branches, STDOUT/STDERR separation, error collapsing, `--cleanup` on success & simulated failure, `--help`, and the real subprocess invocation.

### 5. What would break if we removed it
- Without `test_module_subprocess_stdout_stderr_separated`: deleting `__main__.py` or accidentally writing a `print(...)` debug statement during import would go unnoticed by `CliRunner` or unit tests until someone ran `python -m prreview` in production.

### 6. Honest weaknesses
- `tests/test_cli.py` tests `prreview ingest` thoroughly, while CLI tests for `prreview sandbox {build,selftest,cleanup}` live separately in `tests/test_sandbox.py` (which mocks `subprocess` in unit mode unless `-m docker` is run).

---

## Check Questions (Answers at the bottom)

1. Why does `_configure_stderr_logging()` force logs to `sys.stderr` while `typer.echo(ctx.model_dump_json(...))` writes to `STDOUT`?
2. Look at `sandbox_selftest()` in `src/prreview/cli.py`: why does it have `except typer.Exit: raise` right before `except (SandboxError, ValidationError, ValueError, OSError)`?
3. What does `test_module_subprocess_stdout_stderr_separated` verify that Typer's `CliRunner` cannot fully prove on its own?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Separating data (`STDOUT`) from human logs/warnings (`STDERR`) keeps `STDOUT` strictly valid JSON, so downstream commands (`jq`, `PRContext.model_validate_json(...)`, or pipe consumers) do not crash when ingestion logs warnings about skipped files.
2. In Typer, `typer.Exit` is an exception class. Having `except typer.Exit: raise` ensures an intentional `raise typer.Exit(code=1)` (when `not report.passed`) exits cleanly with code `1` instead of being caught or re-formatted if another handler matched it.
3. `CliRunner` runs in-process and replaces Python's `sys.stdout`/`sys.stderr` objects, whereas `subprocess.run([sys.executable, "-m", "prreview", ...])` tests the real OS process boundary: `__main__.py` packaging, real OS stdout/stderr pipes, and zero accidental `print()` output during module import.

</details>
