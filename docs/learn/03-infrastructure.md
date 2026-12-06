# Part 03 — Infrastructure: Config, Budgets, LLM Client, and Tracing

Before any analyst parses code or talks to Ollama, four support modules keep the orchestrator safe, testable, and observable: `config.py`, `budget.py`, `llm.py`, and `trace.py`. Together they enforce **Invariant 5** (bounds), **Invariant 6** (partial results over crashes), **Invariant 7** (typed contracts), and **Decision D3** (swappable local LLM with caching).

---

## 1. `config.py` (`dotenv`, Frozen Dataclass, Validation)

### 1. In plain words + analogy
`config.py` reads your `.env` file and operating-system environment variables, validates every number and mode, and packs them into an **immutable** (`frozen=True`) Python `Settings` object. **Immutable** means once `load_settings()` finishes, no code anywhere can accidentally change a setting mid-run. Notice it uses `dotenv_values()` (which reads `.env` into a temporary Python dict) instead of `load_dotenv()` (which would dump secrets into `os.environ` for every child process to see).

**Analogy:** Before a flight takes off, the pilot checks the weight limits and fuel plan, writes them on a **laminated flight card**, and locks the pen away. Everyone can read the card, nobody can scribble a new fuel limit mid-flight, and passengers never see the pilot's private badge (`repr=False`).

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** *"Config: thresholds, budgets, model names live in `config.py` / YAML, never hard-coded in logic."*
- **Decision D3 & D8:** Keeps `LLM_MODEL_SMALL` vs `LLM_MODEL_LARGE` configurable, pins `LLM_NUM_CTX=4096` and `LLM_TIMEOUT_S=300` for slow CPU Ollama runs, and controls `SANDBOX_MODE=docker|none`.
- **Security (`.agents/rules/02-security-sandbox.md`):** Using `dotenv_values()` instead of mutating `os.environ` ensures `.env` secrets never leak into `git` subprocesses or Docker containers.

### 3. The real code (`src/prreview/config.py`, lines 17–39, 104–135)

```python
17: @dataclass(frozen=True)
18: class Settings:
19:     """Immutable runtime settings for PR review orchestration (invariant 5)."""
20: 
21:     llm_provider: str = "ollama"
...
33:     prreview_workdir: Path = field(default_factory=lambda: Path("~/prreview-work").expanduser())
34:     trace_dir: Path = Path("reports/traces")
35:     sandbox_mode: SandboxMode = "docker"
36:     sandbox_image: str = "prreview-sandbox:latest"
37:     sandbox_timeout_s: int = 180
38:     github_token: str = field(default="", repr=False)
```
- **Line 17:** `@dataclass(frozen=True)` raises `FrozenInstanceError` if anything tries `settings.llm_num_ctx = 8192` (`test_config_budget.py` line 36).
- **Line 33:** `expanduser()` turns `"~"` into `/home/mohamed`, because `.env` loaders do not expand `~` automatically.
- **Line 38:** `repr=False` keeps `github_token` out of `print(settings)` or crash logs (tested at `test_config_budget.py` line 35).

```python
104:     merged: dict[str, str | None] = {}
105:     if env_file is not None:
106:         env_path = Path(env_file)
107:         if env_path.is_file():
108:             merged.update(dotenv_values(env_path))
109: 
110:     source_env = os.environ if environ is None else environ
111:     for key, val in source_env.items():
112:         merged[key] = val
```
- **Lines 105–112 (precedence order):** Built-in defaults < `.env` file < process `environ`! That lets tests inject fake environments (`load_settings(env_file=None, environ={...})`) and lets you temporarily override a setting in the shell (`SANDBOX_MODE=none prreview ...`) without editing `.env`.
- **Lines 41–82 (not all shown):** Helper validators `_parse_positive_int`, `_parse_non_negative_float`, and `_parse_sandbox_mode` reject `"0"`, `"-5"`, `"abc"`, `NaN`, or `"podman"` immediately with a clear `ValueError` naming the bad variable.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_config_budget.py
python -c 'from prreview.config import load_settings; s = load_settings(env_file=None, environ={"GITHUB_TOKEN":"secret"}); print(s)'
```
Expected behavior: all config/budget tests pass, and `print(s)` displays every field *except* `github_token` (hidden by `repr=False`).

### 5. What would break if we removed it
If modules read `os.getenv("MAX_TOKENS_PER_PR")` directly everywhere:
- A typo like `MAX_TOKENS_PER_PR=abc` or `0` wouldn't crash at startup—it might crash 5 minutes into a run, or silently allow `0` tokens.
- Calling `load_dotenv()` would push `GITHUB_TOKEN` into `os.environ`, risking accidental leakage to subprocesses.

### 6. Honest weaknesses
- `Settings` uses a plain `@dataclass` with hand-written `_parse_*` helpers instead of `pydantic_core` / `pydantic-settings`, and it does **not** reject unknown/misspelled keys in `.env` (for example, `LLM_TIMOUT_S=90` with a typo is silently ignored and falls back to `300`).
- `load_settings()` defaults to `Path(".env")` relative to the current working directory—running `prreview` from `/tmp` instead of the repo root skips the repo's `.env` unless you pass env vars.

---

## 2. `budget.py` (Why `record_tokens` Never Raises)

### 1. In plain words + analogy
`BudgetGuard` is a simple stopwatch + token meter for a single PR review. Before every LLM call, `check_before_call()` checks whether we have already hit `max_tokens` or `max_seconds` and raises `BudgetExceeded` if so. After a call returns, `record_tokens(tokens_in, tokens_out)` adds those tokens to the counter—and **deliberately never raises an exception**, even if that single call pushed the total slightly over the budget.

**Analogy:** Think of a **prepaid taxi meter**. Before you get into a new ride (`check_before_call`), the driver checks if your balance is zero. Once you are *already* at your destination and the receipt prints ($105 on a $100 card), the cashier records the receipt (`record_tokens`) and hands you your bags—and only blocks you from starting the *next* trip!

### 2. Why THIS project needs it
- **Design Invariant 5 (Bounded execution):** Prevents runaway loops or giant PRs from burning 100k tokens or timing out on CPU Ollama.
- **Design Invariant 6 (Partial results over crashes):** If the LLM just spent 2 minutes generating valid JSON that pushed `tokens_used` from 39,950 to 40,080, throwing away an answer we *already paid for* would waste both time and partial findings.

### 3. The real code (`src/prreview/observability/budget.py`, lines 22–72)

```python
22:     def __init__(
23:         self,
24:         max_tokens: int,
25:         max_seconds: float,
26:         clock: Callable[[], float] = time.monotonic,
27:     ) -> None:
...
31:         self._start = clock()
32:         self.tokens_in = 0
33:         self.tokens_out = 0
...
44:     def exceeded_reason(self) -> str | None:
45:         """Return the exceeded budget reason without raising, or ``None`` if within budget."""
46:         if self.tokens_used >= self.max_tokens:
47:             return "token_budget"
48:         if self.elapsed_s() >= self.max_seconds:
49:             return "time_budget"
50:         return None
```
- **Line 26 (`clock: Callable[[], float] = time.monotonic`):** Accepts an injectable clock! Real runs use `time.monotonic` (a clock that never jumps backward if the system clock syncs), while unit tests pass `clock=lambda: now` to simulate 10.5 seconds passing instantaneously (`test_config_budget.py` lines 126–137).
- **Lines 46–50:** Checks `>=` on tokens first, then elapsed seconds.

```python
56:     def check_before_call(self) -> None:
57:         """Raise ``BudgetExceeded`` if no token or time budget remains for another call."""
58:         reason = self.exceeded_reason()
59:         if reason == "token_budget":
60:             raise BudgetExceeded(reason, used=float(self.tokens_used), limit=float(self.max_tokens))
61:         if reason == "time_budget":
62:             raise BudgetExceeded(reason, used=self.elapsed_s(), limit=float(self.max_seconds))
63: 
64:     def record_tokens(self, tokens_in: int, tokens_out: int) -> None:
65:         """Record token counts from a completed LLM call.
66: 
67:         Design note: recording never raises so an already-received LLM response can
68:         still be validated and returned; only the subsequent ``check_before_call()``
69:         blocks further calls (invariant 5 & 6).
70:         """
71:         self.tokens_in += max(0, tokens_in)
72:         self.tokens_out += max(0, tokens_out)
```
- **Lines 64–72:** Notice the `Design note` docstring explaining Invariants 5 & 6, plus `max(0, ...)` guarding against weird negative counts.

### 4. Try it
Run the budget tests (see Section 1's `pytest tests/test_config_budget.py`), or inspect the logic in Python:
```bash
source ~/.venvs/prreview/bin/activate
python -c '
from prreview.observability.budget import BudgetGuard, BudgetExceeded
g = BudgetGuard(max_tokens=100, max_seconds=60)
g.record_tokens(80, 50)
print("used:", g.tokens_used, "exceeded:", g.is_exceeded())
g.check_before_call()
'
```
Expected behavior: prints `used: 130 exceeded: True`, and then raises `BudgetExceeded: Budget exceeded (token_budget): used=130.0, limit=100.0`.

### 5. What would break if we removed it
If `record_tokens` raised `BudgetExceeded` immediately on overrun:
- A valid LLM response that pushed the counter to `40,050 / 40,000` would be discarded right before Pydantic could parse it, losing usable triage/explanation work we already waited 60 seconds for.
And if `BudgetGuard` didn't exist at all, a noisy PR could run dozens of LLM calls with zero limit.

### 6. Honest weaknesses
- `BudgetGuard` only enforces a **soft ceiling**: a single big prompt can exceed `max_tokens` on its one allowed call before the next call is blocked.
- `tokens_in += ...` has no `threading.Lock`: if multiple parallel analyst threads later share one `BudgetGuard` instance concurrently, updates could theoretically race (though CPython's GIL and low call frequency make collisions rare; adding a lock in Phase 4 is easy if needed).

---

## 3. `llm.py` (`Protocol`, `OllamaLLM`, `httpx`, `FakeLLM`, `LLMCache`, `call_json`)

### 1. In plain words + analogy
`llm.py` is the **only door** through which any code in this project talks to an LLM (`.agents/rules/05-llm-usage.md`).
- **`LLM` (`Protocol`)**: a structural interface ("duck typing contract") saying *any* object with a `.model` string and a `.chat(system, user, json_schema)` method returning `LLMResponse` counts as an LLM—no inheritance required!
- **`OllamaLLM`**: uses **`httpx`** (a modern Python HTTP library for sending web requests) to send an HTTP `POST` with JSON to local Ollama's `/api/chat` endpoint.
- **`FakeLLM`**: a test double that returns pre-written responses in order and records every prompt sent to it—zero network, zero GPU/CPU wait.
- **`LLMCache`**: saves valid LLM replies on disk under a SHA-256 hash filename so identical prompts return instantly without re-running Ollama.
- **`call_json`**: the central wrapper that checks `BudgetGuard`, checks `LLMCache`, calls `llm.chat(...)`, validates JSON with Pydantic, retries **at most once** on `ValidationError` (appending the error message), and lets `LLMError` propagate immediately.

```
call_json(llm, system, user, Schema, max_retries=1, cache=..., budget=...)
  |
  +--> 1. budget.check_before_call()         [raises BudgetExceeded if exhausted]
  +--> 2. cache.get(sha256_key)              [hit -> validate & return (0 tokens)]
  +--> 3. attempt 0: llm.chat(..., schema)   [LLMError -> raises immediately, NO retry]
  |        +--> budget.record_tokens(...)    [never raises]
  |        +--> Schema.model_validate_json()
  |               |-- valid   --> cache.put() + return parsed model
  |               |-- invalid --> append error[:500] to user prompt
  +--> 4. attempt 1 (retry): llm.chat(...)
           +--> valid   --> cache.put(original_key) + return
           +--> invalid --> raises ValidationError (caller falls back to tools-only!)
```

**Analogy:** Think of `call_json` as a **strict translator's office**:
- If the phone line is dead (`LLMError`: timeout, connection refused, HTTP 500), you hang up immediately—calling again 1 millisecond later won't fix a dead server.
- If the translator *did* answer, but wrote a messy form (`ValidationError`: missing JSON field), you hand the form back once with a red sticky note pointing at the mistake (`max_retries=1`). If it is still broken the second time, you reject it and fall back to deterministic output.

### 2. Why THIS project needs it
- **Decision D3:** Provider-swappable wrapper (`LLM` protocol), zero API cost with local Ollama `qwen2.5-coder:7b`, disk cache by `(prompt, model, params, schema)` for fast reproducible evaluation reruns and live demo prep.
- **Invariant 5 & 7:** Strict Pydantic validation on every LLM response, bounded retry (`max_retries=1`), bounded error echo (`MAX_RETRY_ERROR_CHARS = 500`), and budget checks.
- **Testing rule (`04-testing-and-evaluation.md`):** Tests never call a real LLM; `FakeLLM` and `httpx.MockTransport` test every retry and error path offline.

### 3. The real code (`src/prreview/llm.py`)

#### A. The `LLM` Protocol & What Ollama's `/api/chat` Request Looks Like (lines 41–145)
```python
41: class LLM(Protocol):
42:     """Minimal protocol implemented by real and fake LLM backends (decision D3)."""
43: 
44:     model: str
45: 
46:     def chat(
47:         self,
48:         system: str,
49:         user: str,
50:         json_schema: dict[str, Any] | None = None,
51:     ) -> LLMResponse: ...
```
Both `OllamaLLM` and `FakeLLM` satisfy `LLM` automatically without subclassing it (`mypy` checks this statically).

Now look at what `OllamaLLM.chat()` actually sends over HTTP to `http://localhost:11434/api/chat`:
```python
104:         payload: dict[str, Any] = {
105:             "model": self.model,
106:             "messages": [
107:                 {"role": "system", "content": system},
108:                 {"role": "user", "content": user},
109:             ],
110:             "stream": False,
111:             "options": {
112:                 "temperature": self.temperature,
113:                 "num_ctx": self.num_ctx,
114:             },
115:         }
116:         if json_schema is not None:
117:             payload["format"] = json_schema
```
- **Lines 106–110:** Standard chat array (`system` + `user` roles) with `"stream": False` so Ollama returns one complete JSON object rather than chunked tokens.
- **Lines 111–114:** Pins `temperature` (`0.0`) and context window `num_ctx` (`4096`) to fit in laptop RAM on CPU.
- **Lines 116–117:** Passes Pydantic's `schema.model_json_schema()` in Ollama's `"format"` field! This enables **constrained structured decoding** inside Ollama so the model is guided to emit valid JSON matching the schema—while we *still* validate it in Python afterwards (`05-llm-usage.md`).
- **Lines 120–145:** Opens `httpx.Client(timeout=..., transport=self._transport)`, catches `TimeoutException` / `RequestError` / non-200 HTTP status / malformed JSON into `LLMError`, and extracts `prompt_eval_count` (`tokens_in`) and `eval_count` (`tokens_out`). Passing `transport=httpx.MockTransport(handler)` lets `test_llm.py` intercept the real HTTP request without opening any network socket!

#### B. `FakeLLM` and `LLMCache` (lines 148–221)
```python
148: @dataclass
149: class FakeLLM:
...
158:     def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
164:         self.calls.append({"system": system, "user": user, "json_schema": json_schema})
165:         if self._index >= len(self.responses):
166:             raise LLMError("FakeLLM exhausted scripted responses")
167:         item = self.responses[self._index]
168:         self._index += 1
```
`FakeLLM` records every call in `self.calls` so tests can inspect the exact retry prompt (`test_llm.py` lines 131–136).

```python
181:     def make_key(*, model: str, system: str, user: str, params: dict[str, Any], json_schema: dict[str, Any]) -> str:
189:         payload = {"model": model, "system": system, "user": user, "params": params, "json_schema": json_schema}
196:         canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
197:         return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
```
Notice the cache key includes **all 5 inputs** (`model`, `system`, `user`, `params`, `json_schema`). Changing *any* one (e.g. changing `temperature` from `0.0` to `0.2` or updating a Pydantic field) automatically misses the old cache!

#### C. `call_json`: `LLMError` vs `ValidationError` and the Retry (lines 287–329)
```python
287:     for attempt in range(max_retries + 1):
288:         if budget is not None:
289:             budget.check_before_call()
290: 
291:         # Design note: LLMError (network/timeout/HTTP 500) propagates immediately;
292:         # only schema/JSON ValidationError triggers the bounded retry (invariant 7).
293:         resp = llm.chat(system=system, user=current_user, json_schema=json_schema)
294:         total_in += resp.tokens_in
295:         total_out += resp.tokens_out
296:         if budget is not None:
297:             budget.record_tokens(resp.tokens_in, resp.tokens_out)
298: 
299:         try:
300:             parsed = schema.model_validate_json(resp.text)
301:         except ValidationError as exc:
302:             if attempt < max_retries:
303:                 truncated_error = str(exc)[:MAX_RETRY_ERROR_CHARS]
304:                 current_user = (
305:                     f"{user}\n\nPrevious output failed validation:\n{truncated_error}\n"
306:                     "Return valid JSON matching the schema."
307:                 )
308:                 continue
...
317:             raise
318: 
319:         if cache is not None and cache_key is not None:
320:             cache.put(cache_key, resp)
```
Look at two subtle details here:
1. **`LLMError` vs `ValidationError`:** `llm.chat(...)` is *outside* the `try ... except ValidationError`. So `LLMError` (HTTP 500, timeout, connection refused) immediately exits `call_json` without retrying (`test_llm.py` lines 83–112 assert `calls == 1`). Only `ValidationError` (bad JSON or wrong fields) triggers `attempt == 1` (`calls == 2`).
2. **Cache save on retry:** Line 320 saves `resp` under `cache_key` (computed from the *original* `user` prompt), so if a prompt needed 1 retry to succeed, future runs get the valid cached answer on the first try!

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_llm.py
```
Expected behavior: all 9 unit tests pass offline in `< 1s` (`test_ollama_integration_smoke` is skipped because of `-m 'not integration and not docker'`).
To test the JSON payload shape of `call_json` + `FakeLLM` in one line:
```bash
python -c '
from pydantic import BaseModel
from prreview.llm import FakeLLM, call_json
class Out(BaseModel):
    ok: bool
llm = FakeLLM(["bad json", "{\"ok\": true}"])
print(call_json(llm, "sys", "hi", Out))
print("calls:", len(llm.calls))
'
```
Expected behavior: prints `ok=True` and `calls: 2` (retried once with the validation error).

### 5. What would break if we removed it
- Without `call_json`: every agent would copy-paste HTTP requests, JSON parsing, retry loops, and cache lookups (violating DRY and `.agents/rules/05-llm-usage.md`).
- Without `FakeLLM` and `MockTransport`: running unit tests would require a running Ollama server and take ~10–30 seconds per LLM call on CPU.

### 6. Honest weaknesses
- **Cache hit vs budget check order:** Look at lines 254–275: `budget.check_before_call()` runs *before* `cache.get(cache_key)`. Even if an answer is already cached on disk (costing 0 tokens and ~1 ms), `call_json` still blocks it if `budget` is already exhausted.
- **No cache size limit or TTL:** `.cache/llm/` grows forever unless cleared manually.
- **Logs vs JSONL trace:** `call_json` logs token counts to Python's `logging`, while `TraceLogger` reads totals from `AgentReport`. That means if `call_json` fails after 2 attempts and a node catches `ValidationError` to return a deterministic fallback `AgentReport(tokens_in=0)`, the node's trace line might show `0` tokens unless the node reads `budget` or sums tokens itself.

---

## 4. `trace.py` (JSONL, Decorators & Closures from Scratch, `traced()` with `agent` vs `None`)

### 1. In plain words + analogy
**JSONL** (JSON Lines) is a plain text file where **every single line is one valid JSON object**—easy to append one line at a time as nodes finish, and easy to read later with Python or `jq`.

To understand `traced()`, we need two core Python ideas from scratch:
1. **Closure:** a function defined *inside* another function that remembers the outer function's variables (like `node_name`, `agent`, `trace_logger`) even after the outer function finishes returning!
2. **Decorator (`@traced(...)`):** Python syntax sugar that wraps a function `fn` inside a new function `wrapper` so extra work (timing, logging, error catching) runs automatically before and after `fn`.
   `@traced("security", agent="security")` above `def run_security(state): ...` is literally shorthand for:
   `run_security = traced("security", agent="security")(run_security)`.

And what does `traced()` do when `fn` crashes?
- If **`agent` is set** (e.g., `agent="security"`): it catches the exception, writes a `"failed"` trace line, and **returns** `{"reports": [AgentReport(agent="security", status="failed", ...)]}`—so sibling analysts keep running!
- If **`agent` is `None`** (e.g., `ingest` or `synthesize`): it writes a `"failed"` trace line and **re-raises** the exception—because the whole pipeline cannot continue without `PRContext` or `FinalReview`!

**Analogy:** A decorator is a **black-box flight recorder** clipped around an engine:
- For one of three redundant engines (`agent="security"`), if it catches fire, the recorder logs the crash and reports *"Engine 3 offline"* so the plane lands on the other two engines.
- For the main cockpit navigation (`agent=None`), the recorder still logs the failure before sounding the full abort alarm (`raise`).

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`) & Spec §5:** Every LangGraph node must write a JSONL trace line `(node, status, seconds, tokens)` without storing sensitive prompts or untrusted code.
- **Invariant 6 (Partial results beat crashes):** Converting analyst exceptions into `AgentReport(status="failed")` isolates failures cleanly.
- **Course link:** Ch. 1 (workflows and execution traces).

### 3. The real code (`src/prreview/observability/trace.py`, lines 22–74, 115–182)

```python
22: _current_trace_logger: contextvars.ContextVar[TraceLogger | None] = contextvars.ContextVar(
23:     "prreview_trace_logger",
24:     default=None,
25: )
...
49:     def write(self, *, node: str, status: str, seconds: float, tokens_in: int = 0, tokens_out: int = 0, error: str | None = None) -> TraceRecord:
60:         safe_error = error[:MAX_TRACE_ERROR_CHARS] if error is not None else None
61:         record = TraceRecord(
62:             ts=datetime.now(tz=UTC).isoformat(),
...
71:         self.trace_dir.mkdir(parents=True, exist_ok=True)
72:         with self.path.open("a", encoding="utf-8") as fh:
73:             fh.write(record.model_dump_json() + "\n")
```
- **Lines 22–25 (`ContextVar`):** Think of a `ContextVar` as a thread/async-safe hidden global variable scoped to one review run. That lets nodes decorated at import time (`@traced("synthesize", agent=None)`) automatically pick up whichever `TraceLogger` the active run bound with `set_current_trace_logger(...)`!
- **Lines 60–73:** Truncates any error to `500` chars (`MAX_TRACE_ERROR_CHARS`), validates the row with Pydantic (`TraceRecord`), and appends one JSON line (`+ "\n"`) to `<trace_dir>/<run_id>.jsonl`.

Now trace the 3-level nested closure inside `traced()`:
```python
115: def traced(
116:     node_name: str,
117:     *,
118:     agent: AgentName | None = None,
119:     trace_logger: TraceLogger | None = None,
120: ) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
129:     def decorator(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
130:         @functools.wraps(fn)
131:         def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
132:             active_logger = trace_logger or _current_trace_logger.get()
133:             started = time.perf_counter()
...
139:             try:
140:                 result = fn(*args, **kwargs)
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
158:                             AgentReport(
159:                                 agent=agent,
160:                                 status="failed",
161:                                 errors=[error_text],
162:                                 latency_s=round(elapsed, 6),
163:                             )
164:                         ]
165:                     }
166:                 raise
167: 
168:             elapsed = time.perf_counter() - started
169:             status, tokens_in, tokens_out, error_text = _extract_metrics(result, agent)
170:             if active_logger is not None:
171:                 active_logger.write(...)
179:             return result
181:         return wrapper
183:     return decorator
```
Why **three** nested functions (`traced` -> `decorator` -> `wrapper`)?
- Because `@traced("security", agent="security")` takes *arguments*! Python first calls `traced(...)`, which returns `decorator`; Python then passes `fn` to `decorator(fn)`, which returns `wrapper`.
- **Line 130 (`@functools.wraps(fn)`):** Copies `fn.__name__` and docstring onto `wrapper` so debugging/LangGraph node inspection still sees the original function name.
- **Lines 132, 139–166:** Looks up `trace_logger` (explicit parameter or `ContextVar`), times `fn` with `time.perf_counter()`, and on crash branches on `if agent is not None:` vs `raise`.
- **Line 169 (`_extract_metrics`):** On success, inspects `result["reports"]` (filtering by `agent` if provided) to aggregate `tokens_in`, `tokens_out`, any `errors`, and compute the worst status (`"failed"` > `"partial"` > `"ok"`).

### 4. Try it
Run the trace test suite and also run a quick pure-Python closure/decorator demo:
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_trace.py
```
And to see a 3-line closure + decorator in plain Python (works even outside the venv):
```bash
python3 -c '
def outer(tag):
    def wrap(fn):
        def inner(x): return f"[{tag}] {fn(x)}"
        return inner
    return wrap
@outer("INFO")
def greet(name): return f"hi {name}"
print(greet("Mohamed"))
'
```
Expected behavior: `pytest tests/test_trace.py` passes all 3 tests (proving prompts/LLM outputs never appear in `.jsonl`, analyst crashes return a failed `AgentReport`, and non-analyst crashes re-raise); the pure-Python snippet prints `[INFO] hi Mohamed`.

### 5. What would break if we removed it
- Without `traced(..., agent="security")`: an unhandled crash inside Semgrep or tree-sitter would crash the entire LangGraph run, throwing away Dependency and Debt results (violating Invariant 6).
- Without `TraceLogger`: we could not measure p50/p95 latency or token cost for Phase 6 evaluation (`docs/EVALUATION.md`), nor debug which node slowed down a PR review.

### 6. Honest weaknesses
- `_extract_metrics` only extracts token counts if `result["reports"]` contains `AgentReport` objects; non-analyst nodes like `Synthesizer` (`agent=None`) returning `{"final": FinalReview(...)}` will currently log `tokens_in=0, tokens_out=0` in the trace unless `Synthesizer` also updates metrics or `trace.py` is extended in Phase 4.
- `TraceLogger.write` opens and appends to the `.jsonl` file without a `threading.Lock`—fine for small single lines on Linux, though adding a lock is cleaner when parallel analysts finish at the exact same millisecond.

---

## Check Questions (Answers at the bottom)

1. Why does `config.py` use `dotenv_values()` instead of `load_dotenv()`, and what is the override priority among defaults, `.env`, and `os.environ`?
2. Why does `BudgetGuard.record_tokens()` never raise `BudgetExceeded`, whereas `call_json()` does NOT retry `LLMError`?
3. What is the difference in behavior when a function decorated with `@traced("x", agent="debt")` raises `RuntimeError` versus `@traced("y", agent=None)`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `dotenv_values()` reads `.env` into a local dictionary without injecting values into `os.environ`, preventing `.env` secrets (like `GITHUB_TOKEN`) from leaking into `git` subprocesses or Docker containers. Priority order (lowest to highest) is: built-in defaults in `Settings` < `.env` file < process `os.environ`.
2. `record_tokens()` never raises so that an already-received, valid LLM response can still be parsed and kept rather than wasted—only the *next* `check_before_call()` stops further calls (Invariants 5 & 6). `call_json()` does not retry `LLMError` because timeouts, connection errors, and HTTP 500s indicate server/transport failures rather than malformed JSON from the model; only Pydantic `ValidationError` triggers the bounded retry (`max_retries=1`).
3. With `agent="debt"`, `traced()` catches the exception, logs a `"failed"` trace record, and returns `{"reports": [AgentReport(agent="debt", status="failed", ...)]}` so sibling analysts keep running (Invariant 6). With `agent=None`, it logs the `"failed"` trace record and re-raises the exception because core pipeline stages (`ingest`, `synthesize`) cannot be skipped.

</details>
