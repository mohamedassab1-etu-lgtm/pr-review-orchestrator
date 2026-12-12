# Part 36 — The Web App: HTTP, FastAPI, `create_app()` and `prreview serve`

**Estimated reading time:** 25 minutes
**Phase:** 7a (web backend), commit `e0c90a0`
**Files:** [`src/prreview/web/app.py`](../../src/prreview/web/app.py), [`src/prreview/cli.py`](../../src/prreview/cli.py) (command `serve`), [`pyproject.toml`](../../pyproject.toml) (extra `web`), [`tests/test_web_backend.py`](../../tests/test_web_backend.py)

Phases 1 to 6 gave you a pipeline that runs from the terminal. Phase 7 puts a **web page** in front of it,
so the professor can watch a review happen live. This part covers the bottom layer: what a web server is,
how ours is built, and how you start it. Parts 37 and 38 cover its security and how it runs reviews.

Where Phase 7 sits:

```text
 Browser (Phase 7b, parts 40-41)
   |  HTTP requests  (GET /api/status, POST /api/runs, ...)
   v
 Web server: FastAPI app  (Phase 7a, parts 36-39)        <- this part
   |  starts a subprocess:  python -m prreview review ...
   v
 The same CLI pipeline as Phases 1-6 (frozen, untouched)
   |
   v
 reports/ui/<run_id>/final.json, report.md, trace.jsonl
```

The server **never analyses code itself**. It only receives requests, starts the normal CLI, and reads
the files that the CLI writes.

---

## 1. HTTP and a local server, from zero

### In plain words
- **HTTP** (HyperText Transfer Protocol): the language a browser and a server use. The browser sends a
  **request**, the server sends back a **response**. One request, one response, then done.
- A **request** has a **method** (`GET` = "give me something", `POST` = "do something / here is data"),
  a **path** (`/api/status`), **headers** (small `name: value` labels, like `Host: 127.0.0.1:8765`), and
  sometimes a **body** (data, here always JSON).
- A **response** has a **status code** (`200` OK, `400` bad input, `401` not logged in, `403` forbidden,
  `404` not found, `409` conflict, `413` too large), headers, and a body.
- **JSON**: text format for data, `{"verdict": "comment", "impact": 27}`. Python dicts map to it directly.
- An **API endpoint** (or **route**): one method + one path that the server knows how to answer.
- A **server** is a program that waits for requests on a **port** (a numbered door on the machine; ours is
  `8765`).
- **`127.0.0.1`** (also called `localhost` or **loopback**) means "this machine only". A server that
  **binds** (listens) on `127.0.0.1` cannot be reached from another computer. `0.0.0.0` means "every
  network card", so anyone on the same Wi-Fi could connect.

**Analogy.** The server is a counter clerk in a closed office. The port is the window number. A request is a
form you slide under the window: the form type (method), the department (path), stamps on the form
(headers), and the content (body). The clerk slides back a reply with a code on top: "200 done",
"401 show your badge", "404 no such department". Binding on `127.0.0.1` means the window opens onto an
inside corridor only, not onto the street.

```text
 Browser                                   Server (127.0.0.1:8765)
   | GET /api/status                         |
   | Host: 127.0.0.1:8765                    |
   | X-Prreview-Token: abc...                |
   |---------------------------------------->|
   |                                         |  checks, then runs api_status()
   |   200 OK                                |
   |   Content-Type: application/json        |
   |   {"docker": {...}, "ollama": {...}}    |
   |<----------------------------------------|
```

### Why this project needs it
- The professor expects a **live demo** (`docs/HANDOFF.md` section 1). A terminal that prints JSON is
  hard to follow on a projector. A page with a pipeline diagram and a verdict banner is not.
- Decision **D9** was revised on 2026-12-11 from "CLI + JSON/Markdown" to "CLI + JSON/Markdown + local
  single-user web UI". "Single-user" and "local" are deliberate: one person, one machine, no accounts.
- Course link, **Ch.1 (workflows, evals and traces)**: the web UI shows the trace of each node live. It
  makes the fixed workflow *visible*, it does not change it.

### What would break without it
Nothing in the pipeline: the CLI still works (`prreview review ...`). You would lose the demo: no live
pipeline, no replays, no evaluation page. The web layer is a **viewer and launcher**, not a new brain.

### Defense line
"The web app is a thin local viewer and launcher over the exact CLI we evaluated; it binds to loopback only
and never analyses code itself."

---

## 2. FastAPI, uvicorn and ASGI: who does what

### In plain words
- **FastAPI**: a Python library where you write a normal function, put a **decorator** on it
  (`@api.get("/status")`), and it becomes an endpoint. FastAPI reads the type hints to validate inputs
  (with pydantic, which you already know from Part 02) and turns your returned `dict` into JSON.
- **uvicorn**: the actual server program. It opens the port, reads raw bytes from the network, and hands
  each request to FastAPI. FastAPI is the kitchen; uvicorn is the waiter at the door.
- **ASGI** (Asynchronous Server Gateway Interface): the agreed shape of the conversation between uvicorn and
  FastAPI. An ASGI app is just a function `app(scope, receive, send)`: `scope` describes the request,
  `receive()` reads the body, `send()` writes the response. You will see this shape in our middleware.
- **`async def`** vs **`def`**: an `async` function can pause while waiting (for example, for the next
  trace line) without blocking other requests. FastAPI runs plain `def` routes in a thread pool, so a slow
  file read does not freeze the server either.

**Analogy.** uvicorn is the restaurant's front door and waiter, ASGI is the order slip format, FastAPI is
the kitchen with one cook per dish (route), pydantic is the cook who checks the ingredients before cooking.

### Why these two
- They are installed as an **optional extra** so the core tool does not need them:

```toml
# pyproject.toml, line 30
web = ["fastapi>=0.115", "uvicorn>=0.30"]
```

  Install with `pip install -e ".[web]"`. The exact versions that ran are pinned in `requirements.lock`:
  `fastapi==0.167.0`, `uvicorn==0.55.0` (with `starlette==1.10.0`, the toolkit FastAPI is built on).
- FastAPI reuses pydantic v2, which is already the project's contract language (invariant 7, typed
  contracts). Request bodies such as `CreateRunRequest` are pydantic models, so a bad body is refused
  before any of our code runs.
- **Never inside the sandbox** (D8): the analyser Docker image must not contain or import the web code. A
  test checks this (see section 5).

> **Doc vs code note.** The 7a prompt said "versions pinned like the other dependencies". In
> `pyproject.toml` the project uses minimum versions (`>=`) for every dependency, and the exact pins live in
> `requirements.lock`. So the web extra follows the same rule as the rest; it is just not pinned in
> `pyproject.toml` itself.

### Defense line
"uvicorn is the network server, FastAPI maps paths to typed Python functions, and pydantic validates every
request body, which is the same contract tool as the rest of the pipeline."

---

## 3. `create_app()`: the factory that builds the server

### In plain words
A **factory function** is a function that builds and returns an object, instead of creating it once at
import time. `create_app()` builds a fresh FastAPI app each time it is called, with the settings you give it.

**Analogy.** Instead of one fixed shop, you have a blueprint. Each test builds its own small shop from the
blueprint, with its own fake staff, and throws it away after.

### Why this project needs it
Tests need to inject fakes: a temporary run folder, a known token, a **fake child command** instead of a real
review. A global app created at import time could not be configured like that. Every test in
`tests/test_web_backend.py` calls `create_app(..., manager=mgr)` with its own `RunManager`.

### The real code

`src/prreview/web/app.py`, lines 160 to 214 (shortened):

```python
160 def create_app(
161     settings: Settings | None = None,
162     *,
163     security: WebSecurityConfig | None = None,
164     repo_root: Path | None = None,
165     runs_dir: Path | None = None,
166     manager: RunManager | None = None,
167 ) -> Any:
169     cfg = settings or load_settings()
170     root = (repo_root or Path(__file__).resolve().parents[3]).resolve()
172     if security is None:
173         allowed_roots = compute_allowed_roots(cfg, root)
174         sec = WebSecurityConfig(host=DEFAULT_HOST, port=DEFAULT_PORT, allowed_roots=allowed_roots)
175     else:
176         validate_bind_host(security.host, unsafe_bind=security.unsafe_bind)
            ...
187     effective_runs_dir = (runs_dir or (root / "reports" / "ui")).resolve()
188     run_mgr = manager or RunManager(runs_dir=effective_runs_dir, settings=cfg, repo_root=root, security=sec)
195     @asynccontextmanager
196     async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
197         run_mgr.startup()
198         try:
199             yield
200         finally:
201             run_mgr.shutdown()
203     fastapi_app = FastAPI(
204         title="PR Review Orchestrator Demo API",
205         docs_url=None,
206         redoc_url=None,
207         openapi_url=None,
208         lifespan=lifespan,
209     )
```

Line by line:
- **169**: settings come from the caller (tests) or from `.env`/defaults (`load_settings()`, Part 03).
- **170**: `root` is the project folder. `parents[3]` climbs `web/ -> prreview/ -> src/ -> project`. This
  means the server must run from a **source checkout**, not from an installed wheel (see weaknesses).
- **172-176**: a `WebSecurityConfig` holds host, port, the token and the allowed repo roots. If one is
  given, its host is checked again (`validate_bind_host`): even a test cannot build an app bound to a
  public address by accident.
- **187-188**: review results go to `reports/ui/<run_id>/`. The `RunManager` (Part 38) is the object that
  queues and runs reviews.
- **195-201**: the **lifespan** is code that runs once when the server starts (before `yield`) and once when
  it stops (after `yield`). At start, `startup()` marks runs left "running" by a crash as failed and starts a
  worker thread. At stop, `shutdown()` kills any review still running. No orphan processes.
- **205-207**: FastAPI normally publishes automatic documentation pages (`/docs`, `/redoc`, `/openapi.json`).
  They are switched **off**: they would be extra public pages that do not need the token and that describe
  every endpoint to an attacker. Our real docs are in `docs/WEB_API.md`.

### The routes (endpoints)

Lines 230 to 331 register 20 routes. Two are public; eighteen sit under `/api` and need the token:

```text
PUBLIC (no token)                  why public
  GET  /                           the page itself (index.html); the token arrives in its URL
  GET  /static/{asset_path}        CSS and JavaScript files of the page

/api  (token required on every one: APIRouter(dependencies=[Depends(require_api_token)]))
  GET  /api/status                 preflight: Docker, image, Ollama, memory, git tag   (Part 39)
  GET  /api/about                  invariants, deferred items
  GET  /api/scenarios              toy branches + demo scenarios + benchmark examples   (Part 39)
  GET  /api/replays, /{name}       pre-recorded runs                                    (Part 39)
  GET  /api/eval/summary|final|runs|runs/{id}|stress|manifest   evaluation results      (Part 39)
  POST /api/runs                   start a review                                       (Part 38)
  GET  /api/runs, /{id}, /{id}/report.md                        list and read runs
  GET  /api/runs/{id}/events       live progress as Server-Sent Events                  (Part 38)
  POST /api/runs/{id}/cancel       stop a review                                        (Part 38)
  POST /api/github/preview         optional: read-only PR preview                       (Part 39)
```

The key line, `app.py` line 244:

```python
244     api = APIRouter(prefix="/api", dependencies=[Depends(require_api_token)])
```

- An **APIRouter** is a group of routes. `prefix="/api"` puts all of them under `/api`.
- A **dependency** (`Depends(...)`) is a function FastAPI runs *before* the route. Here it is
  `require_api_token` (lines 224-228), which raises `WebValidationError(..., status_code=401)` when the
  `X-Prreview-Token` header is missing or wrong. Because the dependency is on the **router**, no API route
  can forget it. A new endpoint added later is protected automatically.

Two **exception handlers** (lines 216-222) turn our own errors into clean JSON answers:
`WebValidationError` -> its status code (400, 401, 403, 404, 413) and `RunConflictError` -> `409`. So a bad
input gives `{"detail": "..."}`, never a Python traceback page.

A typical route is one line that calls a plain function from another module:

```python
246     @api.get("/status")
247     def api_status(refresh: bool = False) -> dict[str, Any]:
248         return get_system_status(cfg, repo_root=root, cache_ttl_s=0.0 if refresh else 5.0)
```

`refresh: bool = False` is a **query parameter**: `/api/status?refresh=true`. FastAPI converts and
validates it from the type hint. This "thin route, logic elsewhere" pattern follows the coding standard
(small functions, I/O in thin adapters, logic testable without HTTP).

### Try it
List every route the factory builds (no server, no network; writes only to your scratch folder):
```bash
source ~/.venvs/prreview/bin/activate && python -c "
from pathlib import Path
from prreview.web.app import create_app
app = create_app(runs_dir=Path('/tmp/prreview-ui-demo'))
for r in app.routes:
    sub = getattr(r, 'original_router', None)
    for x in (sub.routes if sub else [r]):
        print(','.join(sorted(x.methods)), x.path)
" && rm -rf /tmp/prreview-ui-demo
```
Expected: 20 lines, from `GET /` and `GET /static/{asset_path:path}` to `POST /api/github/preview`.
(`original_router` is how FastAPI 0.167 stores an included router; another version may name it differently.)

Then talk to the app **in-process** with FastAPI's `TestClient` (it fakes HTTP inside Python; no port is
opened):
```bash
source ~/.venvs/prreview/bin/activate && python -c "
from pathlib import Path
from fastapi.testclient import TestClient
from prreview.web.app import create_app
from prreview.web.security import WebSecurityConfig
app = create_app(security=WebSecurityConfig(token='demo-token'), runs_dir=Path('/tmp/prreview-ui-demo'))
with TestClient(app, base_url='http://127.0.0.1:8765') as c:
    print(c.get('/api/about').status_code, c.get('/api/about').json())
    print(c.get('/api/about', headers={'X-Prreview-Token': 'demo-token'}).status_code)
    print(c.get('/', headers={'Host': 'evil.example'}).status_code)
" 2>&1 | tail -3 && rm -rf /tmp/prreview-ui-demo
```
Expected output:
```text
401 {'detail': 'Missing or invalid X-Prreview-Token'}
200
403
```
No token: 401. Right token: 200. A foreign `Host` header: 403 (Part 37 explains why).

### What would break if it were removed
- Without the router-level dependency, each route would need its own token check; forget it once and
  `/api/runs` (which starts processes) is open to any web page that can reach the port.
- Without the lifespan, a server stopped in the middle of a review would leave a `python -m prreview review`
  process (and maybe a Docker container) running in the background, eating the little RAM WSL has.
- Without the factory, the 11 backend tests could not inject a fake child command, so every test would run
  a real review.

### Honest weaknesses
- `parents[3]` ties the server to the source layout. The handoff notes the same for the demo code: it
  needs a source checkout, not a `pip install` from a wheel.
- Routes return `dict[str, Any]`, not pydantic **response** models. Inputs are typed; outputs are checked
  only by tests. A reviewer can call this a gap in invariant 7 (typed contracts at every boundary).
- The evaluation endpoints re-read files on every call. Fine for one user; not built for traffic.

### Defense line
"`create_app()` is a factory so tests can inject fakes; every `/api` route sits behind one router-level token
dependency, and the lifespan hook guarantees no review process outlives the server."

---

## 4. The middleware: the guard at the front door

### In plain words
A **middleware** is code that wraps the whole app: every request passes through it *before* any route, and
every response passes through it *on the way out*. Think of the security desk in a building lobby: it checks
everyone, whatever floor they are going to, and stamps every parcel that leaves.

### The real code
`_SecurityGuardMiddleware`, `app.py` lines 85 to 157. Only the outline here; Part 37 explains each check.

```python
110   if not is_allowed_host_header(headers_map.get("host"), self._allowed_hosts):
111       await _send_json_error(send, status_code=403, detail="Invalid Host header", is_api=is_api)
112       return
115   if not is_allowed_origin_header(method, headers_map.get("origin"), self._allowed_origins):
116       await _send_json_error(send, status_code=403, detail="Forbidden Origin header", is_api=is_api)
117       return
126   if content_len > self.security.max_body_bytes:
127       await _send_json_error(send, status_code=413, detail="Request body too large", is_api=is_api)
          ...
148   async def send_with_headers(message: dict[str, Any]) -> None:
149       if message.get("type") == "http.response.start":
150           existing = [(k, v) for (k, v) in (message.get("headers") or []) if k.lower() not in sec_names]
151           message = {**message, "headers": existing + sec_headers}
152       await send(message)
```

- **110-117**: wrong `Host` or foreign `Origin` -> stop with 403 before any route runs.
- **119-128 and 133-140**: the body is capped at 64 KB (`MAX_REQUEST_BODY_BYTES` in `security.py`), both by
  the declared `Content-Length` and by counting the bytes actually received (a client can lie about the
  length).
- **148-152**: every response, public page or API, leaves with the security headers (CSP, `nosniff`,
  `no-referrer`, and `Cache-Control: no-store` on `/api`). Line 150 first removes any copy a route may have
  set, so the guard always has the last word.
- Line 332, `fastapi_app.add_middleware(...)`, is what installs it around everything.

The order of checks for one request:

```text
request -> [middleware: Host? Origin? body size?] -> [router dependency: token?] -> route function
                 403         403        413                    401                   200 / 400 / 404 / 409
response <- [middleware adds CSP, nosniff, no-referrer, no-store] <------------------------
```

### Why a "pure ASGI" middleware and not the easy kind
FastAPI offers a simpler `BaseHTTPMiddleware`. It collects the response before passing it on. That is fine
for a JSON answer, but it would **hold back the live stream** of progress events (`/api/runs/{id}/events`)
until the review ends, so the pipeline diagram would freeze. The docstring says it directly: "without
buffering SSE". Writing it at the ASGI level (`scope, receive, send`) lets each event go out immediately.

### What would break if it were removed
No Host check (DNS rebinding works), no Origin check (CSRF works), no body cap (a 1 GB POST eats memory), no
CSP (an injected script from a finding could run). Part 37 shows each attack.

### Defense line
"One ASGI middleware checks Host, Origin and body size before any route and stamps the security headers on
every response, written at the ASGI level so the live event stream is never buffered."

---

## 5. `prreview serve`: starting the server

### In plain words
A new CLI command (added to `cli.py`, which the freeze rules allow for *new* commands only). It builds the
security config, creates the app, prints a URL that contains a fresh random token, and hands the app to
uvicorn.

### The real code
`src/prreview/cli.py`, lines 578 to 646 (shortened):

```python
578 def serve(port=8765, host="127.0.0.1", allow_root=None, open_browser=False, unsafe_bind=False) -> None:
        ...
606         import secrets
607         import webbrowser
609         import uvicorn
611         from prreview.web.app import create_app
            ...
619         settings = load_settings()
620         bound_host = validate_bind_host(host, unsafe_bind=unsafe_bind)
621         repo_root = Path(__file__).resolve().parents[2]
622         allowed_roots = compute_allowed_roots(settings, repo_root, allow_root or [])
623         token = secrets.token_urlsafe(32)
            security = WebSecurityConfig(host=bound_host, port=port, unsafe_bind=unsafe_bind,
                                         token=token, allowed_roots=allowed_roots)
            web_app = create_app(settings=settings, security=security, repo_root=repo_root)
633         launch_url = f"http://{url_host}:{port}/?token={token}"
634         typer.echo(f"PR Review Web UI listening on {launch_url}")
635         typer.echo(f"API header: X-Prreview-Token: {token}", err=True)
637         if open_browser:
638             try:
639                 webbrowser.open(launch_url)
640             except Exception:
641                 pass
643         uvicorn.run(web_app, host=bound_host, port=port, log_level="warning")
644     except (WebValidationError, ImportError, ValueError, OSError) as exc:
645         typer.echo(_format_single_line_error(exc), err=True)
646         raise typer.Exit(code=1) from None
```

Line by line:
- **606-611 (imports inside the function)**: FastAPI and uvicorn are imported only when you run `serve`. So
  `prreview ingest` and `prreview review` keep working on a machine without the `web` extra, and the
  analyser container never loads them. If the extra is missing, the `ImportError` is caught at 644 and you
  get one clean error line.
- **620**: `validate_bind_host` (`security.py` lines 94-104) refuses anything that is not loopback
  (`127.0.0.1`, `localhost`, `::1`, or any `127.x.x.x`) unless you pass `--unsafe-bind`. Safe by default;
  unsafe only by an explicit, ugly flag.
- **622**: the repo folders a review may read (project `data/repos`, the toy and demo repos,
  `PRREVIEW_WORKDIR`, plus any `--allow-root PATH`). Part 37.
- **623**: `secrets.token_urlsafe(32)` makes 32 random bytes (about 43 characters) from the operating
  system's secure random source. A **new** token at every launch: an old URL stops working after a restart.
- **633-635**: the URL with `?token=...` is printed for you to open. The page reads the token from the URL
  once, then removes it from the address bar (Part 40). The server itself never accepts the token from the
  URL on `/api` calls, only from the header (the test checks `?token=` gives 401).
- **643**: uvicorn starts and blocks until you press Ctrl+C. `log_level="warning"` keeps the terminal quiet.

Typical use, from `docs/DEMO.md`:
```bash
prreview serve --open
```
Output (the token changes every time):
```text
PR Review Web UI listening on http://127.0.0.1:8765/?token=Xq3...long-random...
API header: X-Prreview-Token: Xq3...long-random...
```

### Try it
The refusal of a public bind, without starting anything:
```bash
source ~/.venvs/prreview/bin/activate && python -c "
from prreview.web.security import validate_bind_host
print(validate_bind_host('127.0.0.1'))
try: validate_bind_host('0.0.0.0')
except Exception as e: print(type(e).__name__, e)
"
```
Expected:
```text
127.0.0.1
WebValidationError Refusing non-loopback bind host '0.0.0.0' without --unsafe-bind
```

Two light tests that cover this part (one per command):
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_auth_token_required_and_security_headers
```
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_sandbox_entry_never_imports_web
```
Expected: one `.` and `1 passed` each. The first checks 401 without a token, 401 with `?token=` in the URL,
200 with the header, and the CSP, `nosniff`, `no-referrer` and `no-store` headers. The second imports the
sandbox entry point in a fresh Python and asserts that no `prreview.web`, `fastapi` or `uvicorn` module got
loaded (D8: nothing but the analysers in the container).

### What would break if it were removed
- Without `validate_bind_host`, `prreview serve --host 0.0.0.0` on a café Wi-Fi would expose an endpoint that
  runs git on your disk to everyone nearby (the token would be the only lock left).
- With a fixed token instead of a per-launch one, a token copied once (screenshot, shell history) would work
  forever.

### Honest weaknesses
- The token is printed in the terminal and is in the first URL, so it lands in the browser history for that
  one visit. Acceptable for a single-user local tool; not for a shared machine.
- Lines 640-641 swallow every error from `webbrowser.open` with `except Exception: pass`. The 7a prompt asked
  for exactly that ("skip silently"), but it breaks the coding standard "never swallow errors silently". If
  the browser does not open, you just copy the printed URL.
- There is **no HTTPS**. On loopback the traffic never leaves the machine, so this is normal for local tools;
  with `--unsafe-bind` the token would cross the network in clear text.

### Defense line
"`prreview serve` refuses any non-loopback address unless forced, creates a fresh random token per launch, and
imports the web stack lazily so the CLI and the sandbox never depend on it."

---

## 6. One-page recap

```text
prreview serve
   |-- validate_bind_host("127.0.0.1")      loopback only (or --unsafe-bind)
   |-- token = secrets.token_urlsafe(32)    new at each launch
   |-- create_app(settings, security)       factory
   |      |-- RunManager                    queue + subprocess per review (Part 38)
   |      |-- lifespan: startup / shutdown  orphan cleanup, kill children on stop
   |      |-- docs pages OFF
   |      |-- GET /, /static/*              public
   |      |-- /api/* (18 routes)            token dependency on the router
   |      `-- _SecurityGuardMiddleware      Host, Origin, 64 KB body, security headers (Part 37)
   `-- uvicorn.run(app, host, port)         the network server
```

| Concept | One-sentence defense |
|---|---|
| Local web UI (D9) | "A thin local viewer and launcher over the evaluated CLI, for the live demo; it never analyses code." |
| FastAPI + uvicorn | "uvicorn serves the port, FastAPI maps paths to typed functions, pydantic validates bodies." |
| `create_app()` | "A factory so tests inject fakes; one router-level dependency protects all 18 API routes." |
| Middleware | "Checks Host, Origin and body size first and stamps security headers last, without buffering the stream." |
| `prreview serve` | "Loopback by default, a fresh token per launch, lazy imports so the core never needs the web stack." |

---

## Check Questions

1. Why is `require_api_token` attached to the `APIRouter` and not written inside each route function?
2. A friend runs `prreview serve --host 0.0.0.0`. What happens, and what would they need to type to force
   it? Why is that design called "safe by default"?
3. Why did the project write the middleware at the ASGI level (`scope, receive, send`) instead of using
   FastAPI's simpler `BaseHTTPMiddleware`?

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. A dependency on the router runs before **every** route in that router, including routes added later. If
   each route checked the token itself, one forgotten check would leave that endpoint open, and
   `POST /api/runs` starts processes on the machine. One place to check = one place to get right
   (`app.py` line 244). The tests verify it: `/api/about` without the header returns 401.
2. `validate_bind_host` (`security.py` lines 94-104) raises `WebValidationError("Refusing non-loopback bind
   host '0.0.0.0' without --unsafe-bind")`; the CLI prints it and exits with code 1 (the test
   `test_web_scenarios_replays_github_and_cli_serve_guard` checks this). To force it they must add
   `--unsafe-bind`. "Safe by default" means the normal command is the safe one; the dangerous choice needs an
   explicit, clearly named flag, so it cannot happen by accident.
3. `BaseHTTPMiddleware` collects the response before passing it on. The live progress endpoint
   (`/api/runs/{id}/events`) is a stream that stays open during the whole review; buffered, the browser
   would receive nothing until the end and the pipeline diagram would freeze. At the ASGI level, the
   middleware only adds headers to the first `http.response.start` message and passes every body chunk on
   immediately (`app.py` lines 148-152).

</details>
