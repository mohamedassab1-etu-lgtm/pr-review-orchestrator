# Part 12 — Import Resolution (`resolve.py`) and Dependency Graphs (`metrics.py`)

In Part 11, `tree-sitter` extracted raw text imports like `from ..domain import models` or `from myapp.services import orders`. Now we have to answer two questions: **which real module in this repository does each import refer to?** (`resolve.py`), and **what changed in the global dependency graph between `base` and `head`?** (`metrics.py`).

---

## 1. Directed Graphs from Zero & `networkx` Basics

### 1. In plain words + analogy
A **directed graph** (`DiGraph` in Python's `networkx` library) is just a collection of **nodes** (dots) connected by one-way **arrows** (**directed edges**).
In this project, our graph convention (`.agents/rules/01-design-invariants.md`) is frozen:
- Each **node** is a Python module's dotted name (e.g., `"myapp.api.routes"`).
- A **directed edge `u -> v`** means **"module `u` imports module `v`"** (`u` depends on `v`).

Look at how **`networkx.DiGraph`** stores and queries those arrows:
- `g.add_node(mod)` / `g.add_edge(u, v, line=7, lazy=False)`: adds modules and edges with metadata.
- `g.in_degree(v)` (**fan-in**): how many arrows point *into* `v` (how many modules import `v`).
- `g.out_degree(u)` (**fan-out**): how many arrows leave `u` (how many modules `u` imports).
- `nx.has_path(g, v, u)` & `nx.shortest_path(g, v, u)`: checks if you can walk along arrows from `v` back to `u`, and finds the shortest route.
- `nx.strongly_connected_components(g)` (**SCCs**): groups of nodes where *every* node can reach *every other* node (cycles!).

**Analogy:** Think of a **citation network of research papers**: an arrow `Paper A -> Paper B` means *"Paper A cites Paper B."* `Paper B`'s **in-degree** is how many papers cite it; `Paper A`'s **out-degree** is its bibliography length; and if Paper B somehow also cites Paper A, you have a **cycle**!

### 2. Why THIS project needs it
- **Decision D5 & Invariant 1:** Every architectural regression (`AR1`–`AR6`) is a mathematical property of a directed graph (`cycles`, `edges`, `degrees`, `ancestors`).
- **Standard library choice:** `networkx` is pure Python, battle-tested, and lets us verify our graph direction with simple assertions.

### 3. The real code (`tests/test_dependency_metrics.py`, lines 22–38)
```python
22: def test_ancestors_means_transitive_dependents_on_toy_graph() -> None:
23:     # Edge u -> v means `u imports v`.
24:     g: nx.DiGraph = nx.DiGraph()
25:     g.add_edge("api", "services")
26:     g.add_edge("services", "domain")
27:     g.add_edge("domain", "db")
28:     g.add_edge("cli", "services")
29: 
30:     assert blast_radius(g, ["db"]) == {"api", "cli", "services", "domain"}
31:     assert blast_radius(g, ["api"]) == set()
```
Notice how clean and explicit that 4-edge chain is: `api` and `cli` sit at the top, `db` sits at the bottom.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
python -c '
import networkx as nx
g = nx.DiGraph([("api", "services"), ("services", "domain"), ("domain", "db"), ("cli", "services")])
print("ancestors of db:", sorted(nx.ancestors(g, "db")))
print("descendants of api:", sorted(nx.descendants(g, "api")))
'
```
Expected behavior: prints `ancestors of db: ['api', 'cli', 'domain', 'services']` and `descendants of api: ['db', 'domain', 'services']`.

### 5. What would break if we removed it
Without an explicit `DiGraph` convention (`u -> v` = `u` imports `v`), flipping edge direction by accident in one file reverses `fan_in` vs `fan_out` and `ancestors` vs `descendants`, making blast radius completely backwards!

### 6. Honest weaknesses
- A `DiGraph` allows at most **one** edge between `(u, v)`. If `orders.py` imports `models.py` on line 4 *and* lazily on line 40, `DiGraph` merges them into one edge (keeping `min(line)` and `lazy = lazy_a and lazy_b`).

### 7. Defense line
*"We model the codebase as a `networkx.DiGraph` where `u -> v` means `u` imports `v`, giving us exact mathematical definitions for cycles, coupling degrees, and blast radius."*

---

## 2. `resolve.py`: Module Indexing & Import Resolution

### 1. In plain words + analogy
`resolve.py` does two jobs:
1. **`build_module_index(worktree_root, source_roots)`** walks the repo and builds a two-way dictionary mapping file paths to dotted Python names (e.g., `src/myapp/db/connection.py` <-> `"myapp.db.connection"`).
   - **Auto-detecting layout (`default_source_roots`):** If `<worktree>/src` exists (`src` layout, like `myapp` or `prreview`), it indexes under `["src"]`; otherwise it indexes from `["."]` (flat layout, like `flask` or `requests`!).
   - **`__init__.py` = the package itself:** `src/myapp/services/__init__.py` maps to `"myapp.services"` (and is added to `package_modules`, which matters for relative imports!).
   - **Exclusions:** Skips test folders (`tests`, `test`, `testing`), test files (`test_*.py`, `*_test.py`, `conftest.py`), docs/scripts/vendor/hidden folders, `__pycache__`, and symlinks—counting every skipped `.py` file in `files_skipped`.
2. **`resolve_imports(src_module, raw_imports, index)`** turns each `RawImport` into a `ResolvedImport` tagged as `"internal"`, `"stdlib"`, `"third_party"`, or `"unresolved"`:
   - **Relative imports (`level > 0`):** Uses `_resolve_relative_base`. Inside a regular module `myapp.services.billing`, `level=1` (`.`) means `"myapp.services"` (its parent package); inside a package `__init__.py` (`myapp.services` in `package_modules`), `level=1` (`.`) stays in `"myapp.services"`! Each extra dot climbs one level higher—and climbing past the top (`upward >= len(pkg_parts)`) returns `"unresolved"`.
   - **`from a.b import c` rule (`docs/PROJECT_SPEC.md` §7):** Could `c` be a submodule (`myapp/services/orders.py`) or a function (`place_order` inside `orders.py`)? `resolve_imports` tests **`a.b.c` first** via `_longest_indexed_prefix`, and if not found falls back to **`a.b`**!
   - **Wildcards (`from myapp.services import *`):** Resolves directly to `myapp.services` (`_longest_indexed_prefix(imp.module, index)`).
   - **External classification:** If an absolute import matches no internal module prefix, `_classify_external` checks Python's `sys.stdlib_module_names` (`"stdlib"` like `json`) vs `"third_party"` (like `pydantic`).

**Analogy:** `ModuleIndex` is the **office building directory** mapping room numbers (`src/myapp/services/orders.py`) to department names (`myapp.services.orders`). When a memo says *"Send to `..domain.models`"* or *"Send to `myapp.services.orders.place_order`"*, `resolve_imports` strips off the person's name (`place_order`) using longest-prefix matching to find the exact internal office—or marks it external mail (`stdlib` / `third_party`).

### 2. Why THIS project needs it
- **Decision D1 & Spec §7:** Accurate Python import resolution (including `src` vs flat layout, `__init__.py`, and relative levels) is the whole reason we limited the MVP to Python.
- **Security (`02-security-sandbox.md`):** `os.walk(..., followlinks=False)` + `is_relative_to(worktree_resolved)` ensures indexing never walks outside the worktree.

### 3. The real code (`src/prreview/agents/dependency/resolve.py`, lines 173–195, 264–292)

```python
173: def _longest_indexed_prefix(dotted: str, index: ModuleIndex) -> str | None:
174:     parts = [p for p in dotted.split(".") if p]
175:     for end in range(len(parts), 0, -1):
176:         candidate = ".".join(parts[:end])
177:         if candidate in index.module_to_relpath:
178:             return candidate
179:     return None
180: 
181: 
182: def _resolve_relative_base(src_module: str, level: int, index: ModuleIndex) -> list[str] | None:
183:     pkg_parts = src_module.split(".") if src_module in index.package_modules else src_module.split(".")[:-1]
184:     upward = level - 1
185:     if upward >= len(pkg_parts):
186:         return None
187:     return pkg_parts[: len(pkg_parts) - upward]
```
- **Lines 175–178:** Walks from longest prefix down to 1 part! For `myapp.services.orders.place_order`: tries `myapp.services.orders.place_order` (no), then `myapp.services.orders` (**hit!**).
- **Line 183:** Why check `src_module in index.package_modules`? Because in Python, `.` inside `pkg/__init__.py` (`src_module = "pkg"`) stays in `["pkg"]`, whereas `.` inside `pkg/mod.py` (`src_module = "pkg.mod"`) drops `mod` (`[:-1]`) to also get `["pkg"]`!

```python
268:                 # Spec rule: for `from a.b import c`, test `a.b.c` first, else `a.b`.
269:                 hit = _longest_indexed_prefix(f"{imp.module}.{name}", index)
270:                 if hit is None:
271:                     hit = _longest_indexed_prefix(imp.module, index)
```
Notice lines 269–271 implement the exact `Spec §7` rule: `from myapp.services import orders` resolves to `myapp.services.orders`, while `from myapp.services.orders import place_order` also resolves to `myapp.services.orders`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_parse_resolve.py -k "resolve or source_roots"
```
Expected behavior: confirms `src` vs flat layout (`["src"]` vs `["."]`), 5 excluded test/docs/symlink files, `from . import orders` resolving to `myapp.services.orders`, `from ...outside` returning `"unresolved"`, `json` -> `"stdlib"`, and `pydantic` -> `"third_party"`.

### 5. What would break if we removed it
- Without `package_modules` distinction in `_resolve_relative_base`: relative imports inside `__init__.py` files (very common in `flask` and `requests`!) would climb one level too high and fail to resolve.
- Without trying `a.b.c` before `a.b`: `from myapp.services import orders` would resolve to `myapp.services` (`__init__.py`) instead of `myapp.services.orders`, hiding real module cycles!

### 6. Honest weaknesses
- Look at line 287: an absolute import to a misspelled internal module (e.g. `from myapp_typo import x`) does not hit `index` and falls into `_classify_external`, tagging it `"third_party"` rather than `"unresolved"`. Only relative imports (`level > 0`) ever return `"unresolved"`.
- Checking `sys.stdlib_module_names` depends on the Python interpreter running the check (3.14 inside Docker vs 3.11+ on host).
- Namespace packages (directories without `__init__.py`) do not get an entry in `package_modules`, though submodules inside them still index cleanly.

### 7. Defense line
*"`resolve.py` handles both `src` and flat layouts, resolves relative imports accurately by distinguishing `__init__.py` packages from files, and applies longest-prefix matching (`a.b.c` before `a.b`) to distinguish submodules from imported symbols."*

---

## 3. `metrics.py`: Building Graphs, `ancestors` vs `descendants`, Instability, Cycles, and Renames

### 1. In plain words + analogy
`metrics.py` turns resolved imports into two `DiGraph` objects (`g_base`, `g_head`) and computes all structural measurements:

1. **`build_graph`:**
   - Adds every indexed module as a node (even modules with 0 imports).
   - **Skips `typing_only` edges** (counts them in `typing_only_excluded`) and **skips self-edges** (`u == v`).
   - Only adds `"internal"` edges (`stdlib` and `third_party` are outside the repo graph).
   - If module `u` imports `v` twice (once eager at top, once lazy in a function), `lazy` is `existing["lazy"] and imp.lazy` -> eager wins (`False`)!
2. **The classic `ancestors` vs `descendants` trap:**
   - Remember `u -> v` means **`u` imports `v`**.
   - **`nx.descendants(g, u)`** = everything `u` depends on (*downstream* dependencies).
   - **`nx.ancestors(g, v)`** = everything that depends on `v` (*upstream* **dependents** = **blast radius** if `v` breaks!).
3. **Coupling & Martin Instability (`I`):**
   - **Fan-in (`Ca`):** `in_degree(m)` = how many modules import `m`.
   - **Fan-out (`Ce`):** `out_degree(m)` = how many modules `m` imports.
   - **Instability:** `I = Ce / (Ca + Ce)` (or `0.0` if `Ca + Ce == 0`). `0.0` means maximally stable/core (many depend on it, it depends on nothing, like `db`); `1.0` means maximally unstable/leaf (like `api`).
4. **Cycles, Witness Paths, and SCCs (`delta`):**
   - For each **added** edge `(u, v)` in `head_edges - base_edges`: if `nx.has_path(g_head, v, u)`, then `(u, v)` closed a cycle! `nx.shortest_path(g_head, v, u) + [v]` returns the exact **witness path** (loop).
   - Also collects `new_sccs`: any Strongly Connected Component (`len(scc) > 1`) in `g_head` not already present in `relabeled_base`.
5. **Handling renames (`rename_map_from_pr` + `nx.relabel_nodes`):**
   - If `old_mod.py` was renamed (`status == "R"`) to `new_mod.py`, we relabel `old_mod -> new_mod` in `g_base` **before** subtracting `head_edges - base_edges`. Result: a pure rename produces **zero** added or removed edges!

```
Rename handling before delta:
  g_base:  caller ---> pkg.old_mod ---> pkg.core
             |
             +--- rename_map {"pkg.old_mod": "pkg.new_mod"} ---> relabeled_base
                                                                   caller ---> pkg.new_mod ---> pkg.core
  g_head:  caller ---> pkg.new_mod ---> pkg.core
  ==> head_edges - relabeled_base.edges = EMPTY (0 false positives!)
```

**Analogy:** If you rename *"Room 101"* to *"Lab A"* on a floor plan, you update the label on the old blueprint (`relabel_nodes`) *before* comparing wiring—otherwise it looks like you tore out an entire room and wired a brand new one!

### 2. Why THIS project needs it
- **Graph invariant (`.agents/rules/01-design-invariants.md`):** Explicitly requires an assert-based test on a toy graph proving `nx.ancestors(g, v)` equals dependents (`test_ancestors_means_transitive_dependents_on_toy_graph`).
- **Invariant 3 (Delta) & Spec §6:** Renames (`-M`) must map old -> new module names before comparing graphs.

### 3. The real code (`src/prreview/agents/dependency/metrics.py`, lines 85–98, 126–159, 180–194)

```python
85:             if imp.typing_only:
86:                 typing_only_excluded += 1
87:                 continue
88:             if imp.target == src_mod:
89:                 # Never add self-edges (`u == v`).
90:                 continue
91: 
92:             if graph.has_edge(src_mod, imp.target):
93:                 existing = graph[src_mod][imp.target]
94:                 existing["line"] = min(int(existing["line"]), imp.line)
95:                 existing["lazy"] = bool(existing["lazy"]) and imp.lazy
96:             else:
97:                 graph.add_edge(src_mod, imp.target, line=imp.line, lazy=imp.lazy)
```
```python
132:     relabeled_base = nx.relabel_nodes(g_base, dict(rename_map), copy=True) if rename_map else g_base.copy()
134:     base_edges = set(relabeled_base.edges)
135:     head_edges = set(g_head.edges)
136:     added = tuple(sorted(head_edges - base_edges))
137:     removed = tuple(sorted(base_edges - head_edges))
139:     new_cycles: list[CycleWitness] = []
140:     for u, v in added:
141:         if g_head.has_node(u) and g_head.has_node(v) and nx.has_path(g_head, v, u):
142:             witness = nx.shortest_path(g_head, v, u) + [v]
```
```python
180: def instability(graph: nx.DiGraph, module: str) -> float:
181:     """Martin instability `I = Ce / (Ca + Ce)` (0.0 for isolated or missing modules)."""
182:     ca = fan_in(graph, module)
183:     ce = fan_out(graph, module)
184:     total = ca + ce
185:     return ce / total if total else 0.0
186: 
187: 
188: def blast_radius(graph: nx.DiGraph, changed_modules: Iterable[str]) -> set[str]:
189:     """Return transitive dependents (`nx.ancestors`) of `changed_modules` in `graph`."""
190:     dependents: set[str] = set()
191:     for mod in sorted(changed_modules):
192:         if graph.has_node(mod):
193:             dependents.update(nx.ancestors(graph, mod))
194:     return dependents
```
Look at a hand-computed example of `instability` from `test_dependency_metrics.py` lines 25–36 (`api -> services -> domain -> db`, `cli -> services`):
- **`services`**: imported by `api` and `cli` (`Ca = 2`), imports `domain` (`Ce = 1`). So `I = 1 / (2 + 1) = 0.333...`.
- **`db`**: imported by `domain` (`Ca = 1`), imports nothing (`Ce = 0`). So `I = 0 / 1 = 0.0` (maximally stable).
- **`api`**: imported by nobody (`Ca = 0`), imports `services` (`Ce = 1`). So `I = 1 / 1 = 1.0` (maximally unstable).

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_metrics.py
```
Expected behavior: all 3 tests pass (`test_ancestors_means_transitive_dependents_on_toy_graph`, `test_build_graph_excludes_typing_only_and_self_edges`, and `test_delta_with_pure_rename_produces_no_added_or_removed_edges`).

### 5. What would break if we removed it
- Using `nx.descendants` instead of `nx.ancestors` in `blast_radius`: modifying `db` (imported by everyone) would report blast radius `0`, while modifying `api` (top-level leaf) would report the entire app!
- Dropping `relabeled_base`: renaming a heavily imported module triggers dozens of fake "added" edges (`AR2`/`AR3`/`AR6`).

### 6. Honest weaknesses
- `nx.shortest_path` picks only **one** shortest witness cycle per added edge `(u, v)`—if adding `(u, v)` creates two different loops of the same length, only one deterministic shortest path is reported.
- `rename_map_from_pr` relies on Git's `-M` rename detection (`status == "R"`), which can miss a rename if >50% of a file's contents were rewritten at the same time.

### 7. Defense line
*"We relabel renamed nodes in `base` before diffing edges, verify graph direction (`nx.ancestors` = dependents) with a unit test, and prove any new cycle with an exact `shortest_path` witness."*

---

## 4. Do-It-by-Hand Exercise (Answers at the End!)

Suppose `base` has **5 modules** (`A`, `B`, `C`, `D`, `E`) with these imports (`u -> v` means `u` imports `v`):
- `A -> B`
- `B -> C`
- `C -> D`
- `E -> B`

Now a PR adds **one edge**: `D -> B`.

**Tasks (solve on paper before checking the bottom):**
1. Draw the `head` directed graph.
2. What **new cycle** (`cycle_path`) does `metrics.delta()` detect for added edge `(D, B)`? What are the nodes of the new SCC?
3. Compute `fan_in` (`Ca`), `fan_out` (`Ce`), and `instability` (`I`) for modules **`B`** and **`D`** in **`base`** vs **`head`**.
4. What is `blast_radius(head, ["D"])`?

---

## Check Questions (Answers at the bottom)

1. Why does `_resolve_relative_base` check `src_module in index.package_modules` before stripping the last dotted segment?
2. When module `a` imports `b` at the top of the file *and* also imports `b` lazily inside a function, why does `build_graph` set `lazy = False` on the edge `(a, b)`?
3. Why must `nx.relabel_nodes(g_base, rename_map)` run *before* `set(g_head.edges) - set(relabeled_base.edges)`?

---

<details>
<summary>Answers to Do-It-by-Hand Exercise & Check Questions</summary>

### Do-It-by-Hand Exercise Answers
1. **`head` graph:** `A -> B`, `E -> B`, `B -> C`, `C -> D`, and new `D -> B`.
2. **New cycle:** For added edge `(u, v) = (D, B)`, `nx.shortest_path(g_head, v="B", u="D")` is `["B", "C", "D"]`, so `witness = ["B", "C", "D", "B"]`. The new SCC (size > 1) is `("B", "C", "D")`.
3. **Instability (`I = Ce / (Ca + Ce)`):**
   - **Module `B`:**
     - In `base`: `Ca = 2` (`A`, `E`), `Ce = 1` (`C`) -> `I = 1 / 3 ≈ 0.333`.
     - In `head`: `Ca = 3` (`A`, `E`, `D`), `Ce = 1` (`C`) -> `I = 1 / 4 = 0.25`.
   - **Module `D`:**
     - In `base`: `Ca = 1` (`C`), `Ce = 0` -> `I = 0 / 1 = 0.0`.
     - In `head`: `Ca = 1` (`C`), `Ce = 1` (`B`) -> `I = 1 / 2 = 0.50`.
4. **`blast_radius(head, ["D"])`:** `nx.ancestors(head, "D") = {"A", "B", "C", "E"}` (all 4 other modules can reach `D` by following arrows!).

### Check Question Answers
1. Files named `__init__.py` represent the package itself (`src_module = "myapp.services"`), so `from . import orders` (`level=1`) starts *inside* `"myapp.services"`. Regular `.py` files (`"myapp.services.billing"`) must strip their own module segment (`[:-1]`) to reach the parent package `"myapp.services"`.
2. Because `build_graph` uses `existing["lazy"] and imp.lazy`: if *at least one* top-level eager import exists (`lazy=False`), Python loads `b` immediately when `a` is imported, so the runtime dependency is eager (`lazy=False`), not lazy.
3. Without relabeling renamed modules first, every edge pointing to or from `old_mod` in `base` disappears and every edge on `new_mod` in `head` looks brand-new—triggering false `AR2`/`AR3`/`AR6` findings on a harmless file rename.

</details>
