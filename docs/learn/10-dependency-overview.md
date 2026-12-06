# Part 10 — Phase 2 Overview: Architectural Regressions & the Dependency Analyst

In Phase 1, we learned how `prreview ingest` checks out `base` and `head` folders safely. In **Phase 2**, we built the **Dependency Analyst** (`src/prreview/agents/dependency/`): a purely deterministic engine that reads the entire codebase in both folders, draws two dependency maps, and catches **structural damage** that a normal code diff cannot see.

---

## 1. What an Architectural Regression Is (and Why a Diff Cannot Show It)

### 1. In plain words + analogy
An **architectural regression** is not a syntax bug or a crash on one line—it is a **structural mistake** in how modules connect to each other (for example, creating a circular import loop, making a database module import a web route, or turning one file into a tangled hub).

Why can't a normal `git diff` show it? Look at the toy branch `regress/ar1-cycle`. The entire PR diff is **one single added line** in `src/myapp/services/orders.py`:
```python
from myapp.services.notifications import notify_order
```
Looking only at `orders.py`, that line looks completely harmless! You only see the **cycle** (`orders -> notifications -> orders`) when you also read `notifications.py`—a file that **was never touched in the PR** and does not appear in the diff at all.

```
What `git diff` sees:
  orders.py:  + from myapp.services.notifications import notify_order   (looks harmless!)

What the WHOLE repo graph sees:
  [orders.py]  ---(added by PR)--->  [notifications.py]
       ^                                     |
       +---------(already existed!)----------+
  ==> NEW DEPENDENCY CYCLE (AR1)!
```

**Analogy:** Imagine approving a new one-way street sign on Street A just by looking at Street A's blueprint. You only discover you created an inescapable roundabout trap (`A -> B -> A`) when you look at the **whole city map**, including Street B which nobody edited today.

### 2. Why THIS project needs it
- **Project core problem (`docs/PROJECT_SPEC.md` §1):** LLMs reviewing raw diffs (baseline **B0**) miss multi-hop cycles and layer violations because untouched files are missing from the diff.
- **Design Invariant 1:** Graph edges, cycles, and layer violations are 100% measurable—code computes them deterministically without asking an LLM.
- **Course link:** Ch. 1 & Ch. 3 (deterministic tools supply global context that raw text prompts lack).

### 3. The real code (`tests/fixtures/toy_repo.py`, lines 452–472; `src/prreview/agents/dependency/metrics.py`, lines 139–144)
```python
# tests/fixtures/toy_repo.py (the 1 added import on regress/ar1-cycle)
462: from myapp.services.notifications import notify_order
```
And how `metrics.py` catches it across the whole graph:
```python
# src/prreview/agents/dependency/metrics.py
139:     new_cycles: list[CycleWitness] = []
140:     for u, v in added:
141:         if g_head.has_node(u) and g_head.has_node(v) and nx.has_path(g_head, v, u):
142:             witness = nx.shortest_path(g_head, v, u) + [v]
```
- **Line 140:** Loops over every newly added edge `(u, v)` (`orders -> notifications`).
- **Line 141:** Asks NetworkX: *"In the full `head` graph, is there already a path back from `v` (`notifications`) to `u` (`orders`)?"*
- **Line 142:** If yes, `shortest_path` traces the exact loop across untouched modules!

### 4. Try it
See the tiny 1-line diff on `regress/ar1-cycle` yourself in `/tmp`:
```bash
python3 scripts/make_toy_repo.py /tmp/toy-p10
git -C /tmp/toy-p10/repo diff main..regress/ar1-cycle
rm -rf /tmp/toy-p10
```
Expected behavior: the diff shows only `src/myapp/services/orders.py` adding `from myapp.services.notifications import notify_order`—with zero mention of `notifications.py` importing `orders.py`!

### 5. What would break if we removed it
If we only scanned changed files in the diff instead of building the full-repository import graph (ablation **A4** in `docs/EVALUATION.md`), `orders -> notifications` would never connect back to `notifications -> orders`, giving **0% recall** on `AR1` cycles.

### 6. Honest weaknesses
- Reading every `.py` file in `base` and `head` is slower than reading just the diff (though the SHA-256 parse cache keeps repeated parses fast).

### 7. Defense line
*"A diff only shows local edits, whereas architectural regressions like cycles and blast-radius spikes are global properties of the whole dependency graph—that is why we parse all modules in `base` and `head`."*

---

## 2. The Closed Taxonomy: `AR1`–`AR8` (Implemented vs Deferred)

### 1. In plain words + analogy
To avoid vague opinions like *"this code feels messy"*, **Decision D5** freezes a **closed taxonomy** of 8 Architectural Regressions (`AR1`–`AR8`). A category is allowed in the taxonomy **only if a non-LLM rule detects it**. In our 2-week MVP, Phase 2 implements **5** graph-based detectors and explicitly **defers 3** to future work.

| ID | Name | Plain-language meaning | Status in Phase 2 |
|---|---|---|---|
| **AR1** | New dependency cycle | A new circular loop (`A -> B -> A`) created by an added import | **Implemented** |
| **AR2** | Layer violation | Lower layer imports upper layer (e.g., `domain -> services`), or hits a `forbidden` rule | **Implemented** |
| **AR6** | Cross-boundary shortcut | Upper layer jumps straight over middle layer(s) (e.g., `interface -> infrastructure`) | **Implemented** |
| **AR3** | Coupling increase / hub | One module adds too many outgoing/incoming imports or shifts instability sharply | **Implemented** |
| **AR4** | Blast-radius explosion | Editing a module whose change ripples to a large share (`> 30%`) of all modules | **Implemented** |
| **AR5** | God module | One huge file/function doing too many unrelated jobs (needs LLM judgment) | *Deferred* |
| **AR7** | Public API break | Changing/renaming a public function signature with un-updated callers | *Deferred* |
| **AR8** | New infrastructure dep | Adding a new external library in `pyproject.toml`/`requirements.txt` | *Deferred* |

**Analogy:** Think of a building inspection checklist: the structural engineer checks load paths, circular pipes, and forbidden shortcuts (`AR1, AR2, AR3, AR4, AR6`), and clearly marks interior remodeling (`AR5, AR7, AR8`) as *"out of scope for this 2-week inspection."*

### 2. Why THIS project needs it
- **Decisions D5 & D10:** Keeps the 2-week scope achievable before `2026-12-14` while leaving `AR5_god_module`, `AR7_api_break`, and `AR8_new_infra_dep` in `schemas.py` so schemas never break later (`docs/PROJECT_SPEC.md` §2).
- **Invariant 1:** Every implemented `AR` type is 100% deterministic.

### 3. The real code (`src/prreview/agents/dependency/layers.py`, lines 377–416)
```python
377: def detect_dependency_regressions(
...
393:     findings: list[Finding] = []
394:     findings.extend(_detect_cycles(graph_delta, g_head, head_index, config.layers))
395:     if not degraded_mode:
396:         findings.extend(_detect_layer_and_bypass(graph_delta, g_head, head_index, config))
397:     findings.extend(_detect_coupling(graph_delta, g_head, head_index, config.thresholds))
398:     blast_findings, max_blast_ratio = _detect_blast_radius(
399:         g_head, head_index, changed_modules, config.thresholds
400:     )
401:     findings.extend(blast_findings)
```
- **Lines 394–400:** Calls the 5 implemented detectors (`AR1`, `AR2`/`AR6` when `architecture.yaml` exists, `AR3`, `AR4`). Notice `AR5`, `AR7`, and `AR8` have no detector functions here.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_toy_repo.py -k "exit_test"
```
Expected behavior: verifies all 13 toy branches—`AR1`, `AR2`, `AR6`, `AR3`, `AR4` match cleanly, while `regress/ar5-god-module` and `regress/ar7-api-break` return `set()` (empty findings) because their detectors are deferred!

### 5. What would break if we removed it
Without a closed, scope-bounded taxonomy:
- Every analyst could invent random labels (`"bad_style"`), breaking evaluation metrics (per-type F1) and risking missed deadlines by chasing `AR5`/`AR7`/`AR8`.

### 6. Honest weaknesses
- A real PR that renames a widely used public function (`AR7`, like `regress/ar7-api-break`) or adds a giant God function (`AR5`) passes the Dependency Analyst silently with `0` findings right now.

### 7. Defense line
*"We froze a closed taxonomy (`AR1`–`AR8`) where every category requires a deterministic signal, and in our 2-week scope we implemented the five graph-based regressions (`AR1`, `AR2`, `AR3`, `AR4`, `AR6`) while leaving `AR5`/`AR7`/`AR8` explicitly deferred."*

---

## 3. The Complete Dependency Analyst Pipeline (One Diagram)

### 1. In plain words + analogy
`analyze_dependencies(pr, config_path)` (`src/prreview/agents/dependency/agent.py`) connects five focused modules in a straight deterministic pipeline:

```
PRContext (base_dir, head_dir, changed_files, file_details)
   |
   +--> [1. Config]  layers.load_architecture_config(<base_dir>/architecture.yaml)
   |                   (if missing -> degraded_mode=True, cycles/coupling/blast only)
   v
   +--> [2. Index]   resolve.build_module_index(base_dir)  &  (head_dir)
   |                   (maps dotted names like "myapp.db.connection" <-> file paths)
   v
   +--> [3. Parse]   parse.parse_worktree_file(...)  via tree-sitter (SHA-256 cached)
   |                   (extracts RawImport: level, module, line, typing_only, lazy)
   v
   +--> [4. Resolve] resolve.resolve_imports(...) -> internal | stdlib | third_party | unresolved
   |
   v
   +--> [5. Graphs]  metrics.build_graph(...) -> g_base, g_head  (u -> v means u imports v)
   |                   (excludes typing_only and self-edges)
   v
   +--> [6. Compare] metrics.delta(g_base, g_head, rename_map)
   |                   (relabels renamed modules first, computes added/removed/new_cycles)
   v
   +--> [7. Detect]  layers.detect_dependency_regressions(...) -> AR1, AR2, AR6, AR3, AR4
   |
   v
AgentReport (agent="dependency", status="ok"|"partial", findings, metrics, errors)
```

**Analogy:** An **assembly line for inspecting two cars (`base` and `head`)**: inventory every part (`resolve`), scan wiring blueprints (`parse`), draw two wiring diagrams (`build_graph`), align any renamed labels (`rename_map`), compare diagrams (`delta`), and print a checklist of newly introduced hazards (`detect`).

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** Small focused modules (`parse.py`, `resolve.py`, `metrics.py`, `layers.py`, `agent.py`), each easy to unit-test and defend separately.
- **Invariant 1 & Decision D8:** Zero LLM calls and zero execution of analysed code; runs identically inside Docker (`sandbox_entry.py`) or in-process (`--mode none`).

> **Docs vs Code note:** `docs/PROJECT_SPEC.md` §3 & §7 (lines 48 & 209) describe the Dependency Analyst as having deterministic tools *plus* an LLM explainer call (`{items:[{id, intentional, severity, explanation, suggestion}]}`). At Phase 2 (`1e160c0`), `analyze_dependencies` is **100% deterministic only**—the LLM explainer is left for Phase 3/4, so `explanation` is `""` and `tokens_in`/`tokens_out` are `0`.

### 3. The real code (`src/prreview/agents/dependency/agent.py`, lines 43–65)
```python
43:     roots = config.source_roots or None
44:     base_index = build_module_index(base_dir, roots)
45:     head_index = build_module_index(head_dir, roots)
46: 
47:     g_base, base_stats = build_graph(base_dir, base_index)
48:     g_head, head_stats = build_graph(head_dir, head_index)
49: 
50:     rename_map = rename_map_from_pr(pr, base_index, head_index)
51:     graph_delta = delta(g_base, g_head, rename_map=rename_map)
52: 
53:     changed_modules = sorted(
54:         {head_index.relpath_to_module[p] for p in pr.changed_files if p in head_index.relpath_to_module}
55:     )
56: 
57:     findings, max_blast_ratio = detect_dependency_regressions(
58:         graph_delta, g_head, head_index, changed_modules, config, degraded_mode=degraded_mode
59:     )
```
Every stage maps 1-to-1 to the diagram above in just 16 lines of clean glue code!

### 4. Try it
See Section 4 below for the full live `prreview deps --mode none` command!

### 5. What would break if we removed it
If any stage were skipped (for instance, skipping `rename_map_from_pr` at line 50), renaming a file would make every existing edge on that module look brand-new in `head`, flooding the PR with false `AR2`/`AR3`/`AR6` alerts.

### 6. Honest weaknesses
- Runs purely statically at the **module (file) level**, not the individual function/class level—so two functions in different files importing each other's modules counts as a cycle even if the functions themselves never call each other in a loop.

### 7. Defense line
*"The Dependency Analyst is split into five clean stages—config, index, tree-sitter parse, resolution, and NetworkX delta/detection—making each piece independently testable and easy to run inside our ephemeral Docker sandbox."*

---

## 4. Worked Story: Running `prreview deps --mode none` on `regress/ar1-cycle`

### 1. In plain words + analogy
Suppose you run `prreview deps` against the toy repo comparing `main` (`base`) to `regress/ar1-cycle` (`head`), using `--mode none` so it runs directly in Python without starting Docker. First `cli.py` calls `ingest_local()` to check out `base` and `head`, then calls `run_agent_sandboxed("dependency", ...)` which calls `analyze_dependencies()`, and prints one validated `AgentReport` JSON to `STDOUT`.

Here is the **exact JSON structure** produced (with every field explained right underneath):

```json
{
  "agent": "dependency",
  "status": "ok",
  "findings": [
    {
      "id": "AR1_cycle:e20a4982ad6d1cf0",
      "agent": "dependency",
      "category": "AR1_cycle",
      "title": "New dependency cycle involving myapp.services.orders -> myapp.services.notifications",
      "severity": "medium",
      "confidence": 0.95,
      "location": {
        "path": "src/myapp/services/orders.py",
        "start_line": 7,
        "end_line": 7
      },
      "evidence": [
        {
          "tool": "networkx",
          "kind": "cycle",
          "data": {
            "added_edges": [
              ["myapp.services.orders", "myapp.services.notifications"]
            ],
            "cycle_nodes": [
              "myapp.services.notifications",
              "myapp.services.orders"
            ],
            "cycle_path": [
              "myapp.services.notifications",
              "myapp.services.orders",
              "myapp.services.notifications"
            ]
          }
        }
      ],
      "explanation": "",
      "suggestion": null,
      "introduced_by_pr": true
    }
  ],
  "metrics": {
    "cycles_added": 1.0,
    "degraded_mode": 0.0,
    "edges_added": 1.0,
    "edges_removed": 0.0,
    "files_skipped": 0.0,
    "max_blast_ratio": 0.035714,
    "modules_base": 28.0,
    "modules_head": 28.0,
    "new_layer_violations": 0.0,
    "parse_errors": 0.0,
    "sandboxed": 0.0,
    "unresolved_dynamic_imports": 0.0,
    "unresolved_imports": 0.0
  },
  "errors": [],
  "tokens_in": 0,
  "tokens_out": 0,
  "latency_s": 0.0
}
```

### 2. Every single field explained in beginner language
- **`agent`: `"dependency"`** — identifies which of the 3 analysts produced this report.
- **`status`: `"ok"`** — every Python file parsed with zero syntax/read errors (`"partial"` appears if any file had a syntax or read error).
- **`findings` (1 item):**
  - **`id`: `"AR1_cycle:e20a4982ad6d1cf0"`** — deterministic SHA-256 fingerprint of `(category, location, cycle_nodes)` so reruns always produce the same ID.
  - **`category`: `"AR1_cycle"`** — closed taxonomy category.
  - **`title`** — human-readable summary generated by code (`orders -> notifications`).
  - **`severity`: `"medium"`** — why `"medium"` instead of `"high"`? Because both modules sit inside the same package (`myapp.services`) and the same layer (`application`). Cross-package or cross-layer cycles get `"high"` (`layers.py` line 163).
  - **`confidence`: `0.95`** — default high confidence for a static runtime import cycle (`0.70` if lazy or package-init).
  - **`location`** — exact file and line (`orders.py`, line `7`) where the new import was added.
  - **`evidence`** (`min_length=1`, Invariant 2):
    - `tool: "networkx"`, `kind: "cycle"`.
    - `added_edges`: the PR's new edge `[orders, notifications]`.
    - `cycle_nodes`: sorted list of all modules trapped in the loop.
    - `cycle_path`: the actual closed loop `notifications -> orders -> notifications` returned by `shortest_path(g_head, v, u) + [v]`.
  - **`explanation`: `""` & `suggestion`: `null`** — empty for now because the LLM explainer comes in Phase 3/4.
  - **`introduced_by_pr`: `true`** — confirmed new in `head` (absent in `base`).
- **`metrics` (all 13 numbers, sorted alphabetically):**
  - `cycles_added`: `1.0` new cycle finding; `edges_added`: `1.0`; `edges_removed`: `0.0`.
  - `degraded_mode`: `0.0` because `architecture.yaml` was found in `base_dir`.
  - `files_skipped`: `0.0` skipped under `src/`.
  - `max_blast_ratio`: `0.035714` (`1 / 28`: only `myapp.services.notifications` imports `orders.py` out of `28` indexed modules including 8 `__init__.py` packages).
  - `modules_base` / `modules_head`: `28.0` modules (`20` `.py` files + `8` `__init__.py` files under `src/myapp/`).
  - `new_layer_violations`: `0.0` (both modules are in `application`, so no `AR2` or `AR6`).
  - `parse_errors`, `unresolved_imports`, `unresolved_dynamic_imports`: all `0.0`.
  - `sandboxed`: `0.0` because we passed `--mode none` (in Docker mode, this is `1.0`).
- **`errors`: `[]`**, **`tokens_in` / `tokens_out`: `0`** (zero LLM tokens!), **`latency_s`: `0.0`**.

### 3. Try it
```bash
source ~/.venvs/prreview/bin/activate
python3 scripts/make_toy_repo.py /tmp/toy-p10
BASE=$(git -C /tmp/toy-p10/repo rev-parse main)
HEAD=$(git -C /tmp/toy-p10/repo rev-parse regress/ar1-cycle)
prreview deps --repo /tmp/toy-p10/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
rm -rf /tmp/toy-p10
```
Expected behavior: prints the exact `AgentReport` JSON above to `STDOUT`, logs `INFO prreview.cli: Dependency analysis status=ok findings=1 edges_added=1` and a `WARNING` about `--mode none` to `STDERR`, and cleans up worktrees (`--cleanup`).

### 4. What would break if we removed it
Without structured `Evidence` and `metrics` inside `AgentReport`:
- The Verifier (Phase 4) wouldn't know *which* edge or `cycle_path` to re-check, and the Synthesizer couldn't verify finding IDs or compute code-based scores.

### 5. Honest weaknesses
- `AgentReport.latency_s` stays `0.0` inside `analyze_dependencies()` itself (`agent.py` does not time itself—`@traced()` in Phase 4 will record node duration).

### 6. Defense line
*"Every finding returned by `prreview deps` carries machine-checkable `networkx` evidence, an exact line location, a deterministic SHA-256 ID, and zero LLM tokens."*

---

## 5. "Delta Only": Judging What the PR Changes, Not Old Debt

### 1. In plain words + analogy
Old repositories almost always have messy pre-existing shortcuts or old cycles. If our reviewer flagged every old flaw in the repo on every 5-line PR, developers would ignore the tool completely. **Design Invariant 3 (Delta-only judgment)** guarantees we build **two graphs** (`g_base` and `g_head`), align renamed files (`rename_map`), and **only judge edges and cycles that are NEW in `head`**.

```
In myapp's `main` (already in base!):
  services/orders.py (layer 1) ---> db/repository.py (layer 3)   [existing layer skip]
  api/routes.py      (layer 0) ---> domain/models.py (layer 2)   [existing layer skip]

PR adds 1 docstring to notifications.py (`harmless/docstring`):
  g_head edges - g_base edges = EMPTY SET!
  ==> 0 findings! Pre-existing shortcuts in base are NEVER blamed on this PR.
```

**Analogy:** When a home inspector checks a newly built kitchen extension, they check whether **the new pipes leak**—they do not fail the kitchen permit because the 1980s garage next door has peeling paint.

### 2. Why THIS project needs it
- **Design Invariant 3:** *"Judge a PR on its delta (base vs head), never on pre-existing debt."*
- **Real-world scale (SWE-bench):** Without delta-only filtering, scanning `flask` or `seaborn` would dump dozens of pre-existing cross-module imports on an innocent 3-line bugfix PR.

### 3. The real code (`src/prreview/agents/dependency/metrics.py`, lines 134–140; `layers.py`, line 209)
```python
# metrics.py
134:     base_edges = set(relabeled_base.edges)
135:     head_edges = set(g_head.edges)
136:     added = tuple(sorted(head_edges - base_edges))
```
```python
# layers.py
209:     for u, v in sorted(graph_delta.added):
```
Both `AR1` cycles and `AR2`/`AR6` layer checks iterate **strictly over `graph_delta.added`** (`head_edges - base_edges`)—never over all of `g_head.edges`.

### 4. Try it
Test on `harmless/docstring` (which touches `services/notifications.py`, a file that *already* imports `clients.mailer` and `domain.models` on `main`):
```bash
source ~/.venvs/prreview/bin/activate
python3 scripts/make_toy_repo.py /tmp/toy-p10
BASE=$(git -C /tmp/toy-p10/repo rev-parse main)
HEAD=$(git -C /tmp/toy-p10/repo rev-parse harmless/docstring)
prreview deps --repo /tmp/toy-p10/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
rm -rf /tmp/toy-p10
```
Expected behavior: `"findings": []` and `"edges_added": 0.0`, even though `notifications.py` has pre-existing multi-layer imports!

### 5. What would break if we removed it
If `_detect_layer_and_bypass` looped over `g_head.edges` instead of `graph_delta.added`:
- Even a 1-line docstring PR on `myapp` would report pre-existing `services -> db` and `api -> domain` shortcuts as `AR6_bypass` regressions—causing massive false positives on every single PR.

### 6. Honest weaknesses
- **One deliberate exception (`AR4` blast radius):** `_detect_blast_radius` checks the blast radius of `changed_modules` in `g_head` *even when `edges_added == 0`*, because editing a heavily-imported core file like `db/connection.py` affects many dependents even without adding new imports (we'll see how this causes noise on SWE-bench bugfixes in Part 14!).

### 7. Defense line
*"By computing both `g_base` and `g_head` and checking only `head_edges - base_edges` after renaming, we uphold Invariant 3 and never blame a PR for pre-existing architectural debt."*

---

## Check Questions (Answers at the bottom)

1. Why couldn't an LLM reading only `git diff` reliably detect the `AR1_cycle` on branch `regress/ar1-cycle`?
2. On `regress/ar1-cycle`, why is `severity` equal to `"medium"` instead of `"high"`, and why is `tokens_in` equal to `0`?
3. Look at `metrics` in the `regress/ar1-cycle` JSON output: why are `modules_base` and `modules_head` equal to `28.0` when `myapp` only has 20 code modules?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. The diff only shows 1 added line in `src/myapp/services/orders.py` (`from myapp.services.notifications import notify_order`). The reverse edge (`notifications.py -> orders.py`) already existed in an untouched file that does not appear in the diff—only a full-repository dependency graph sees the closed loop.
2. In `layers.py`, `AR1_cycle` gets `"high"` only when the cycle crosses packages or architectural layers (`len(packages) > 1 or len(layer_ids) > 1`). Both `myapp.services.orders` and `myapp.services.notifications` sit inside the same package (`myapp.services`) and the same layer (`application`), so severity is `"medium"`. `tokens_in` is `0` because Phase 2's Dependency Analyst is purely deterministic (no LLM explainer call yet).
3. `resolve.build_module_index` indexes both regular `.py` modules (20 files) and `__init__.py` package files (8 files: `myapp`, `db`, `clients`, `domain`, `services`, `api`, `cli`, `legacy`) under `src/`, giving `28` module nodes in total.

</details>
