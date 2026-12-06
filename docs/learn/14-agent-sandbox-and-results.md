# Part 14 — Pure Agent, Sandbox & `prreview deps`, the Two End-of-Phase Fixes, and SWE-bench Results

We built parsing, resolution, graphs, and detectors. This final Phase 2 part explains how `agent.py` wraps them into a **pure function**, how it plugs into the Docker sandbox and `prreview deps`, why all 13 toy branches behave the way they do, the **two real bugs fixed at commit `1e160c0`**, our first SWE-bench smoke check, and an honest list of weaknesses to bring to your defense.

---

## 1. `analyze_dependencies` as a Pure Function, Metrics, and `status`

### 1. In plain words + analogy
A **pure function** (from `.agents/rules/03-coding-standards.md`) computes its output solely from its inputs without side effects:
- **What it buys us:** given the same `PRContext` (read-only directories) and `config_path`, `analyze_dependencies(pr, config_path)` **always** returns the exact same `AgentReport`. It can run directly in memory (`--mode none`) OR inside a `--network none --read-only` Docker container with zero code changes!
- **What it forbids:** no network calls, no Ollama/LLM calls, no reading `.env`, no writing files inside the worktree, and no printing to `STDOUT`.
- **`status` & `metrics` (`agent.py`, lines 66–94):** If every `.py` file parses cleanly, `status` is `"ok"`. If *any* file had a syntax error or unreadable symlink (`parse_errors > 0`), `status` becomes `"partial"` (Invariant 6: partial results beat crashes) and `errors` lists the problems.

**Analogy:** `analyze_dependencies` is like a **pocket calculator**: give it the same numbers (`PRContext`), get the exact same answer (`AgentReport`), whether you use it on your desk (`--mode none`) or inside a sealed bank vault (`--network none` Docker).

### 2. Why THIS project needs it
- **Coding standard (`03-coding-standards.md`):** Keep analysis pure and deterministic; isolate side effects (`git`, Docker, HTTP) in adapters (`ingest.py`, `sandbox.py`, `llm.py`).
- **Invariant 6 & D8:** Running the exact same pure function inside Docker guarantees parity between `docker` and `none` modes.

### 3. The real code (`src/prreview/agents/dependency/agent.py`, lines 66–94)
```python
66:     errors = sorted(set(base_stats.errors) | set(head_stats.errors))
67:     total_parse_errors = base_stats.parse_errors + head_stats.parse_errors
68:     status: Literal["ok", "partial"] = "partial" if total_parse_errors > 0 else "ok"
69: 
70:     new_layer_violations = sum(1 for f in findings if f.category in ("AR2_layer_violation", "AR6_bypass"))
71: 
72:     metrics = {
73:         "edges_added": float(len(graph_delta.added)),
74:         "edges_removed": float(len(graph_delta.removed)),
75:         "cycles_added": float(len(findings_for_cycles := [f for f in findings if f.category == "AR1_cycle"])),
76:         "new_layer_violations": float(new_layer_violations),
77:         "max_blast_ratio": round(max_blast_ratio, 6),
78:         "unresolved_imports": float(head_stats.unresolved_imports),
79:         "unresolved_dynamic_imports": float(head_stats.unresolved_dynamic_imports),
80:         "modules_base": float(g_base.number_of_nodes()),
81:         "modules_head": float(g_head.number_of_nodes()),
82:         "parse_errors": float(total_parse_errors),
83:         "files_skipped": float(head_index.files_skipped),
84:         "degraded_mode": 1.0 if degraded_mode else 0.0,
85:     }
...
88:     return AgentReport(
89:         agent="dependency",
90:         status=status,
91:         findings=findings,
92:         metrics=dict(sorted(metrics.items())),
93:         errors=errors,
94:     )
```
- **Line 70:** Notice `"new_layer_violations"` counts both `AR2_layer_violation` and `AR6_bypass`.
- **Line 92:** Sorts `metrics` keys alphabetically for deterministic JSON output.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_layers_agent.py -k "partial_status"
```
Expected behavior: breaking syntax in `head/src/pkg/a.py` returns `status="partial"`, `parse_errors=1.0`, non-empty `errors`, and identical JSON across two calls.

### 5. What would break if we removed it
If `analyze_dependencies` opened `.env` or called Ollama directly inside `agent.py`, it would crash immediately inside the `--network none` Docker container and violate D8 + Invariant 1.

### 6. Honest weaknesses
- While `analyze_dependencies` is functionally pure, `parse.py` uses an internal module-level `_PARSE_CACHE` dict in RAM (a benign memoization detail, though tests modifying parser internals call `clear_parse_cache()`).

### 7. Defense line
*"`analyze_dependencies` is a pure deterministic function taking read-only paths and returning a sorted `AgentReport`, which lets the exact same code run identically in-process or inside a networkless Docker container."*

---

## 2. Sandbox Registry, `prreview deps` CLI, and the 13-Branch Exit Test

### 1. In plain words + analogy
Connecting the Dependency Analyst to Docker and the terminal took just two small wires (recapping [07-sandbox.md](07-sandbox.md)):
1. **`AGENT_REGISTRY` (`src/prreview/sandbox_entry.py`, lines 24–26):** registers `"dependency": analyze_dependencies`. Inside Docker, `sandbox_entry.py` reads `PRContext` JSON from `STDIN`, passes `/work/architecture.yaml` if present, runs `analyze_dependencies(pr, config_arg)`, and writes `AgentReport` JSON to `STDOUT`.
2. **`prreview deps` (`src/prreview/cli.py`, lines 116–197):** ingests `--repo`, `--base`, `--head`, calls `run_agent_sandboxed("dependency", pr, config_path=config, settings=settings)`, logs a summary to `STDERR`, prints `AgentReport` JSON to `STDOUT`, and cleans up worktrees if `--cleanup` is passed.
3. **Docker vs None parity:** `run_agent_sandboxed` stamps `metrics["sandboxed"] = 1.0` (Docker) or `0.0` (`none`). Everything else in `AgentReport`—findings, IDs, metrics, order—is **byte-for-byte identical** (`test_dependency_toy_repo.py` lines 174–178)!

**Analogy:** `AGENT_REGISTRY` is an **electrical socket** built in Phase 1.5; Phase 2 simply plugged the Dependency Analyst lamp into `"dependency"`, so it runs equally well on home power (`--mode none`) or an isolated generator (`--mode docker`).

### 2. Why THIS project needs it
- **Phase 2 Exit Test (`docs/ROADMAP.md`):** *"100% of planted AR1 and AR2/AR6 regressions found on toy repos, 0 on clean branches."*
- **Testing rule (`04-testing-and-evaluation.md`):** Unit tests + CLI tests + `@pytest.mark.docker` tests prove every branch works both on host and in container.

### 3. Why each of the 13 toy branches produces its exact category (`tests/test_dependency_toy_repo.py`, lines 19–33)

| Toy Branch | Dependency Analyst Output | Why |
|---|---|---|
| `regress/ar1-cycle` | `{"AR1_cycle"}` | `orders -> notifications` closes loop inside `application` layer (`orders` blast ratio `1/28 = 0.036 <= 0.30`). |
| `regress/ar2-layer-violation` | `{"AR2_layer_violation"}` | `domain.pricing -> services.billing` goes upward (`2 -> 1`, blast ratio `<= 0.25`). |
| `regress/ar6-bypass` | `{"AR6_bypass"}` | `api.routes -> db.repository` skips `application` and `domain` (`0 -> 3`). |
| `regress/ar3-coupling` | `{"AR3_coupling"}` | `api.serializers` adds 10 internal imports (`10 > max_new_fanout=8`, instability shifts `0.0 -> 1.0` with 10 edges). |
| `regress/ar4-blast-radius` | `{"AR4_blast_radius"}` | `db.connection` has 15/28 = `0.5357` dependents (`> 0.30`, `< 0.6` -> `"medium"`), zero added edges. |
| `regress/ar5-god-module` | `set()` (empty) | Only adds a function inside `services.reporting`; `AR5` detector is deferred; blast ratio `0.0 <= 0.30`. |
| `regress/ar7-api-break` | `set()` (empty) | Renames a function inside `domain.pricing`; `AR7` detector is deferred; blast ratio `<= 0.25`. |
| `regress/sec-sql-injection` | `set()` (empty) | Security SQL issue (Phase 3), no new imports, `db.repository` blast ratio `<= 0.25`. |
| `regress/sec-secret` | `set()` (empty) | Hard-coded secret (Phase 3), no new internal imports, `clients.http_client` blast ratio `<= 0.25`. |
| `harmless/rename-local-var` | `set()` (empty) | Local variable edit only (`0` edge changes, low blast ratio). |
| `harmless/reformat` | `set()` (empty) | Formatting edit only (`0` edge changes, `0` blast ratio). |
| `harmless/docstring` | `set()` (empty) | Docstring edit only (`0` edge changes, low blast ratio). |
| `harmless/same-layer-import` | `set()` (empty) | `cli.runner -> cli.formatters` stays within `interface` layer (`0 -> 0`), `1` edge (`< 8`). |

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_toy_repo.py
```
Expected behavior: passes both `test_dependency_analyst_exit_test_all_13_toy_branches` and `test_cli_deps_json_output_and_error_handling` in seconds (and `pytest -m docker -k dependency` runs the full 13-branch Docker parity test when Docker is running).

### 5. What would break if we removed it
Without `test_dependency_toy_repo.py` checking `docker_norm.model_dump_json() == none_report.model_dump_json()`, subtle differences between host Python 3.11+ and container Python 3.14.4 (or path leaks like `/work/head`) could silently break container parity.

### 6. Honest weaknesses
- Look at `cli.py` line 180 (`prreview deps`): if `--config` is passed explicitly from *outside* `PRREVIEW_WORKDIR`, `run_agent_sandboxed` mounts it at `/work/architecture.yaml` in Docker mode—and if `--config` is omitted, `agent.py` looks for `<base_dir>/architecture.yaml`. Both work, though note in Phase 1.5 `_validate_config_mount` only blocks `.env`, `docker.sock`, `.ssh`, and symlinks.

### 7. Defense line
*"Every single one of the 13 toy branches produces its exact expected category set—with zero false positives on the 4 harmless branches—and yields byte-identical JSON in both `--mode none` and `--mode docker`."*

---

## 3. The Two Fixes at the End of Phase 2 (Commit `1e160c0`)

When running all 13 toy branches inside Docker back-to-back (`test_docker_dependency_analyst_all_13_toy_branches`), two real-world engineering bugs showed up and were fixed in commit `1e160c0`.

### Fix (a): The Docker Container Removal Race (`src/prreview/sandbox.py`, lines 300–330)

1. **In plain words + analogy:**
   Our `docker run` command passes **`--rm`** (meaning: *"Docker daemon, automatically delete this container as soon as it stops"*). Meanwhile, on timeout or output-cap overrun, `_run_popen_capped` kills the `docker run` client and calls `_remove_container(name)`, which runs **`docker rm -f <name>`** (meaning: *"force-kill and delete now"*).
   The race: killing `docker run` already told the daemon to start deleting the `--rm` container in the background! When `_remove_container` immediately ran `docker rm -f` **once**, Docker replied *"Removal In Progress"* and returned non-zero. Then the test checked `docker ps -aq` milliseconds later and still saw the half-deleted container, failing flakily!
   **Analogy:** Asking a waiter to clear a table (`--rm`), then immediately yelling *"Clear that table right now!"* (`docker rm -f`) while they are already walking away with the plates—and failing inspection because one plate hasn't reached the kitchen sink yet.

2. **The real code (`src/prreview/sandbox.py`, lines 300–330):**
```python
300: def _remove_container(container_name: str) -> None:
301:     deadline = time.monotonic() + 10.0
302:     while time.monotonic() < deadline:
303:         try:
304:             rm_proc = subprocess.run(["docker", "rm", "-f", container_name], ...)
313:             if rm_proc.returncode == 0 or "No such container" in rm_proc.stderr:
314:                 return
315:             # Wait briefly if `--rm` already triggered asynchronous removal on the daemon.
316:             ps_proc = subprocess.run(
317:                 ["docker", "ps", "-aq", "--filter", f"name=^/{container_name}$"],
...
325:             if ps_proc.returncode == 0 and not ps_proc.stdout.strip():
326:                 return
327:             time.sleep(0.2)
```
   Now `_remove_container` polls up to 10 seconds: if `docker rm -f` succeeds or says `"No such container"`, it returns; if removal is still in progress, it checks exact container name `^/<name>$` via `docker ps -aq` every `0.2s` until the container actually disappears!

### Fix (b): The `Dockerfile.sandbox` Layer-Cache Fix (`docker/Dockerfile.sandbox`, lines 1–22)

1. **In plain words + analogy:**
   Docker builds images top-to-bottom in cached **layers**. If line 3 changes, Docker **invalidates the cache for line 3 and every line below it**.
   Before `1e160c0`, lines 3–5 were `ARG SANDBOX_HASH` and `LABEL org.prreview.sandbox_hash="${SANDBOX_HASH}"`—**above** `RUN pip install -r requirements.sandbox.txt`! Because `SANDBOX_HASH` hashes every `.py` file in `src/`, editing *one line* in `layers.py` changed `SANDBOX_HASH` at line 3, forcing Docker to throw away the `pip install` cache and reinstall all 78 packages (including `semgrep`, taking ~3 minutes) on every rebuild!
   **Analogy:** Painting the house number on the concrete foundation *before* pouring the walls: whenever you repaint the house number, you had to tear down and rebuild the entire house! Putting the house number plaque on **last** lets you swap the plaque in 2 seconds.

2. **The real code (`docker/Dockerfile.sandbox`, lines 6–22):**
```dockerfile
 6: COPY docker/requirements.sandbox.txt /tmp/requirements.sandbox.txt
 7: RUN pip install --no-cache-dir -r /tmp/requirements.sandbox.txt \
 8:     && rm -f /tmp/requirements.sandbox.txt
10: COPY src/ /app/src/
...
20: ARG SANDBOX_HASH=unknown
21: LABEL org.prreview.sandbox="1" \
22:       org.prreview.sandbox_hash="${SANDBOX_HASH}"
```
   Moving `ARG SANDBOX_HASH` and `LABEL` to lines 20–22 (at the **very bottom**) means `RUN pip install` only runs when `requirements.sandbox.txt` changes—routine `src/` edits rebuild in seconds!

3. **Try it (inspect commit `1e160c0`):**
```bash
git show 1e160c0 -- docker/Dockerfile.sandbox src/prreview/sandbox.py
```
Expected output: shows `ARG SANDBOX_HASH` + `LABEL` moved from top to bottom of `Dockerfile.sandbox`, and the 10-second polling loop added to `_remove_container`.

4. **Defense line:**
*"At the end of Phase 2 we fixed two real Docker engineering issues: polling asynchronous `--rm` container removal so timeouts never flake, and moving `ARG SANDBOX_HASH`/`LABEL` to the bottom of `Dockerfile.sandbox` so code edits keep the heavy `pip install` layer cached."*

---

## 4. SWE-bench Smoke Check, `AR4` Noise on Bugfixes, and Data Contamination

### 1. What happened on the 2-triple smoke check
At the close of Phase 2 (`docs/PROGRESS.md` line 25), the Dependency Analyst was tested in **degraded mode** (real repos have no `architecture.yaml`) on **2 real SWE-bench bugfix PRs** from `data/swe-bench/triples.json`:
- **`mwaskom__seaborn-2848`**: `0` edges added, `0` cycles, **triggered `AR4_blast_radius` at ratio `0.39`** (`> 0.30` threshold -> `"medium"`).
- **`pallets__flask-5063`**: `0` edges added, `0` cycles, **triggered `AR4_blast_radius` at ratio `0.82`** (`>= 0.60` -> `"high"`).

### 2. Why `AR4` behaves like that on real bugfixes (in plain words)
Bugfix PRs in mature libraries like Flask or Seaborn rarely add new module imports (`edges_added == 0`). Instead, they fix a bug inside a **core file** (like Flask's central app/CLI module) that 40%–80% of the library naturally imports! Because `_detect_blast_radius` triggers whenever `len(ancestors(g_head, changed_modules)) / N > 0.30`—**even when zero imports changed**—it fires `AR4` on routine bugfixes.

### 3. Why we did NOT tune thresholds on SWE-bench yet (**Data Contamination**)
**Data contamination** (`.agents/rules/04-testing-and-evaluation.md` & **D7**) means adjusting thresholds (`max_blast_radius_ratio`) or rules based on looking at the evaluation/test data you later report numbers on—that is **cheating** (overfitting to your benchmark).
- Instead, we logged the observation honestly and **deferred any tuning decision** (such as raising `max_blast_radius_ratio` or requiring `edges_added > 0` / high-risk changes) until we tune strictly on the frozen **DEV split on Dec 10–11** (`docs/ROADMAP.md`), keeping TEST and SWE-bench untouched until final evaluation!

### 4. Defense line
*"On our 2-triple SWE-bench smoke check (`seaborn-2848` at 0.39 and `flask-5063` at 0.82), `AR4` fired on core bugfix edits with zero edge changes—we deliberately refused to tune thresholds on SWE-bench to avoid data contamination, deferring calibration to the Dec 10–11 DEV split."*

---

## 5. Honest Weaknesses of the Entire Dependency Analyst

Keep this checklist ready if your professor probes limitations during the defense:
1. **Static imports only (dynamic imports invisible):** `__import__` and `importlib.import_module` calls are counted (`unresolved_dynamic_imports`), never resolved into graph edges; aliased calls like `from importlib import import_module` are missed.
2. **`AR4` false positives on bugfixes:** Triggering purely on `blast_radius > 0.30` without checking whether public APIs or edges changed flags core bugfixes in mature libraries (`0.39` on seaborn, `0.82` on flask).
3. **File/module-level granularity:** Edges connect whole `.py` files (`u -> v`), not individual functions/classes—two independent functions inside two files can look like a module cycle.
4. **Toy-repo bias:** `myapp` has 20 code modules (28 with `__init__.py`), absolute imports only, no `TYPE_CHECKING` blocks, and no `legacy` regression branch—which is why SWE-bench checks and mutation injections (Phase 5) are essential.
5. **Unresolved absolute typos tagged `third_party`:** In `resolve.py`, an unknown relative import becomes `"unresolved"`, whereas a misspelled absolute import (`from myapp_typo import x`) falls into `_classify_external` as `"third_party"`.
6. **In-process parse cache only & YAML size:** `_PARSE_CACHE` lives in RAM per container run (not shared across separate Docker calls), and `load_architecture_config` lacks a `MAX_FILE_BYTES` cap.
7. **Deterministic only in Phase 2:** `AgentReport.explanation` is `""` and `latency_s` is `0.0` until the LLM explainer (Phase 3/4) and `@traced()` wrapper (Phase 4) are wired in.

---

## Check Questions (Answers at the bottom)

1. In commit `1e160c0`, why did moving `ARG SANDBOX_HASH` and `LABEL` from the top of `Dockerfile.sandbox` to the bottom drop rebuild times from ~3 minutes to seconds?
2. Why did `_remove_container` need a polling loop checking `docker ps -aq --filter name=^/<name>$` instead of running `docker rm -f` just once?
3. Why did `AR4_blast_radius` trigger on `seaborn-2848` (0.39) and `flask-5063` (0.82) even with `0` added edges, and why didn't we immediately raise `max_blast_radius_ratio` to `0.90`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Docker caches build layers top-to-bottom and invalidates every layer below a changed instruction. Previously, `SANDBOX_HASH` changed whenever any `.py` file in `src/` changed, which sat *above* `RUN pip install` and forced Docker to reinstall all 78 packages (including `semgrep`). Moving `ARG`/`LABEL` to the bottom keeps the `pip install` layer cached.
2. Because `docker run --rm` already asks the Docker daemon to delete the container asynchronously when killed. Running `docker rm -f` immediately once can fail with `"Removal In Progress"`, leaving the container visible in `docker ps` milliseconds later. Polling up to 10s waits cleanly until the daemon finishes removing it.
3. Bugfixes in libraries often edit core files imported by many modules (`ancestors / N > 0.30`), and `_detect_blast_radius` runs on `changed_modules` even when `edges_added == 0`. We refused to tune thresholds directly on SWE-bench to avoid **data contamination** (tuning on evaluation data); calibration belongs strictly on the DEV split (Dec 10–11).

</details>
