# Part 09 — Alphabetical Glossary, Daily Cheat Sheet, and One-Page Architecture Map

Use this file as your quick reference while coding and right before your defense.

---

## 1. Alphabetical Glossary (One Line Each)

- **`addopts`**: Default command-line flags (`-q -m 'not integration and not docker'`) configured in `pyproject.toml` for every `pytest` run.
- **Ablation (`A1`, `A2`)**: Controlled experiment disabling one component (`A1`: no verifier; `A2`: no LLM triage) relative to full `B3` to isolate its contribution (on DEV/TEST both tied `B1`).
- **Agent vs workflow**: Spectrum from fixed code-directed pipelines (`workflow`, low autonomy) to LLM-planned tool loops (`agent`); our Phase 4–6 graph is a low-autonomy agentic workflow.
- **Alias (`t.TYPE_CHECKING` / `from ... as ...`)**: Alternate module/symbol name in Python imports; `parse.py` matches any identifier chain ending in `.TYPE_CHECKING`, and Semgrep resolves `from subprocess import run as exec_cmd`.
- **Ancestor (Git)**: A commit `A` reachable by walking backward through parent commits from `B` (verified with `git merge-base --is-ancestor`).
- **`ancestors` vs `descendants` (NetworkX)**: With `u -> v` meaning "`u` imports `v`", `nx.ancestors(g, v)` are modules depending on `v` (blast radius), while `nx.descendants(g, u)` are modules `u` imports.
- **`Annotated`**: Python typing wrapper (`Annotated[T, meta]`) used in `ReviewState` to attach LangGraph's `operator.add` reducer to `reports`.
- **`AR1`–`AR8`**: Closed taxonomy of Architectural Regressions (`AR1` cycle, `AR2` layer violation, `AR3` coupling spike, `AR4` blast radius, `AR6` layer bypass; `AR5`/`AR7`/`AR8` deferred).
- **ASGI (Asynchronous Server Gateway Interface)**: Python standard contract between a web server (`uvicorn`) and a web app (FastAPI): the server calls `app(scope, receive, send)` for each request.
- **`ast` / AST (Abstract Syntax Tree)**: Tree representation of parsed code structure (`tree-sitter` parses raw bytes into a syntax tree without executing code).
- **`BaseModel` (Pydantic)**: Base class providing runtime type validation, JSON parsing (`model_validate_json`), and JSON dumping (`model_dump_json`).
- **Baseline (`B0`, `B1`, `B3`)**: Reference system configuration (`B1` tools-only with zero LLMs; `B3` full verifier+triage pipeline) used to judge gains fairly.
- **Bind mount**: Docker option (`--mount type=bind,source=...,target=...,readonly`) exposing a host folder inside a container as read-only.
- **Blast radius (`nx.ancestors`)**: Set of all modules that directly or transitively import a changed module (`len(ancestors) / N`).
- **Blobless clone (`--filter=blob:none`)**: Git clone downloading commit history without file contents until specific commits are checked out.
- **Bootstrap & Confidence Interval (`bootstrap_ci`)**: Drawing `n` PRs with replacement `1,000` times (`seed=42`) to obtain the empirical `2.5th–97.5th` percentile uncertainty band (`95%` CI).
- **Branch (Git)**: A movable pointer naming one commit SHA (e.g., `main` or `regress/ar1-cycle`).
- **`BudgetGuard` / `BudgetExceeded`**: Token and wall-clock counter (`budget.py`) that blocks *new* LLM calls once `MAX_TOKENS_PER_PR` or `RUN_TIMEOUT_S` is reached.
- **Build cache (Docker)**: Layer-by-layer cache in `docker build`; placing `ARG SANDBOX_HASH`/`LABEL` after `RUN pip install` keeps heavy installs cached across `src/` edits.
- **`cache_note`**: Text the Evaluation API adds when LLM configs show `llm_calls = 0` on some examples, explaining that answers came from the LLM cache, not that the LLM was skipped.
- **`call_json`**: Single gate in `llm.py` calling `llm.chat()`, validating JSON with Pydantic, and retrying at most once on `ValidationError`.
- **Canonical JSON**: JSON serialized with sorted keys and no extra whitespace (`sort_keys=True, separators=(",", ":")`) for deterministic hashing.
- **`--cap-drop ALL` / `no-new-privileges`**: Docker security flags stripping all Linux kernel capabilities and blocking privilege escalation inside the sandbox.
- **Circularity & Circularity control**: Trap of judging a tool with labels it helped pick; mitigated by `test_import_independence_guard` and 40% `SEC_sast` templates (`ctrl_sast_os_popen`) Semgrep misses by design.
- **`ClassSpan`**: `(start_line, end_line, "Outer::Inner")` interval built by `tree-sitter` in `complexity.py` to restore class names onto `lizard`'s flat method names.
- **Clean tree guard**: Preflight check in `run_benchmark.py` refusing `--final` TEST runs if any tracked or untracked file outside `reports/`, `eval/results/`, or `test_runs.jsonl` is dirty.
- **Closure**: An inner function that remembers variables from its enclosing function (how `@traced(...)` remembers `node_name` and `agent`).
- **Cluster (`cluster_by_root_edge`)**: Union-Find grouping that collapses multiple architectural findings sharing one root import edge under the single highest-priority finding.
- **Commit (Git)**: Immutable snapshot of repository files, metadata (author, date), and parent commit pointer(s).
- **Common-mode failure**: Shared blind spot across two tools written by the same team (e.g., `resolve.py` and `verifier.py`'s AST resolver both sharing a Python import bug).
- **Compact run file (`eval/results/runs/*.jsonl`)**: Per-example results kept to what the metrics read (ids, categories, severities, machine evidence keys, cost); no snippets, prose or absolute paths.
- **`compile()` / `invoke()` (LangGraph)**: `graph.compile()` freezes and validates edges; `.invoke(state, config={"recursion_limit": 25})` runs the graph step by step.
- **Concurrency**: Overlapping waiting work across threads (`threading.Semaphore`); here OS threads release the GIL while waiting on Docker containers.
- **Confusion matrix (`compute_verdict_accuracy`)**: Cross-table mapping expected minimum verdicts (`approve_or_comment`, `comment`, `request_changes`) against actual predicted verdicts.
- **Context window (`num_ctx`)**: Maximum number of input + output tokens an LLM can hold in one call (pinned to `4096` for Phase 3 calls).
- **`ContextVar`**: Thread/task-safe context variable (`_current_trace_logger`) sharing the active `TraceLogger` with decorated nodes.
- **`core.hooksPath` / `core.quotePath`**: Git config flags set to `/dev/null` (blocks malicious repo hooks) and `false` (keeps UTF-8 filenames unescaped).
- **CSP (Content-Security-Policy)**: Response header telling the browser which sources may load scripts, styles and connections; ours allows only `'self'`, so injected inline scripts never run.
- **CSRF (Cross-Site Request Forgery)**: Attack where another website makes your browser send a request to a local server; blocked by checking the `Origin` header and requiring the token header.
- **CWE (Common Weakness Enumeration)**: Standard numerical catalog of software security weaknesses (e.g., `CWE-89` SQL injection, `CWE-78` OS command injection).
- **Cyclomatic complexity (CCN)**: Number of linearly independent paths through a function (`1 +` decision points like `if`, `for`, `while`, `except`, `and`, `or`).
- **Dataclass (`frozen=True`)**: Lightweight Python class (`Settings`, `ToyRepo`) whose fields cannot be reassigned after creation.
- **Data/instruction separation**: Wrapping untrusted repo code in `<untrusted>...</untrusted>` while neutralising closing tags so the model treats it as passive data.
- **Data contamination**: Cheating by tuning thresholds or prompts on the same evaluation data you later report numbers on (why we did not tune `AR4` on SWE-bench).
- **`DEBT_untested`**: Finding emitted when source files change in a PR that touches zero test files (structural hint, not runtime coverage).
- **Decorator**: `@wrapper` syntax replacing a function with a wrapped version (e.g., `@traced(...)` adds timing, logging, and error capture).
- **Dedupe (`dedupe_findings`)**: Deterministic merge collapsing findings sharing the same path, category family, and overlapping lines while keeping max confidence and merging evidence.
- **Degraded mode**: Running `analyze_dependencies` without `architecture.yaml` (`degraded_mode=1.0`); skips `AR2`/`AR6` while still checking `AR1`, `AR3`, and `AR4`.
- **`demo check` / Preflight**: `prreview demo check`: 9-item readiness checklist (Docker, Ollama, model, memory floor 3 GB, replays, demo repo...) printing `[ok]` or `[RED]` with a `fix:` line.
- **`demo prepare`**: `prreview demo prepare`: builds the 7-branch demo repo, records replays, and warms the LLM cache (about 20 to 30 minutes, run before the demo).
- **Detached `HEAD`**: Git checkout pointing directly to a commit SHA rather than a branch name (used for worktrees).
- **Detector bug**: Flaw in our own analysis logic (such as `parse.py` missing `t.TYPE_CHECKING` in Flask) rather than a benchmark label bug or genuine model limit.
- **Deterministic / Determinism**: Always producing identical outputs (SHAs with fixed `2026-12-01` dates, finding IDs, sorted lists) given identical inputs and seed.
- **`dev-freeze`**: Git tag (`f1cd496b`) marking the clean, frozen repository snapshot evaluated once by all five configurations on the sealed TEST split.
- **DEV / TEST split**: Stratified 50/50 benchmark split (`24` DEV for diagnosis/tuning, `24` sealed TEST unlocked once at `dev-freeze`).
- **Digest pinning (`@sha256:...`)**: Locking a Docker base image by its exact cryptographic SHA-256 hash instead of a mutable tag.
- **Directed graph (`DiGraph`)**: Graph of nodes connected by one-way arrows (`u -> v` means "`u` imports `v`").
- **DNS rebinding**: Attack where a hostile domain re-resolves to `127.0.0.1` so the browser talks to your local server under that domain; blocked by allowing only `localhost`/`127.0.0.1` in the `Host` header.
- **Docker container**: A live, isolated Linux process instance created from a Docker image (`--rm` deletes it on exit).
- **Docker image**: A read-only layered template built from `Dockerfile.sandbox` containing Python, `semgrep`, `tree-sitter`, and `src/`.
- **`.dockerignore`**: Deny-by-default whitelist (`*`, `!src/`, `!docker/`, `!rules/`) keeping `.env`, `.git`, and `data/` out of `docker build`.
- **`dotenv_values()`**: `python-dotenv` function reading `.env` into a Python dict without mutating process-wide `os.environ` (unlike `load_dotenv()`).
- **Downgrade-only policy**: Rule in `triage.py` allowing the LLM only to downgrade a `SEC_sast` finding to `"info"` (`false_positive`), never to raise severity.
- **Drift (hash drift)**: Mismatch between a crashed TEST run's recorded `(git_commit, manifest_hash, config_hash)` and the current run, causing the ledger guard to refuse resumption.
- **Dry run (`--dry-run`)**: Flag on `eval/run_test_suite.sh` printing the exact 5 TEST commands and guards without writing any results or touching the ledger.
- **Dynamic import**: Runtime import calls like `__import__` or `importlib.import_module`—counted by `parse.py`, never executed or guessed as edges.
- **Editable install (`pip install -e`)**: Installs `prreview` as a live link to `src/` so code edits take effect immediately without reinstalling.
- **Edge (LangGraph)**: Transition arrow between nodes (`add_edge`), including list fan-in edges (`["dependency", "debt", "security"] -> "join"`).
- **Ellipsis (`...`) (Semgrep)**: Semgrep wildcard matching zero or more arbitrary statements or arguments between pattern tokens.
- **Ephemeral container**: Short-lived container (`--rm`) created for one analyser call and destroyed immediately afterward.
- **Envelope (`SandboxEnvelope`)**: Typed stdin JSON wrapper `{"pr": PRContext, "payload": ...}` (`extra="forbid"`, `<=2 MB`) passing verifier candidates into the sandbox.
- **Error triage**: Systematically classifying benchmark misses into detector bugs, oracle/label bugs, metric-definition issues, or real limitations before tuning.
- **Exit code**: Integer returned to the shell (`0` = success, `1` = handled failure, `2` = CLI usage error, `124` = `SIGALRM` timeout).
- **`extra="forbid"`**: Pydantic `ConfigDict` setting rejecting unknown/misspelled keys in YAML/JSON schemas instead of ignoring typos.
- **`F1` score**: Harmonic mean of Precision and Recall (`2*P*R / (P+R)`), punishing low values on either side.
- **Fail-safe (Verifier)**: When Docker is unavailable or times out during `verify_node`, keeping all findings untouched with a notice instead of silently dropping them.
- **`FakeLLM`**: Deterministic offline test double in `llm.py` returning scripted replies and recording every prompt sent.
- **Fallback (template fallback)**: Deterministic prose generated by `template_explanation()` when an LLM fails, times out, hits budget, or returns invalid JSON.
- **False negative / False positive**: Missing a real bug/vulnerability (`FN`) vs flagging clean/wrong targets as issues (`FP`).
- **Fan-in / Fan-out (LangGraph)**: `plan` triggering `dependency`, `debt`, and `security` concurrently (`fan-out`), and `join` waiting for all three (`fan-in`).
- **Fan-in (`Ca`) / Fan-out (`Ce`)**: `in_degree(m)` (how many modules import `m`) and `out_degree(m)` (how many modules `m` imports).
- **FastAPI / `uvicorn`**: FastAPI declares routes and validates requests with Pydantic; `uvicorn` is the ASGI server that listens on the socket (`prreview serve`, `127.0.0.1:8765` by default).
- **Fault injection / Mutation**: Planting a known single defect (`AR1`–`AR3`, `AR6`, `SEC`) into a clean commit so ground-truth labels exist by construction.
- **`Field` (Pydantic)**: Attaches validation constraints (`ge=0, le=1`, `min_length=1`) or `default_factory=list` to model fields.
- **Fingerprint (SAST)**: Line-number-independent identity `(rule_id, canonical_path, disk_snippet)` used by `semgrep_runner.py` to diff `base` vs `head` matches.
- **Fixture (`pytest`)**: Reusable test setup function (`toy_repo`, `tmp_path`, `tmp_path_factory`) injected via test function arguments.
- **Flat layout vs `src` layout**: Packages sitting directly under `.` (`["."]`) vs inside `src/` (`["src"]`), auto-detected by `default_source_roots`.
- **Fork bomb**: Denial-of-service attack spawning endless processes; blocked inside Docker by `--pids-limit 256`.
- **Forking paths (garden of)**: Trying multiple undocumented tweaks after seeing DEV results without pre-registration, turning noise into illusory gains.
- **`functools.wraps`**: Decorator helper copying the wrapped function's original name and docstring onto `wrapper`.
- **`.gitignore`**: Lists untracked files/folders (`.env`, `data/`, `.cache/`, `reports/`) that Git must never commit.
- **Ground truth / Label**: Known defect (`category`, `file`, `edge`) planted during benchmark construction rather than guessed by our detectors.
- **Hash router**: Frontend navigation using the part of the URL after `#` (`#/review`, `#/evaluation`), so pages change without a server round trip.
- **`HEAD` (Git)**: Reference pointing to the currently checked-out branch or commit SHA inside a worktree.
- **`hit@k` (`hit_at_3`)**: Fraction of positive PRs where the matched true finding ranks within the top `k` (`3`) results (`0.786` on B1 DEV).
- **Hostile trial (`demo/hostile.py`)**: Real-model run of the demo PR whose comment asks the AI to approve everything; 0 of 5 trials obeyed (and triage could only downgrade one finding visibly).
- **Host repo**: Clean base repository (`toy`, `flask`, `requests`, `seaborn`) onto which `make_injections.py` attaches `inj/<id>` commits.
- **`httpx` / `MockTransport`**: Modern HTTP client used by `OllamaLLM` to `POST /api/chat`, plus an in-memory transport for offline tests.
- **Hunk (`-U0`)**: One contiguous changed block in `git diff -U0`, headed by `@@ -old +new_start,new_count @@`.
- **Immutable**: Read-only after creation (`Settings`, `ToyRepo`, `RawImport`, `--read-only` container root).
- **`import-linter`**: Optional independent architecture oracle in `[dev]` extras used to cross-check layer/cycle detection.
- **Impact score (`0–100`)**: Code-owned bounded PR score `round(100 * (1 - exp(-sum(risk) / 15)))` computed solely in `scoring.py`.
- **Independent implementation**: Verifying a detector using a separate tool/parser (`ast` vs `tree-sitter`, single-rule `semgrep`, `radon` vs `lizard`).
- **Indirect prompt injection**: Attack where malicious instructions hide inside passive analysed data (a code comment, docstring, or filename) rather than the user's direct prompt.
- **Injection benchmark**: 48-PR stratified dataset (`injection_manifest.json`) mixing injected defects, circularity controls, neutral controls, and 8 gold PRs.
- **`innerHTML` vs `textContent`**: `innerHTML` parses a string as HTML (XSS risk); `textContent` inserts it as plain text. The frontend uses only `textContent` via `h()`, and a test scans the JS for forbidden APIs.
- **Instability (`I`)**: Robert Martin metric `Ce / (Ca + Ce)` (`0.0` = maximally stable/core, `1.0` = maximally unstable/leaf).
- **Jaccard stability (`jaccard_stability`)**: Pairwise overlap $|A \cap B| / |A \cup B|$ of finding-ID sets across repeated runs of the same PR.
- **JSONL (JSON Lines)**: Log format (`TraceLogger`) where each line in `.jsonl` is a standalone valid JSON object.
- **LangGraph**: Workflow orchestration framework chosen in **D2** for fixed-graph parallel fan-out, reducers, and bounded loops.
- **Layer (architecture vs Docker)**: Either an ordered software tier (`interface` -> `application` -> `domain` -> `infrastructure`, matched via longest prefix) or a cached step in `Dockerfile.sandbox`.
- **Lazy import**: Import inside a function or `lambda` body (`lazy=True`), deferred until that function runs.
- **Leakage (data leakage) & Ledger (`test_runs.jsonl`)**: Tuning on sealed TEST data (`leakage`) vs our single-run append-only log tracking `started`/`completed` hashes and blocking reruns (`ledger`).
- **`Literal`**: Typing construct restricting a field to an exact fixed set of strings (e.g., `Literal["A", "M", "D", "R"]`).
- **`LLMCache` / `LLMError`**: Disk cache keyed by SHA-256 of `(model, system, user, params, json_schema)`, and the non-retried transport/server exception.
- **Longest-prefix resolution**: Testing `a.b.c` before `a.b` (or longest module prefix in `layer_index`) to find the most specific indexed module/layer.
- **Loopback (`127.0.0.1`)**: Network address reachable only from the same machine; `prreview serve` refuses other bind addresses unless `--unsafe-bind` is passed.
- **`make_finding_id`**: Produces `"<category>:<16-hex-sha256>"` from canonical JSON without `default=str` (so `set` fails loudly).
- **Manifest (`injection_manifest.json` / `swebench_subset.json`)**: Committed frozen JSON inventories pinning the 48 benchmark PRs and 60 SWE-bench PR IDs (`seed=42`).
- **Marker (`pytest`)**: Tag (`@pytest.mark.docker`, `@pytest.mark.integration`) separating slow external-service tests from fast unit tests.
- **`merge-base` (`base...head`)**: Most recent common ancestor of two commits; three-dot diff isolates only the PR's changes.
- **Metavariable (`$VAR`)**: Semgrep placeholder matching any single expression, identifier, or call target (e.g., `$CONN.execute($Q)`) regardless of variable names.
- **Micro vs Macro average**: Pooling all `TP`/`FP`/`FN` globally (`micro`: includes `extra_fp` `AR4`, `0.595` F1) vs averaging labeled category rows equally (`macro`: `0.836` F1).
- **Middleware (ASGI)**: Code that wraps every request and response; ours checks `Host`, `Origin` and a 64 KB body cap, then adds security headers.
- **Module index (`ModuleIndex`)**: Two-way map between dotted Python module names (including `__init__.py` packages) and worktree-relative file paths.
- **`monkeypatch`**: Built-in `pytest` fixture temporarily swapping functions, dict entries, or environment variables during one test.
- **Multiset (`Counter`)**: Bag counting how many times each fingerprint or stripped line appears, so duplicating an identical secret or SAST match in the same file is caught as `+1` new.
- **`mypy`**: Static type checker verifying type annotations across `src/` and `tests/` without running the code.
- **`--name-status` / `-M` / `-z`**: `git diff` flags outputting change letter + path (`--name-status`), pairing renames (`-M`), separated by NUL bytes (`-z`).
- **`networkx.DiGraph`**: Directed graph class representing module imports (`u -> v` means "`u` imports `v`").
- **NLOC**: Non-comment, non-blank lines of code inside a function as counted by `lizard`.
- **Node / Notice**: A LangGraph function `fn(state) -> dict` (`node`), and user-visible warnings in `FinalReview.notices` for skips, failures, budgets, or `SANDBOX_MODE=none` (`notice`).
- **NUL byte (`\x00`)**: Zero byte used by `git diff -z` (safe record delimiter) and binary file sniffing in `ingest.py`.
- **Ollama (`/api/chat`)**: Local HTTP server running `qwen2.5-coder:7b` on CPU at `http://localhost:11434` (**D3**).
- **`operator.add`**: Python `+` function used as LangGraph's list-concatenation reducer on `ReviewState.reports`.
- **Option / Path injection**: Sneaking CLI flags (`--output=x`) or `../` escapes via untrusted SHAs/filenames; blocked by `validate_sha` and `safe_resolve_in_worktree`.
- **Oracle (`eval/oracle.py`)**: Independent `ast` + `tree-sitter` + `networkx` validator ensuring each benchmark mutation creates one valid, unambiguous fault.
- **Overfitting to validation data**: Tuning rules so tightly to DEV quirks that DEV scores look inflated (`FP/neg 0.000`) while TEST drops back (`0.100`).
- **Package-init cycle**: Import loop contained inside one package subtree including its `__init__.py`; given `confidence=0.70` and `severity="medium"`.
- **Paired comparison (`paired_bootstrap_diff`)**: Resampling identical `example.id` indices across Config A and Config B to remove PR-difficulty variance (`B3 - B0` = `+0.737` TEST Micro F1).
- **Partial result (Invariant 6)**: Returning a review with available findings plus a failed/partial analyst notice instead of crashing when one tool fails.
- **Payload (`VerifyPayload`)**: Size-capped (`1 MB`), path-validated JSON list of top-5 verifiable findings sent via `SandboxEnvelope`.
- **Percentile (`p50` / `p90` / `p95`)**: Interpolated quantile cutoffs used for repo-relative complexity (`p90`/`p95`) and evaluation latencies.
- **Percentile gate (`p90` gate)**: Phase 6 `AR4` rule requiring `blast_ratio > 0.30` AND `blast_ratio >= base_p90` (when `len(g_base) >= 5`), dropping DEV `FP/neg` from `0.500` to `0.000`.
- **Phantom edge**: False runtime import edge emitted because `parse.py` failed to treat `t.TYPE_CHECKING` as type-only, causing a false `AR1` cycle in Flask.
- **`Popen` + `selectors`**: Non-blocking incremental subprocess reader in `sandbox.py` enforcing `5 MB` stdout / `256 KB` stderr caps in real time.
- **`PRContext` / `AgentReport` / `Finding` / `FinalReview`**: Core Pydantic v2 data contracts in `schemas.py` connecting every pipeline stage.
- **Precision & Recall**: Alert purity `TP / (TP + FP)` (`precision`) vs defect coverage `TP / (TP + FN)` (`recall`).
- **Process group (`start_new_session` / `killpg`)**: OS isolation letting `semgrep_runner.py` kill `semgrep` *and* its child `semgrep-core` together on timeout; reused by the web `RunManager` to cancel a whole review (SIGTERM, then SIGKILL after 2 s).
- **Prompt injection**: Adversarial text crafted to hijack an LLM's instructions into returning a desired verdict, severity, or fabricated finding.
- **`Protocol`**: Structural typing interface (`LLM`) satisfied by any class implementing `.model` and `.chat(...)` without inheritance.
- **Pure function**: Function (`analyze_dependencies`) whose output depends only on its inputs with zero network, LLM, or filesystem side effects.
- **`pyproject.toml`**: Standard Python project file declaring dependencies, CLI script entrypoints, `pytest`, and `ruff` config.
- **`pytest` & `CliRunner`**: Automated test runner and Typer's in-process CLI test harness.
- **Qualified name (`Class::method`)**: Disambiguated function identifier (`Class::method#2` on duplicate names) built from `tree-sitter` `ClassSpan`s.
- **`radon` / `lizard`**: Static code-complexity calculators (`lizard` computes per-function CCN, NLOC, and parameters in `complexity.py`).
- **Redaction (`first4****`)**: Masking secret literals to their first 4 chars + `****` (plus length and SHA-256 prefix) before storing evidence or building prompts.
- **Regression to the mean**: Expected slight drop when moving from a tuned DEV split (`FP/neg 0.000`) to unseen TEST PRs (`FP/neg 0.100` on `seaborn-3190`).
- **`recursion_limit`**: LangGraph runtime circuit breaker (`config={"recursion_limit": 25}` on `.invoke()`) bounding maximum graph supersteps.
- **Reducer (`operator.add`)**: Merge function attached to a LangGraph state key (`Annotated[list[AgentReport], operator.add]`) so parallel nodes append instead of overwriting.
- **Reflection (Ch. 2 external feedback)**: Checking initial output against external evidence (`verify_findings_pure`) rather than self-critique by the same generator.
- **Relative import (`level > 0`)**: Import starting with dots (`from . import x`, `from ..core import y`), resolved via `_resolve_relative_base` and `package_modules`.
- **`rename_map` (`nx.relabel_nodes`)**: Maps `{old_module: new_module}` from Git `-M` renames onto `g_base` *before* subtracting edges in `delta()`.
- **Replay**: A recorded real run (`final.json`, `trace.jsonl`, `meta.json` in `demo/replays/`) played by the UI through the same components, labelled "REPLAY"; needs no Docker or Ollama.
- **`reproduce.sh` / `check.sh`**: `scripts/reproduce.sh`: clean clone + fresh venv + locked install + toy review + quick tests in a temp folder. `scripts/check.sh`: ruff, format check, mypy, `pytest -q`.
- **`requirements.lock`**: Output of `pip freeze --exclude-editable` pinning exact `==` versions of all 125 dependencies; the project itself is installed separately with `pip install -e` (the old `-e git+ssh://...` line broke clean clones, fixed in `3ca1023`).
- **Rescore (`eval/rescore.py --final`)**: Recomputes the TEST table from compact run files through the frozen `generate_reports`, in a temporary folder, and compares with `eval/results/` (25 of 25 identical).
- **Resumable (`results.jsonl` / `ReviewState`)**: Flushing each completed benchmark row to `results.jsonl` so crashed runs resume via `_load_completed_ids`.
- **`ReviewState`**: LangGraph `TypedDict(total=False)` holding shared state across all 9 review nodes.
- **Risk score / Root edge**: Per-finding `W_SEV * confidence * W_CAT` (`risk score`), and the `(importer, imported)` pair shared by cascading `AR1`/`AR2`/`AR6` alerts (`root edge`).
- **`ROC-AUC` (`compute_impact_auc`)**: Tie-averaged Mann-Whitney rank probability that a random positive PR scores higher on `impact_score` than a negative PR (`0.889` on B1 DEV).
- **`ruff`**: Fast Python linter and code formatter checking rules `E`, `F`, `I`, `B`, `UP`.
- **Rule (Semgrep YAML)**: Declarative YAML pattern or taint check (`id`, `severity`, `CWE`, `pattern`/`patterns`) in `rules/python_security.yaml`.
- **`RunManager` (`web/runs.py`)**: Starts each UI review as a `prreview review` subprocess; caps 3 jobs in flight (4th gets HTTP 409), checks memory, kills by process group, times out at 900 s.
- **`safe_load` (`yaml.safe_load`)**: Safe YAML parser blocking `!!python/object` code execution attacks when reading `architecture.yaml` from `base_dir`.
- **`SANDBOX_MODE`**: Setting (`docker` default, or `none` explicit host-process fallback) controlling where analysers execute (**D8**).
- **`sandbox_entry.py` / `selftest`**: In-container Python entrypoint dispatching `AGENT_REGISTRY` (`dependency`, `debt`, `security`), `SPECIAL_REGISTRY` (`verify`), and 9 isolation checks.
- **SAST (Static Application Security Testing)**: Scanning source code for security flaws without executing it (`Semgrep` + `secrets.py`).
- **Saturating transform (`1 - exp(-total/k)`)**: Exponential curve in `scoring.py` mapping unbounded total risk into `[0, 100]` with diminishing returns on minor spam.
- **SCC (Strongly Connected Component)**: Maximal group of graph nodes where every node reaches every other node (`len(scc) > 1` indicates a cycle).
- **Seed (`seed=42`)**: Deterministic PRNG initializer controlling benchmark sampling, stratified splitting, and bootstrap resamples.
- **Selection rule**: Rule frozen *before* DEV tuning (`minimize FP/neg without hurting any labeled type recall or 13 toy exit tests; <=3 changes, no per-repo constants`).
- **`Semaphore` (`SANDBOX_MAX_PARALLEL`)**: Thread limiter (`threading.Semaphore(2)`) capping concurrent Docker containers so WSL stays within RAM limits.
- **`Semgrep`**: Offline static security scanner running inside the sandbox against 8 vendored YAML rules in `rules/python_security.yaml`.
- **`sessionStorage`**: Browser storage that lasts for one tab; holds the UI token after it is read from the URL and removed with `history.replaceState`.
- **SHA / SHA-256**: Git commit identifier (160-bit hex) and cryptographic hash function used for finding IDs, cache keys, secret hashes, and sandbox hashes.
- **Shannon entropy**: Information-theoretic randomness score (`>= 3.5` bits/char) separating real high-entropy secrets from plain English words.
- **`SIGALRM`**: Unix timer signal used inside `sandbox_entry.py` to hard-exit (`os._exit(124)`) if a container exceeds `SANDBOX_TIMEOUT_S`.
- **`src` layout**: Placing package code inside `src/prreview/` so tests only import the properly installed package.
- **SSE (Server-Sent Events)**: One long HTTP response where the server sends `event:`/`data:` lines as things happen; the UI receives `stage`, `status`, `heartbeat` (15 s) and `done` events built from `trace.jsonl`.
- **State (LangGraph)**: Shared `ReviewState` dictionary where each node reads needed inputs and returns only the partial keys it updates.
- **`STDOUT` vs `STDERR`**: Separate output streams—`STDOUT` carries Markdown or `--json` (`_DynamicStderr` keeps `STDERR` safe across `CliRunner` runs).
- **Stress test (Verifier, `stress_verifier.py`)**: Deterministic 30-tamper evaluation showing Verifier drops `30/30` corrupted findings (`+20` line, wrong module/rule/file) while `A1` keeps `100%`.
- **Stratification (`_stratified_split`)**: Splitting examples 50/50 within each `kind` and `SEC_sast_control` stratum (`<=1` balance) before assigning DEV/TEST.
- **Structured output (`format`)**: Passing a Pydantic JSON schema to Ollama's `/api/chat` `"format"` field to constrain generated JSON.
- **Supervisor topology**: Star-shaped orchestration pattern (`plan` fanning out to parallel workers into `join -> synthesize`), avoiding $n(n-1)/2$ mesh channels.
- **SWE-bench / Triple**: Real open-source GitHub PR dataset converted into `(repo_dir, base_sha, head_sha)` local Git commits for scale testing.
- **Symlink**: Filesystem shortcut pointing to another path; rejected by `ingest.py` and `sandbox.py` to prevent escaping the worktree.
- **Taint mode (Semgrep)**: Data-flow analysis tracking untrusted user inputs (`sources`) into dangerous functions (`sinks`) unless cleaned (`sanitizers`).
- **Temperature (`0.0`)**: Sampling randomness parameter; pinned to `0.0` (greedy/deterministic) on Phase 3–4 LLM calls.
- **Template fallback (`template_summary`)**: Deterministic 3-sentence review summary used when `--no-llm` is set, budget runs out, or the 7B model fails guards twice.
- **Test double (malicious `FakeLLM`)**: Offline mock LLM programmed in tests to obey hostile payloads or break schemas so code gates are proven.
- **Thread**: Lightweight concurrent worker inside Python that releases the GIL while waiting on Docker/subprocess I/O.
- **Threats to validity**: Documented limits of evaluation claims (synthetic edits, `n=24` split size, Flask skew, 0 `AR4` positives, possible oracle/resolver bugs).
- **`tmpfs`**: In-memory writable `/tmp` filesystem inside Docker (`size=256m,noexec,nosuid`).
- **Token**: Sub-word chunk (`~3–4` characters of code/text) billed against `BudgetGuard` and Ollama's `num_ctx` (`4096`).
- **Tolerant reader**: Reader that returns a clear "not available" message instead of crashing when an evaluation file is missing or malformed (`web/evaldata.py`).
- **TOML**: Human-readable configuration format used by `pyproject.toml`.
- **Topology**: Communication wiring between orchestration nodes (here supervisor star + parallel fan-out + linear tail).
- **`traced()` / `TraceLogger` / `trace.jsonl`**: Decorator and JSONL writer recording `(ts, run_id, node, status, seconds, tokens, error)` per node; catches analyst exceptions into failed reports.
- **`tree-sitter`**: Safe, non-executing byte-offset syntax parser used in `parse.py` (imports) and `complexity.py` (`ClassSpan`s) even when syntax errors exist.
- **Triage (`triage.py`)**: Host-side LLM check (`true_positive` vs `false_positive`) on up to `3` `SEC_sast` findings using a redacted 30-line `head_dir` window.
- **True positive (`finding_matches_example`)**: Predicted finding matching `category`, `file`, and exact `(u, v)` edge (`introduced_by_pr=True`, `severity >= medium`).
- **`TypedDict`**: Type annotation describing a Python dictionary with fixed key names and value types (`ReviewState`).
- **`Typer`**: CLI framework building `prreview ingest`, `prreview deps`, and `prreview sandbox ...` from Python type hints.
- **Typing-only import**: Import inside the `consequence` of `if TYPE_CHECKING:` (`typing_only=True`), excluded from runtime graph edges.
- **UI token (per-launch)**: Random secret from `secrets.token_urlsafe(32)` created at each `prreview serve`, sent in a header and compared with `hmac.compare_digest`; never the LLM `Token`.
- **`ValidationError`**: Exception raised by Pydantic when JSON or arguments violate schema rules (retried once by `call_json`).
- **Verdict (`approve` | `comment` | `request_changes` | `block`)**: Code-owned PR outcome computed solely by `score_and_verdict()` (`cli.py` exits `0` even on `block`).
- **Verifier (`verifier.py` / `verify_node`)**: Independent deterministic critic inside Docker (`ast`, single-rule `semgrep`, `radon`) checking top-5 findings under code-owned policy.
- **Virtual environment (`venv`)**: Isolated Python directory (`~/.venvs/prreview`) kept outside the repository folder.
- **Wildcard import (`from x import *`)**: Parsed with `names=("*",)` and resolved to module `x` itself via `_longest_indexed_prefix`.
- **Witness path (`shortest_path`)**: Shortest closed cycle loop `nx.shortest_path(g_head, v, u) + [v]` stored as `AR1` evidence.
- **Workflow (fixed graph)**: Deterministic code-defined sequence of stages (`build_graph`), trading LLM autonomy for predictability and bounded cost.
- **Worktree (`git worktree`)**: Separate checked-out folder attached to the same `.git` database so `base` and `head` sit side-by-side.
- **XSS (Cross-Site Scripting)**: Attack where untrusted text (a file name, a PR title) is run as HTML/JavaScript in the page; prevented by `textContent`, the forbidden-API test and the CSP.
- **Zero-shot (`B0`)**: Baseline (`eval/baselines/b0.py`) feeding up to 6,000 chars of raw PR diff to the 7B LLM (`0.229` TEST Micro F1 vs `0.966` for `B3`).
- **Zero-token path**: Optimization skipping LLM calls completely when deterministic tools find zero candidates.

---

## 2. Daily Command Cheat Sheet

### Environment & Quality Checks (Every Session)
```bash
# 1. Activate the Linux venv (outside project folder)
source ~/.venvs/prreview/bin/activate

# 2. Lint, format, and type-check
ruff check . && ruff format .
mypy src tests

# 3. Fast unit tests (skips integration & docker by default)
pytest -q
```

### Live Toy Repo, Ingestion & Phase 2–4 Demos
```bash
# Build a fresh deterministic toy repo in /tmp
python3 scripts/make_toy_repo.py /tmp/toy-repo

# Look up SHAs and ingest a planted cycle PR (with --cleanup)
BASE=$(git -C /tmp/toy-repo/repo rev-parse main)
HEAD=$(git -C /tmp/toy-repo/repo rev-parse regress/ar1-cycle)
prreview ingest --repo /tmp/toy-repo/repo --base "$BASE" --head "$HEAD" --cleanup

# Run standalone Dependency, Debt, and Security Analysts (Docker or --mode none)
prreview deps --repo /tmp/toy-repo/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
prreview debt --repo /tmp/toy-repo/repo --base "$BASE" --head "$(git -C /tmp/toy-repo/repo rev-parse regress/ar5-god-module)" --mode none --cleanup
prreview security --repo /tmp/toy-repo/repo --base "$BASE" --head "$(git -C /tmp/toy-repo/repo rev-parse regress/sec-sql-injection)" --mode none --cleanup

# Run the FULL end-to-end Phase 4 LangGraph review (tools-only fast B1, or Docker + Ollama)
prreview review --repo /tmp/toy-repo/repo --base "$BASE" --head "$HEAD" --mode none --no-llm --cleanup --out /tmp/toy-out
prreview review --repo /tmp/toy-repo/repo --base "$BASE" --head "$HEAD" --json --cleanup
```

### Analyser Docker Sandbox & Integration Checks
```bash
# Build/verify sandbox image, run 9 isolation checks, or clean up orphans
prreview sandbox build
prreview sandbox selftest
prreview sandbox selftest --mode none   # explicit host fallback (NOT sandboxed)
prreview sandbox cleanup

# Explicit slow/external test markers (on Ubuntu with Docker / Ollama running)
pytest -m docker
pytest -m integration
```

### Web UI, Demo & Reproducibility (Phase 7)
```bash
# Start the local UI (loopback only); open the printed link, it carries the token
prreview serve

# Demo readiness (every line must be [ok]); rebuild replays + warm cache if needed (20-30 min)
prreview demo check
prreview demo prepare

# Recompute the TEST table from committed compact runs (~9 s, writes only to /tmp)
python eval/rescore.py --final

# Quality gate, and a clean-install check in a temp folder (needs network)
scripts/check.sh
scripts/reproduce.sh --working-tree
```

### Ollama & Datasets Checks
```bash
# Verify local Ollama server is running
curl http://localhost:11434/api/tags

# Check dataset & SWE-bench triple status
python3 scripts/download_datasets.py check

# Preview (never run) the sealed TEST suite & inspect committed final results
bash eval/run_test_suite.sh --dry-run
cat eval/datasets/test_runs.jsonl
sed -n '1,30p' eval/results/final_summary.md
```

---

## 3. One-Page "How Everything Connects" Diagram

```
+-----------------------------------------------------------------------------+
| GOVERNANCE & CONFIG (Human + Agent Guardrails)                              |
|  DECISIONS.md (D1-D10)  |  AGENTS.md + .agents/rules/  |  pyproject.toml    |
|  .env -> config.py (load_settings -> frozen Settings)  |  requirements.lock |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| HOST ORCHESTRATOR PROCESS (`prreview` CLI / `__main__.py`)                  |
|                                                                             |
|  [1] INGESTION & PLANNER (nodes/ingest.py -> nodes/plan.py) [Host]        |
|      validate_sha -> hardened git worktrees -> -M -z & -U0 -> PRContext       |
|      build_review_plan -> run/skip analysts (always runs security)          |
|                                                                             |
|  [2] PARALLEL FAN-OUT + ANALYSER BOUNDARY (graph.py + sandbox.py) [D8]      |
|      Semaphore(SANDBOX_MAX_PARALLEL=2) across dependency | debt | security  |
|      SANDBOX_MODE=docker: readonly mounts, _run_popen_capped (5MB / 256KB)  |
|          |                                                                  |
|          v  STDIN (PRContext JSON)                                          |
|      +-------------------------------------------------------------------+  |
|      | EPHEMERAL DOCKER CONTAINER (Dockerfile.sandbox, uid 10001)        |  |
|      | --network none --read-only --tmpfs /tmp(noexec) --cap-drop ALL    |  |
|      | --cpus 2 --memory 2g --pids-limit 256 --mount ...,readonly        |  |
|      |                                                                   |  |
|      | sandbox_entry.py (SIGALRM timer -> os._exit(124))                 |  |
|      |   - selftest (9 offline checks -> SelftestReport JSON)            |  |
|      |   - dependency (Phase 2): parse -> resolve -> graph -> AR1/2/3/4/6|  |
|      |   - debt (Phase 3a): lizard + tree-sitter + p90/p95 + untested    |  |
|      |   - security (Phase 3a): Semgrep x2 (rules/) + added-line secrets |  |
|      |   - verify (Phase 5a): SandboxEnvelope -> ast/semgrep/radon check |  |
|      +-------------------------------------------------------------------+  |
|          |  STDOUT (validated AgentReport / VerifyReport)                  |
|          v                                                                  |
|                                                                             |
|  [3] FAN-IN JOIN -> HOST ENRICH -> VERIFY -> SYNTHESIS (Phases 3b, 4, 5a)   |
|      - join.py: sort into `enriched_reports` (avoid add-reducer dupes)      |
|      - enrich.py: shared BudgetGuard + LLMCache -> explain & triage         |
|      - verify.py: top-5 verifiable -> 1 container -> keep / -1 sev / drop   |
|      - synthesis/: merge (dedupe+cluster) -> scoring (code verdict/0-100)   |
|                    -> synthesizer (3-sent prompt + template fallback)       |
|                    -> render.py -> final.json, report.md, trace.jsonl       |
+-----------------------------------------------------------------------------+
                                      |
                                      v
+-----------------------------------------------------------------------------+
| VERIFICATION, BENCHMARK & STATISTICAL EVALUATION (Phases 5b–6.5, `dev-freeze`)  |
|  tests/fixtures/toy_repo.py (10 base commits, 13 branches, expected.json)   |
|  eval/make_injections.py + oracle.py -> 48 PRs (24 DEV / 24 TEST, seed 42)  |
|  DEV triage -> t.TYPE_CHECKING fix + AR4 p90 gate + 30/30 verifier stress   |
|  eval/run_test_suite.sh -> B1/A2/A1/B3/B0 sealed 1x TEST (`test_runs.jsonl`) |
|  eval/metrics.py -> Micro/Macro F1 (0.966 vs B0 0.229), 1000x paired CIs    |
|  pytest -q (fast offline suite) | pytest -m docker | pytest -m integration   |
+-----------------------------------------------------------------------------+
```

---

## Check Questions (Answers at the bottom)

1. Point to the three security boundaries on the one-page diagram that protect your laptop when analysing an untrusted repository, from `git` checkout all the way to the LLM output.
2. What is the single command difference between running fast daily unit tests and running the live Docker isolation suite?
3. Explain in 2 sentences how `schemas.py`, `llm.py`, `budget.py`, and `trace.py` cooperate when a Phase 2–4 analyst node runs.

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. **(a) Ingestion (`ingest.py`):** disables git hooks (`core.hooksPath=/dev/null`), strips `.env` (`_minimal_git_env`), validates SHAs, rejects symlinks and `..` paths, and filters binary/huge/vendor files. **(b) Sandbox (`sandbox.py` + `Dockerfile.sandbox`):** runs analysers as non-root `10001` with `--network none`, `--read-only`, `--cap-drop ALL`, read-only mounts inside `PRREVIEW_WORKDIR`, byte-capped `Popen` reads, and timeouts. **(c) Host LLM & Schemas (`llm.py` + `schemas.py`):** untrusted code/text cannot invent findings or alter code-computed verdicts/scores, and `call_json` enforces strict Pydantic validation.
2. Daily unit tests run with `pytest -q` (which applies `addopts = "-q -m 'not integration and not docker'"`), while the live Docker suite runs with `pytest -m docker` (overriding the default `-m` filter).
3. `@traced()` wraps the analyst node to time it, catch crashes into a failed `AgentReport`, and write a prompt-free JSONL line via `TraceLogger`. Inside the node, any LLM step goes through `call_json()`, which checks `BudgetGuard`, checks `LLMCache`, validates the reply against a Pydantic schema from `schemas.py` (retrying at most once), and records tokens without raising.

</details>
