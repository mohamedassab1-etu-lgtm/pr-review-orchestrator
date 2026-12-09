# Part 21 — LangGraph, Workflow Topology, and `ReviewState`

Phase 3 gave us three standalone analysers (`dependency`, `debt`, `security`) and host-side LLM steps (`explain`, `triage`). In **Phase 4** (commit `752b6d0`), we wire all stages together into one fixed orchestration graph using **LangGraph** (`src/prreview/graph.py`), driven by a single shared state dictionary (`ReviewState` in `src/prreview/schemas.py`).

> **Scope note (Phase 4 vs Phase 5):** This part documents the codebase at commit `752b6d0`. At `752b6d0`, the `verify` node is a **placeholder pass-through** (no reflection loop yet; the real Verifier belongs to Phase 5).

---

## 1. Workflow vs Agent & Why This Topology?

### 1. In plain words + analogy
An **AI workflow** executes a fixed sequence of steps written by programmers (Step A → Step B → Step C), using code or LLMs at chosen steps. An **autonomous agent** decides *for itself* at runtime which tools to call, in what order, and when to stop.

Our pipeline follows **Course Chapter 1 ("start left")**: stay as simple and deterministic as possible on the **workflow** side instead of jumping to unconstrained autonomy. And for multi-agent coordination (**Course Chapter 5**), it uses a **supervisor-style star with parallel workers and a linear tail**, *not* a free-form **mesh** (where every agent talks directly to every other agent, creating $n(n-1)/2$ messy communication channels—for 5 agents that is already $10$ two-way links, unpredictable loops, and runaway token bills).

```
MESH (rejected: n*(n-1)/2 channels)      OUR TOPOLOGY (fixed star + linear tail)
   [A] <---> [B]                         START -> ingest -> plan (supervisor)
    ^  \   /  ^                                        /   |    \     (fan-out)
    |   \ /   |                                    [dep] [debt] [sec] (parallel)
    v   / \   v                                        \   |    /     (fan-in)
   [D] <---> [C]                                          join -> enrich -> verify -> synthesize -> END
```

**Analogy:** Running a medical lab. Instead of letting three lab technicians email each other in circles debating what tests to run next (mesh), the **receptionist** (`plan`) assigns three fixed stations (`dependency`, `debt`, `security`) in parallel, a **clerk** (`join`) collects their clipboards, and one **chief doctor** (`synthesize`) writes the final letter.

### 2. Why THIS project needs it
- **Decision D2:** LangGraph was chosen because its explicit state graph, parallel reducers, and bounded `recursion_limit` match the course's fixed supervisor topology and make every transition inspectable at your defense.
- **Invariant 1 & Invariant 5:** Fixing the graph edges in Python guarantees no LLM can skip an analyser, jump around `join`, or loop forever.
- **Code vs `docs/PROJECT_SPEC.md`:** `PROJECT_SPEC.md` (§3, line 58) describes autonomy as `"low–semi"` (*"inside an analyst the LLM may call a few tools within `max_turns`"*). In the actual Phase 4 code at `752b6d0`, autonomy is **strictly low**: inside the sandbox, analysts call **zero** LLMs, and post-join LLM calls (`enrich`, `synthesize`) are single-shot structured JSON calls with no tool-calling loop.

### 3. The real code (`DECISIONS.md`, lines 35–41; `src/prreview/graph.py`, lines 274–284)
```python
# src/prreview/graph.py
274:     graph.add_edge(START, "ingest")
275:     graph.add_edge("ingest", "plan")
276:     graph.add_edge("plan", "dependency")
277:     graph.add_edge("plan", "debt")
278:     graph.add_edge("plan", "security")
279:     graph.add_edge(["dependency", "debt", "security"], "join")
280:     graph.add_edge("join", "enrich")
281:     graph.add_edge("enrich", "verify")
282:     graph.add_edge("verify", "synthesize")
283:     graph.add_edge("synthesize", END)
284:     return graph.compile()
```
Every arrow in lines `274–283` is a hard-coded `add_edge(...)` written by Python programmers—not a dynamic `add_conditional_edges(...)` controlled by an LLM.

### 4. Try it
```bash
git show 752b6d0:src/prreview/graph.py | sed -n '263,285p'
```
Expected output: prints the exact `StateGraph(ReviewState)` assembly showing 9 nodes and 10 fixed edges (`START` to `END`).

### 5. What would break if we removed it
If we replaced the fixed topology with a free mesh where an LLM coordinator dynamically picked which node to visit next, a slow or tricked 7B model could re-run `security` six times, forget `join`, or get stuck in an infinite chat loop.

### 6. Honest weaknesses
- Fixing the graph at compile time means an analyst cannot dynamically ask for a follow-up tool call mid-analysis (for instance, `triage` cannot ask to read a second helper file from `head_dir`).

### 7. Defense line
*"Following Course Chapter 1 ('start left') and Chapter 5, we deliberately built a fixed supervisor-star topology with parallel workers and a linear tail—avoiding the $n(n-1)/2$ channels and unbounded loops of a mesh."*

---

## 2. LangGraph from Zero in Five Ideas

### 1. In plain words + analogy
**LangGraph** (`langgraph==1.2.25` in `requirements.lock`) lets you wire Python functions into a directed workflow graph using just **five concepts**:

1. **State (`ReviewState`):** One shared dictionary passed along the workflow. Each node reads what it needs and returns a **small dict of only the keys it wants to update** (never mutating the whole state directly).
2. **Node:** A plain Python function `fn(state) -> dict`.
3. **Edge:** An arrow saying what runs after what (`add_edge("ingest", "plan")`, fan-out from one node to many, or fan-in from a list of nodes `["a", "b", "c"]` to one node).
4. **Reducer:** A merge rule attached to a state field (like `operator.add`) telling LangGraph how to **combine** updates when two parallel nodes write to the same key in the same step.
5. **`compile()` and `invoke()`:** `graph.compile()` validates the wiring and builds the runnable engine. `compiled.invoke(initial_state, config=...)` runs the graph step by step ("supersteps") until it reaches `END`.

**Analogy:** A relay factory clipboard (`State`) moving through stations (`Nodes`) connected by conveyor belts (`Edges`). When three side-by-side stations stamp their results onto the same "Reports" box simultaneously, a binder clip rule (`Reducer`) stacks all three sheets instead of letting the third sheet overwrite the first two.

### 2. Why THIS project needs it
- **Invariant 6 & Invariant 7:** Running 3 independent analysts concurrently requires clean merging without race conditions (`operator.add`), plus deterministic execution order on the linear tail (`join -> enrich -> verify -> synthesize`).
- **Doc vs installed version (`langgraph==1.2.25`):** Older LangGraph drafts or examples sometimes showed `graph.compile(recursion_limit=...)`. In our installed **`langgraph==1.2.25`**, `compile()` does **not** take `recursion_limit`; `recursion_limit` must be passed at runtime in `compiled.invoke(..., config={"recursion_limit": 25})` (matching `docs/PROJECT_SPEC.md` line 161!). Also, `graph.add_edge(["dependency", "debt", "security"], "join")` works directly as a barrier wait—`join` waits for all three parallel analysts before starting.

### 3. The real code (`src/prreview/graph.py`, lines 14, 284, 350–353)
```python
 14: from langgraph.graph import END, START, StateGraph
...
284:     return graph.compile()
...
350:         result_state = compiled.invoke(
351:             {"loops": 0},
352:             config={"recursion_limit": DEFAULT_RECURSION_LIMIT},
353:         )
```
- Line `14`: imports the special start/end sentinels (`START`, `END`) and `StateGraph` builder.
- Line `284`: compiles the validated graph (zero `recursion_limit` argument here).
- Lines `350–353`: launches execution with initial state `{"loops": 0}` and runtime `config={"recursion_limit": 25}`.

### 4. Try it
Activate your virtualenv (`source ~/.venvs/prreview/bin/activate`) and run this 10-line standalone experiment (offline, zero Docker, zero LLM):
```bash
python -c '
import inspect, operator
from typing import Annotated, TypedDict
from langgraph.graph import StateGraph, START, END

print("compile signature:", inspect.signature(StateGraph.compile))

class S(TypedDict):
    items: Annotated[list[str], operator.add]

g = StateGraph(S)
g.add_node("a", lambda s: {"items": ["from_a"]})
g.add_node("b", lambda s: {"items": ["from_b"]})
g.add_edge(START, "a")
g.add_edge(START, "b")
g.add_edge(["a", "b"], END)
print("result:", g.compile().invoke({"items": []}))
'
```
Expected output: prints the `compile` signature (showing no `recursion_limit` parameter) and `result: {'items': ['from_a', 'from_b']}`.

### 5. What would break if we removed it
Passing `recursion_limit=25` into `graph.compile(...)` in `langgraph==1.2.25` raises `TypeError: StateGraph.compile() got an unexpected keyword argument 'recursion_limit'`. And omitting the fan-in list edge `["dependency", "debt", "security"]` would run `join` multiple times prematurely (once per finishing analyst) instead of waiting for all three.

### 6. Honest weaknesses
- LangGraph adds framework overhead compared to calling `concurrent.futures.ThreadPoolExecutor` directly in plain Python, though it pays off once Phase 5 adds conditional reflection loops.

### 7. Defense line
*"In `langgraph==1.2.25`, `compile()` validates the static topology—including the `["dependency", "debt", "security"] -> "join"` fan-in barrier—while `recursion_limit` is passed via `config` at `.invoke()` time."*

---

## 3. `ReviewState` Field by Field & the `operator.add` Reducer

### 1. In plain words + analogy
`ReviewState` is a Python `TypedDict(total=False)`. Unlike a normal `BaseModel`, a `TypedDict` is just a plain dictionary at runtime where `total=False` means *"not every key has to exist at the very beginning"* (for example, `final` does not exist when `ingest` starts).

Why does **`reports`** need `Annotated[list[AgentReport], operator.add]`?
Because `dependency`, `debt`, and `security` all run in parallel after `plan` and **all three return `{"reports": [...]}`** at the end of the same superstep!
- **Without a reducer:** LangGraph cannot pick a winner when three parallel nodes write to the same key in the same step—it crashes with `InvalidUpdateError` (or in sequential writes, the last writer overwrites the previous ones).
- **With `operator.add`:** LangGraph applies Python's list concatenation (`old_list + update_a + update_b + update_c`), collecting all three `AgentReport`s into `state["reports"]`.

**Analogy:** A shared logbook column labeled **"append only (+)"**. Three inspectors dropping reports into the tray simultaneously don't erase each other's pages; the `+` rule staples all three pages together in sequence.

### 2. Why THIS project needs it & Docs vs Code Differences
- **Code vs `docs/PROJECT_SPEC.md`:** Look closely at `PROJECT_SPEC.md` (lines 145–152) vs actual `src/prreview/schemas.py` (lines 137–151). The spec skeleton listed only **6 fields** (`pr`, `plan`, `reports`, `verified`, `loops`, `final`). Phase 4 added **6 more fields**:
  - `enriched_reports`: **Why not store sorted/enriched reports back into `reports`?** Because `reports` uses `operator.add`! If `join` or `enrich` returned `{"reports": sorted_reports}`, LangGraph would **append** 3 more copies onto `reports`, giving **6 or 9 duplicate reports**! Writing into a separate plain field `enriched_reports` (overwrite semantics, no reducer) avoids that duplication bug completely.
  - `analysts` and `notices`: carries the `{agent: status}` summary table and user-facing warnings (`failed`/`partial` analysts, skipped files, `"NOT SANDBOXED"`, `"LLM budget reached"`).
  - `llm_calls`, `tokens_in`, `tokens_out`: tracks host LLM usage from `enrich` so `synthesize` can add its own tokens for the total `FinalReview.cost`.

### 3. The real code (`src/prreview/schemas.py`, lines 137–151)
```python
137: class ReviewState(TypedDict, total=False):
138:     """LangGraph shared workflow state across parallel analyst branches."""
139:
140:     pr: PRContext                                     # Set by `ingest`: repo worktrees, changed files, ranges
141:     plan: Plan                                        # Set by `plan`: which agents run + skip reasons
142:     reports: Annotated[list[AgentReport], operator.add]  # Appended by the 3 parallel analysts
143:     enriched_reports: list[AgentReport]               # Set (overwritten) by `join` (sorted) and `enrich` (LLM prose)
144:     analysts: dict[str, str]                          # Set by `join`: {"debt": "ok", "dependency": "ok", ...}
145:     notices: list[str]                                # Set by `join` & extended by `enrich` / `synthesize`
146:     verified: list[Finding]                           # Set by `verify`: flattened Finding list (pass-through at 752b6d0)
147:     loops: int                                        # Initialized to 0; counts Verifier re-check loops
148:     llm_calls: int                                    # Set by `enrich`: host LLM calls made so far
149:     tokens_in: int                                    # Set by `enrich`: input tokens consumed so far
150:     tokens_out: int                                   # Set by `enrich`: output tokens consumed so far
151:     final: FinalReview                                # Set by `synthesize`: final validated output contract
```

### 4. Try it
```bash
git show 752b6d0:src/prreview/schemas.py | sed -n '137,152p'
```
Expected output: prints all 12 fields of `ReviewState`, showing `operator.add` on `reports` and plain overwrite fields for `enriched_reports`, `analysts`, `notices`, `llm_calls`, `tokens_in`, `tokens_out`.

### 5. What would break if we removed it
1. Remove `operator.add` from `reports`: LangGraph immediately raises `InvalidUpdateError` on `reports` when `dependency`, `debt`, and `security` finish in the same parallel superstep.
2. Remove `enriched_reports` and let `join` write back to `reports`: `operator.add` appends the sorted reports onto the raw ones, doubling every finding in the review!

### 6. Honest weaknesses
- `TypedDict(total=False)` only checks field names/types statically (`mypy`), *not* at runtime during graph execution—unlike Pydantic `BaseModel`s inside each step. We accept that trade-off because LangGraph uses `TypedDict` natively for channel reducers, while every actual payload inside the dict (`PRContext`, `Plan`, `AgentReport`, `Finding`, `FinalReview`) is a strict Pydantic v2 model (Invariant 7).

### 7. Defense line
*"`reports` uses LangGraph's `operator.add` reducer so all three parallel analysts accumulate cleanly without overwriting one another, while `join` writes its sorted list to a separate non-reduced key (`enriched_reports`) so those reports are never duplicated."*

---

## 4. `build_graph()` Line by Line & Why Skipped Analysts Still Run

### 1. In plain words + analogy
`build_graph()` (`src/prreview/graph.py`, lines 143–284) builds the 9 nodes, connects the edges, and compiles the graph.
One clever design trick sits in `_make_analyst_node()` (lines 70–96): **even when `plan` decides to skip an analyst (for example on a docs-only PR), that analyst node still executes!** It immediately checks `if agent_name not in plan.run:` and returns an empty `AgentReport` with `metrics={"skipped": 1.0}` without launching Docker or any analyser.

Why? Because our fan-in edge `graph.add_edge(["dependency", "debt", "security"], "join")` is a **fixed 3-way barrier**. Always returning a report (even a skipped placeholder) guarantees `join` always sees all three analysts accounted for in `analysts` and never stalls or needs complicated dynamic routing logic.

**Analogy:** A three-person orchestra where the conductor (`plan`) hands each player sheet music. If the violin isn't needed for a drum solo, the violinist still stands on stage, hands over a blank *"tacet / skipped"* sheet instead of walking out of the building, so the stage manager (`join`) knows for sure nobody went missing!

### 2. Why THIS project needs it
- **Invariant 6 & Readability:** You only have 10 fixed edges to draw and defend on the whiteboard—zero `add_conditional_edges` spaghetti before `join`.
- **Semaphore (`SANDBOX_MAX_PARALLEL`):** Inside `_make_analyst_node`, running the real analyst uses `with semaphore:` (`threading.Semaphore(max(1, cfg.sandbox_max_parallel))`, default `2`). Why? LangGraph runs the 3 fan-out nodes on worker threads concurrently, and launching 3 heavy Docker containers simultaneously crashed Docker Desktop on WSL under memory pressure; capping concurrency at `2` keeps memory safe while preserving parallelism.

### 3. The real code (`src/prreview/graph.py`, lines 70–96, 263–284)
```python
# src/prreview/graph.py
 70: def _make_analyst_node(
 71:     agent_name: AgentName,
 72:     *,
 73:     settings: Settings,
 74:     config_path: Path | None,
 75:     semaphore: threading.Semaphore,
 76:     agent_runner: AgentRunner,
 77: ) -> Callable[[ReviewState], dict[str, Any]]:
 78:     @traced(agent_name, agent=agent_name)
 79:     def _run_analyst(state: ReviewState) -> dict[str, Any]:
 80:         plan = state["plan"]
 81:         if agent_name not in plan.run:
 82:             return {
 83:                 "reports": [
 84:                     AgentReport(
 85:                         agent=agent_name,
 86:                         status="ok",
 87:                         findings=[],
 88:                         metrics={"skipped": 1.0},
 89:                     )
 90:                 ]
 91:             }
 92:         with semaphore:
 93:             report = agent_runner(agent_name, state["pr"], config_path, settings)
 94:         return {"reports": [report]}
 95:
 96:     return _run_analyst
...
263:     graph = StateGraph(ReviewState)
264:     graph.add_node("ingest", _ingest_node)
265:     graph.add_node("plan", _plan_node)
266:     graph.add_node("dependency", _dependency_node)
267:     graph.add_node("debt", _debt_node)
268:     graph.add_node("security", _security_node)
269:     graph.add_node("join", _join_node)
270:     graph.add_node("enrich", _enrich_node)
271:     graph.add_node("verify", _verify_node)
272:     graph.add_node("synthesize", _synthesize_node)
273:
274:     graph.add_edge(START, "ingest")
275:     graph.add_edge("ingest", "plan")
276:     graph.add_edge("plan", "dependency")
277:     graph.add_edge("plan", "debt")
278:     graph.add_edge("plan", "security")
279:     graph.add_edge(["dependency", "debt", "security"], "join")
280:     graph.add_edge("join", "enrich")
281:     graph.add_edge("enrich", "verify")
282:     graph.add_edge("verify", "synthesize")
283:     graph.add_edge("synthesize", END)
284:     return graph.compile()
```
- Lines `81–91`: fast skip path—zero Docker container, zero subprocess, returns valid `AgentReport(metrics={"skipped": 1.0})`.
- Lines `92–94`: acquires `semaphore` before calling `agent_runner` (`run_agent_sandboxed`), ensuring at most `SANDBOX_MAX_PARALLEL` containers run at once.
- Lines `254–262` (just above `263`): wrap `_dep_fn`, `_debt_fn`, `_sec_fn` in distinct functions `_dependency_node`, `_debt_node`, `_security_node` so LangGraph sees unique node callables cleanly.
- Line `279`: waits for *all three* (`dependency`, `debt`, `security`) before executing `join`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_workflow.py::test_parallel_analysts_and_deterministic_json
```
Expected output: `1 passed`, using a `threading.Barrier(3)` inside a mock `agent_runner` to prove all 3 analysts enter concurrently and `final.json` is byte-identical across runs (once `cost.seconds` is zeroed).

### 5. What would break if we removed it
If a skipped analyst simply returned `{}` instead of `{"reports": [AgentReport(..., metrics={"skipped": 1.0})]}`, `join` would never see `"debt"` or `"dependency"` in `state["reports"]` and couldn't tell *"cleanly skipped by plan"* apart from *"silently dropped"*.

### 6. Honest weaknesses
- Because `add_edge(["dependency", "debt", "security"], "join")` always triggers all 3 nodes, even a skipped analyst adds one extra lightweight node step and one `"ok"` line in `trace.jsonl`.

### 7. Defense line
*"Skipped analysts still traverse the fixed node slot returning an explicit `metrics={"skipped": 1.0}` `AgentReport`, keeping the `["dependency", "debt", "security"] -> join` barrier simple and auditable while the semaphore caps concurrent Docker containers."*

---

## 5. Double Loop Bounds (`loops` + `recursion_limit`) and `traced()` Failure Policy

### 1. In plain words + analogy
Every loop or runaway graph must be bounded (**Invariant 5**, Course Ch.2/Ch.3 `max_turns`). We keep **two independent safety brakes**:
1. **`loops` counter (`ReviewState["loops"]`, `MAX_VERIFIER_LOOPS = 1`):** our domain-level counter for Phase 5's Verifier reflection loop (stays `0` at `752b6d0` because `verify` is a pass-through).
2. **`recursion_limit` (`DEFAULT_RECURSION_LIMIT = 25`):** LangGraph's built-in circuit breaker passed in `config={"recursion_limit": 25}` to `.invoke(...)`, counting total graph node supersteps and aborting immediately if a graph ever cycles too long.

At the node level, **`@traced(...)` (`src/prreview/observability/trace.py`, lines 115–183)** enforces **Invariant 6 (partial results beat crashes)**:
- **Analyst nodes (`agent="dependency" | "debt" | "security"`):** `@traced(agent_name, agent=agent_name)` catches *any* unhandled `Exception`, writes `status="failed"` to `trace.jsonl`, and returns `{"reports": [AgentReport(agent=agent, status="failed", errors=[...])]}`. Sibling analysts and `synthesize` continue!
- **Structural nodes (`ingest`, `plan`, `join`, `enrich`, `verify`, `synthesize`, where `agent=None`):** `@traced("ingest")` writes `status="failed"` to `trace.jsonl`, and then **re-raises** the exception—because if `ingest` or `synthesize` crashes, no valid review can exist.

**Analogy:** Dual brakes on an elevator: our counter (`loops <= 1`) tells it to stop at the 1st re-check floor, while LangGraph's emergency cable catch (`recursion_limit = 25`) stops the car if the control circuit breaks. And `@traced` acts like circuit fuses: one blown toaster (`debt` analyst) trips only its own fuse and leaves a note; a blown main power transformer (`ingest` or `synthesize`) shuts down the whole building safely.

### 2. Why THIS project needs it
- **Invariant 5 & 6:** A single failing analyser (`debt` crashes, Docker drops out, Semgrep times out) must produce a partial review with a clear notice and a `failed` line in `trace.jsonl`—never an unhandled traceback crashing the CLI!

### 3. The real code (`src/prreview/graph.py`, lines 37–38, 168–183, 350–353; `src/prreview/observability/trace.py`, lines 141–166)
```python
# src/prreview/graph.py
 37: DEFAULT_RECURSION_LIMIT = 25
 38: MAX_VERIFIER_LOOPS = 1
...
168:     @traced("ingest")              # agent=None -> writes "failed" trace, then re-raises!
169:     def _ingest_node(state: ReviewState) -> dict[str, Any]: ...
```
```python
# src/prreview/observability/trace.py
141:             except Exception as exc:
142:                 elapsed = time.perf_counter() - started
143:                 status = "failed"
144:                 error_text = f"{type(exc).__name__}: {exc}"[:MAX_TRACE_ERROR_CHARS]
145:                 logger.exception("Node %s failed", node_name)
146:                 if active_logger is not None:
147:                     active_logger.write(...)
155:                 if agent is not None:
156:                     return {
157:                         "reports": [
158:                             AgentReport(agent=agent, status="failed", errors=[error_text], latency_s=round(elapsed, 6))
159:                         ]
160:                     }
166:                 raise
```

### 4. Complete Phase 4 Graph Diagram (`752b6d0`)
```
                             [START]
                                |
                                v
                       ingest  (@traced, agent=None -> raises on error)
                                |
                                v
                        plan   (@traced, agent=None -> deterministic Plan)
                      /         |         \
          fan-out    v          v          v     (parallel threads + Semaphore(2))
              [dependency]   [debt]    [security]
              (@traced,      (@traced,  (@traced,
               agent=...)     agent=...) agent=...)   <-- crash -> failed AgentReport
                      \         |         /
          fan-in       v        v        v     (reducer: reports + operator.add)
                               join   (@traced -> sorts into enriched_reports + notices)
                                |
                                v
                              enrich  (@traced -> host BudgetGuard + LLMCache: explain & triage)
                                |
                                v
                              verify  (@traced -> PASS-THROUGH placeholder at 752b6d0)
                                |
                                v
                            synthesize (@traced -> merge, score, verdict, LLM/template summary, render)
                                |
                                v
                              [END]   +  trace.jsonl (9 lines written along the way)
```

### 5. What would break if we removed it
If `@traced` did not distinguish `agent is not None` from `agent=None`, an unhandled exception inside `debt` would re-raise up through LangGraph, killing `dependency` and `security` results and violating Invariant 6.

### 6. Honest weaknesses
- Because `verify` is still a pass-through at `752b6d0`, `MAX_VERIFIER_LOOPS` and `loops` are wired in without being exercised by a real conditional edge yet (coming in Phase 5).
- `trace.jsonl` writes plain file appends (`with self.path.open("a")`) from parallel analyst threads; tiny single-line writes rarely interleave on Linux, though heavy logs aren't protected by a threading lock inside `TraceLogger.write`.

### 7. Defense line
*"We enforce bounded execution twice (`loops` in `ReviewState` and LangGraph `recursion_limit=25`), while `@traced()` turns unhandled analyst exceptions into `failed` `AgentReport`s so a single tool failure yields a partial report instead of crashing the review."*

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose we build this tiny 4-node graph:
```python
class ToyState(TypedDict):
    tags: Annotated[list[str], operator.add]
    winner: str

# Node A: returns {"tags": ["fast"], "winner": "A"}
# Node B: returns {"tags": ["safe"], "winner": "B"}
# Node C: returns {"tags": ["done"]}
# Edges: START -> A, START -> B, [A, B] -> C, C -> END
```
1. Which two nodes run in parallel right after `START`?
2. When does Node `C` start?
3. What does `tags` contain when `C` receives `state` (starting from `{"tags": ["init"]}`)?
4. Why does writing `"winner"` in **both** `A` and `B` fail in LangGraph?

---

## Check Questions (Answers at the bottom)

1. Why did Phase 4 store sorted reports in `enriched_reports` instead of letting `join` write them back into `reports`?
2. How does `langgraph==1.2.25` handle `recursion_limit`, and how does that differ from passing it to `compile()`?
3. Explain why `@traced("debt", agent="debt")` behaves differently from `@traced("ingest")` when the wrapped function raises `RuntimeError`.

---

<details>
<summary>Answers to Do-It-By-Hand Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. **`A` and `B`** run in parallel right after `START`.
2. **`C` waits for BOTH `A` and `B` to finish**, because `add_edge(["A", "B"], "C")` is a fan-in barrier.
3. **`["init", "fast", "safe"]`** (in order of reducer merge), because `operator.add` concatenates `["init"] + ["fast"] + ["safe"]`.
4. **Two concurrent nodes cannot both write to `"winner"` without a reducer**, because LangGraph doesn't know whether `"A"` or `"B"` should win and raises `InvalidUpdateError`.

### Check Question Answers
1. Because `ReviewState.reports` has the `operator.add` reducer. Returning `{"reports": sorted_list}` from `join` would *append* duplicate copies onto `reports` instead of replacing it. Using a non-reduced key `enriched_reports` safely overwrites the field.
2. In `langgraph==1.2.25`, `StateGraph.compile()` does not accept `recursion_limit`. Instead, `graph.py` passes `config={"recursion_limit": DEFAULT_RECURSION_LIMIT}` (`25`) when calling `compiled.invoke(...)`.
3. With `agent="debt"` set, `@traced` catches the exception, writes a `failed` line to `trace.jsonl`, and returns a valid `{"reports": [AgentReport(agent="debt", status="failed", ...)]}` so sibling analysts and `synthesize` continue (Invariant 6). With `agent=None` (`ingest`), `@traced` logs the `failed` trace line and **re-raises** the exception because the pipeline cannot review a PR that failed to ingest.

</details>
