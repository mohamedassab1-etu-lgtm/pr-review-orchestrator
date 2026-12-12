# Part 38 — The Run Manager: One Subprocess per Review, and the Live Event Stream (SSE)

**Estimated reading time:** 30 minutes
**Phase:** 7a (web backend), commit `e0c90a0`
**Files:** [`src/prreview/web/runs.py`](../../src/prreview/web/runs.py) (765 lines: `RunManager`),
[`src/prreview/web/status.py`](../../src/prreview/web/status.py) (memory reading),
[`tests/test_web_backend.py`](../../tests/test_web_backend.py), decision **D9** in [`DECISIONS.md`](../../DECISIONS.md)

When you click **Run** in the browser, a review must start, show its progress node by node, be cancellable,
and never crash the web server or WSL. The `RunManager` does all of that. This part follows one click from
`POST /api/runs` to the green verdict banner.

```text
Browser            web server (one Python process)                         child process
-------            -------------------------------                         -------------
POST /api/runs --> submit(): validate (Part 37), RAM check, queue cap
                   write reports/ui/<id>/meta.json  status=queued
                   put <id> in the queue  ------------------+
<-- {run_id, status: queued}                                 |
                                                             v
                   worker thread: _execute_run(<id>)
                     status=running
                     Popen([python, -m, prreview, review, ...]) ---------->  the normal CLI pipeline
                     drain stdout/stderr to capped .log files  <---------    writes trace.jsonl line by line
                     wait; cancel? timeout? -> kill process group            writes final.json, report.md
                     status=done|failed|cancelled
GET .../events --> stream_events(): tail trace.jsonl
<-- event: stage {node: ingest ...}
<-- event: stage {node: plan ...}  ... event: done
GET /api/runs/<id> --> meta + final.json  --> verdict banner, findings
```

---

## 1. Why a subprocess per review (the key design choice)

### In plain words
- A **process** is a running program with its own memory. A **subprocess** (child process) is a process
  started by another one (the parent).
- If a child crashes, runs out of memory, or hangs, the parent survives. The operating system keeps their
  memory apart.
- The alternative is to call the pipeline **in-process**: `run_review(...)` directly inside the web server.

**Analogy.** A restaurant owner can cook every dish himself (in-process), or hire a cook for each order who works
in a separate kitchen (subprocess). If a cook sets his kitchen on fire, the owner closes that kitchen and keeps
the restaurant open. If the owner sets *himself* on fire, the restaurant closes.

### Why this project needs it
D9 gives three reasons (decision log, 2026-12-11):
1. **Crash isolation.** A review can fail in many ways: Docker missing, Semgrep timeout, the 7B model using all
   the RAM. None of these must take down the page the professor is looking at. (Invariant 6: partial results beat
   crashes, applied to the server itself.)
2. **Clean cancel and timeout.** You cannot safely kill a function running inside your own process (Python has no
   "kill this thread"). You *can* kill a process.
3. **Reuse the exact tested code path.** The child runs `python -m prreview review ...`, the same command used in
   Phases 4 to 6 and the TEST evaluation. The web layer adds no new analysis code, so it cannot introduce a new
   detection bug, and the frozen code is untouched.

Course link, **Ch.3 (tool use and sandbox)**: same idea as the analysers' Docker sandbox, one level up. The
dangerous, heavy work runs in a separate, bounded, killable box.

### The command that is built
`runs.py` lines 92-133, `_default_cmd_builder`:

```python
102     cmd = [
103         sys.executable,           # the same Python (the venv) as the server
104         "-m", "prreview", "review",
106         "--repo", str(repo),
108         "--base", base,           # already validated: 7-40 hex (Part 37)
110         "--head", head,
112         "--out", str(run_dir),    # reports/ui/<run_id>/
114         "--workdir", str(settings.prreview_workdir),
116         "--json",
117     ]
118     if not options.llm:
119         cmd.append("--no-llm")
120     if not options.triage:
121         cmd.append("--no-triage")
122     if not options.explain:
123         cmd.append("--no-explain")
125     cmd.append("--verify" if options.verify else "--no-verify")
126     if options.mode is not None:
127         cmd.extend(["--mode", options.mode])      # "docker" | "none" only (pydantic Literal)
          ...
131     if options.cleanup:
132         cmd.append("--cleanup")
```

- It is a **list** of arguments, never one string, and it is never passed to a shell (no `shell=True`). So a strange
  value is just one argument; it cannot start a second command with `;` or `&&` (rule 02-security-sandbox).
- Each UI checkbox maps to an existing CLI flag. The UI cannot ask for anything the CLI cannot already do.

> **Doc vs code note: the `synthesize` checkbox.** `RunOptionsPayload` has a `synthesize` field (line 65), the UI shows
> a "Write the summary" checkbox, and `docs/WEB_API.md` lists it. But `_default_cmd_builder` never reads
> `options.synthesize`, and `prreview review` has no `--no-synthesize` flag. In the child, `ReviewOptions.synthesize`
> stays at its default `True`, so the Synthesizer runs whenever the LLM is on (`graph.py` line 225:
> `opts.use_llm and opts.synthesize`). Effect: with **LLM on**, unticking "Write the summary" changes nothing.
> With LLM off (the "Tools only" preset), there is no synthesis anyway. This is harmless for safety and for the
> verdict (computed by code), but if the professor unticks it during the demo, a summary will still appear. Say so
> honestly if asked; fixing it would need a CLI flag, which is a change to `cli.py`'s existing `review` command.

### What would break without it
In-process, one review that loads the model and hits WSL's memory limit could freeze the whole server (and the page
with it) in the middle of the demo. A hanging Semgrep call could not be stopped except by restarting everything.

### Defense line
"Each review runs as a child process of the exact CLI we evaluated, built as an argument list with no shell, so a
crash, a cancel or a timeout kills the child and never the server."

---

## 2. The queue: one review at a time, at most three in flight

### In plain words
- A **queue** is a waiting line: first in, first out.
- A **thread** is a second line of work inside the same process. Our server has one **worker thread** that takes
  run ids from the queue and executes them one by one.
- **409 Conflict** is the HTTP code for "your request is valid, but the current state does not allow it".

**Analogy.** One cook (the worker thread), one order being cooked, and room for two more tickets on the rail. A fourth
customer is told politely "we are full, come back later" instead of being promised food that never comes.

### The real code
The limit, `runs.py` lines 40-41:

```python
40  # Design note: 1 active subprocess + up to 2 pending runs = max 3 total in-flight jobs (4th -> 409).
41  MAX_IN_FLIGHT_JOBS = 3
```

`submit()`, lines 386-427 (shortened):

```python
386     in_flight = self._count_in_flight_locked()        # count meta.json with status queued|running
387     if in_flight >= self._max_in_flight:
388         raise RunConflictError(f"Review queue limit reached ({in_flight}/{self._max_in_flight} ...).")
392     run_id = uuid.uuid4().hex[:16]                    # 16 random hex chars: matches the hex-only run-id rule
393     run_dir = safe_join_under(self.runs_dir, run_id)
395     cmd = self._cmd_builder(repo=repo_path, base=base_sha, head=head_sha, run_dir=run_dir, ...)
404     meta = {"run_id": run_id, "status": "queued", "created_at": _now_iso(), ..., "cmd": cmd, ...}
424     (run_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
425     self._cancel_flags[run_id] = threading.Event()
427     self._queue.put(run_id)
428     return self._public_meta(meta)                    # without "cmd" (Part 37)
```

- **386**: the count comes from the **files on disk**, not from memory. The run folder is the single source of truth,
  which also makes orphan cleanup simple (section 6).
- All of this runs while holding `self._lock` (line 375), a **lock**: only one thread at a time can be inside. Two
  clicks arriving at the same instant cannot both see "2 in flight" and both get in.
- **425**: each run gets a **cancel flag** (`threading.Event`, a thread-safe on/off switch). Cancel sets it; the worker
  checks it.

The worker, lines 528-551, is a loop: take the next id (`self._queue.get(timeout=0.2)`), run `_execute_run`, repeat.
`None` in the queue means "stop" (sent by `shutdown()`). Any unexpected exception is caught at this boundary, logged,
and the run is marked `failed`: the worker never dies.

### Why only one at a time
`docs/HANDOFF.md` section 6: WSL has about 9.7 GB, the model takes several GB, and WSL crashed from memory pressure.
"Never two reviews at once" is a project rule, and the queue turns it into code.

### Defense line
"One worker thread runs one review at a time with at most two waiting; the count comes from the run folders on disk
under a lock, and a fourth request gets a clear 409 instead of overloading the machine."

---

## 3. The memory guard: refuse before you crash

### In plain words
Linux publishes how much memory a new program could use right now as `MemAvailable` in the file `/proc/meminfo`.
Before starting anything heavy, the server reads it. Below 3 GB, it refuses.

### The real code
`runs.py` lines 332-343:

```python
332 def _check_memory_if_heavy(self, options: RunOptionsPayload) -> None:
333     effective_mode = options.mode or self.settings.sandbox_mode
334     needs_heavy = bool(options.llm) or effective_mode == "docker"
335     if not needs_heavy:
336         return
337     avail_mb = self._mem_reader()
338     if avail_mb is not None and avail_mb < MIN_AVAILABLE_RAM_MB:      # 3072 MB, status.py line 18
339         raise RunConflictError(
340             f"Insufficient available memory: {avail_mb} MB < {MIN_AVAILABLE_RAM_MB} MB "
341             "required for LLM/Docker review.")
```

- **334**: only runs that use the LLM or Docker count as heavy. A tools-only run with `--mode none` takes about 6 s and
  little memory, so it is always allowed.
- **337**: `self._mem_reader` defaults to `read_meminfo_mb()` from `status.py`, but tests inject `lambda: 8000` or a
  low value. That is why it is a parameter (coding standard: I/O in thin, fakeable adapters).
- **338**: if the value cannot be read (`None`, for example not on Linux), the run is allowed rather than blocked.
- It is called **twice**: in `submit()` (line 373) and again in `_execute_run()` (line 571) just before starting.
  Memory can drop while a run waits in the queue (you opened Docker Desktop, or the model loaded). At that second
  check, the run is marked `failed` with the message instead of starting.

### What would break without it
A full run started with 1.5 GB free would push WSL into swapping or kill it, taking Docker, Ollama and the server down
together. That happened during the project; this guard is the lesson written in code.

### Defense line
"Before any LLM or Docker run, and again just before it starts, the server reads `MemAvailable` and refuses below 3 GB
with a 409, because a refused run is better than a crashed machine."

---

## 4. Running the child: capped logs, cancel, timeout, process groups

### In plain words
- **stdout / stderr**: the two text outputs of every program (normal output and errors). If nobody reads them, the
  child blocks when the pipe buffer is full; if we read them all into memory, a chatty child could fill our RAM.
- **Process group**: a set of processes that can receive a signal together. A review starts **grandchildren**
  (git, Semgrep, `docker run`). Killing only the child would leave them running as orphans.
- **Signals**: messages from the OS to a process. `SIGTERM` = "please stop" (it can clean up). `SIGKILL` = "stop
  now" (cannot be ignored).

**Analogy.** Firing a contractor is not enough if his subcontractors keep working on your house. You call the whole
company (process group): first politely (`SIGTERM`), and after two minutes you change the locks (`SIGKILL`).

### The real code
Starting the child, `runs.py` lines 596-604:

```python
596     proc = subprocess.Popen(
597         [str(part) for part in cmd],
598         stdout=subprocess.PIPE,
599         stderr=subprocess.PIPE,
600         stdin=subprocess.DEVNULL,       # the child can never wait for keyboard input
601         env=build_child_env(),          # host env minus any PRREVIEW_UI_TOKEN* (Part 37)
602         cwd=str(self.repo_root),
603         start_new_session=True,         # the child leads a NEW process group
604     )
```

**603** is the important line: `start_new_session=True` makes the child the leader of its own process group, so every
grandchild it starts belongs to that group, and the server is *not* in it (a kill cannot hit the server).

Lines 609-620 start two small threads that read stdout and stderr into `stdout.log` (cap 5 MB) and `stderr.log`
(cap 1 MB) with `_drain_stream_capped` (lines 135-161): read 8 KB at a time, write up to the cap, then write
`[OUTPUT TRUNCATED]` once and throw away the rest. Memory stays bounded (invariant 5: everything bounded).

The wait loop, lines 622-633:

```python
622     deadline = time.monotonic() + float(self.settings.run_timeout_s)    # RUN_TIMEOUT_S, default 900 s
625     while proc.poll() is None:                                          # child still running
626         if cancel_flag.is_set() or self._shutdown_event.is_set():
627             _kill_process_group(proc)
628             break
629         if time.monotonic() >= deadline:
630             timed_out = True
631             _kill_process_group(proc)
632             break
633         time.sleep(0.05)
```

Every 50 ms: did the user cancel, is the server stopping, did we pass the deadline? `time.monotonic()` is a clock that
never jumps back (unlike the wall clock when the system time changes), so a deadline cannot be cheated by a clock
change.

The kill, lines 164-203, `_kill_process_group`: `os.killpg(pgid, SIGTERM)` to the whole group, wait up to 2 s, then
`os.killpg(pgid, SIGKILL)`, wait up to 2 s more. Errors (process already gone) are ignored on purpose: the goal is
"nothing left running", and "already dead" satisfies it.

After the loop (lines 641-705) the result is written to `meta.json`:

```text
cancel flag set           -> status "cancelled", error "Cancelled by user."
timed out                 -> status "failed",    error "Review subprocess timed out after 900s."
exit code 0 + final.json  -> status "done", plus verdict, impact_score, findings_count copied from final.json
anything else             -> status "failed", error = last non-empty line of stderr.log (scrubbed, max 300 chars)
```

The state machine of one run:

```text
          submit                worker picks it
  (none) -------> queued ----------------------> running ----> done
                    |                               |  \
             cancel |                     cancel or |   \ exit != 0, no final.json,
                    v                     shutdown  v    \ timeout, RAM too low
                cancelled <-------------------------+     -> failed
                                       (server restart while queued/running -> failed, section 6)
```

### What would break without it
- Without `start_new_session` + `killpg`: cancel kills `python -m prreview review`, but its `docker run` or Semgrep
  keeps running for minutes, holding RAM. The test proves the grandchild dies (section 7).
- Without the log caps: a review stuck printing a warning in a loop could fill the disk or RAM.
- Without the timeout: a hung LLM call (Ollama stuck) would block the single worker forever, and every later run would
  wait in the queue forever.

### Defense line
"The child leads its own process group, so cancel and timeout kill the whole tree with SIGTERM then SIGKILL; its
output goes to capped log files, and its outcome is recorded as done, failed or cancelled in `meta.json`."

---

## 5. Server-Sent Events: the live progress stream

### In plain words
- Normally HTTP is one request, one response, done. **SSE** (Server-Sent Events) is a response that **stays open**:
  the server keeps writing small text messages into it as things happen, and the browser reads them as they arrive.
- Each message is plain text, a few `field: value` lines ended by an **empty line**:

```text
event: stage
data: {"node": "ingest", "status": "ok", "seconds": 0.035, "tokens_in": 0, "tokens_out": 0, "error": null}

```

- **Tailing a file** means reading the new lines appended to it since last time (like `tail -f`).
- A **heartbeat** is an empty "still alive" message, so the connection is not closed as idle.

**Analogy.** Instead of calling the pizzeria every minute to ask "is it ready?", you stay on the line and they tell you
each step: "dough done... in the oven... out for delivery". That is SSE. Calling every minute would be **polling**.

### Why this project needs it
The pipeline diagram in the browser lights up node by node (Part 41). The data already exists: since Phase 1, every
node writes one JSON line to `trace.jsonl` (rule: "every node writes a JSONL trace line", `observability/trace.py`).
SSE just forwards those lines live. Course link, **Ch.1 (traces)**: the trace you used for debugging and for the
cost/latency evaluation becomes the demo's progress bar. No new instrumentation was needed.

### The real code
`stream_events`, `runs.py` lines 707-765, is an **async generator**: a function that `yield`s values one at a time and
can pause (`await`) between them without blocking the server. FastAPI's `StreamingResponse` (`app.py` lines 314-321)
sends each yielded string to the browser immediately.

```python
713     sent_lines = 0                              # how many trace lines THIS connection has sent
717     while True:
718         if await is_disconnected():             # browser tab closed -> stop working for nobody
719             return
721         meta = self._read_meta(run_id)          # current status from meta.json
724         if trace_path.is_file():
726             raw_lines = trace_path.read_text(encoding="utf-8").splitlines()
729             while sent_lines < len(raw_lines):  # send every line not yet sent
                    ...
735                 parsed = json.loads(line)
739                 if isinstance(parsed.get("error"), str):
740                     parsed["error"] = scrub_sensitive_text(parsed["error"], self.settings)
741                 yield f"event: stage\ndata: {json.dumps(parsed)}\n\n"
744         if cur_status != last_status:           # queued -> running -> done
753             yield f"event: status\ndata: {json.dumps(status_payload)}\n\n"
756         if cur_status in {"done", "failed", "cancelled"}:
758             yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
759             return                              # close the stream
761         if (time.monotonic() - last_heartbeat) >= self.heartbeat_interval_s:   # 15 s of silence
762             yield f"event: heartbeat\ndata: {json.dumps({'ts': _now_iso()})}\n\n"
765         await asyncio.sleep(self.poll_interval_s)   # 0.15 s, then look again
```

Line by line, the important points:
- **713**: `sent_lines` starts at 0 for **each connection**. So a browser that reconnects (page reload, Wi-Fi blip) first
  receives every line already written, then the new ones. The diagram rebuilds itself correctly. The 7a prompt asked for
  exactly this ("a reconnecting client first receives the lines already written").
- **735-737**: a half-written or broken line is skipped, not fatal.
- **740**: error text from the trace is scrubbed of secrets before it leaves (Part 37).
- **Order of reads (721 then 726)**: status is read *before* the trace. When status says `done`, the child has already
  exited, so every trace line is already on disk and gets sent before the `done` event. No last stage is lost.
- **756-759**: the stream always ends with one `done` event carrying the final status, so the browser knows to fetch
  `final.json`.

Four event types, as documented in `docs/WEB_API.md`:

| Event | When | Payload |
|---|---|---|
| `stage` | one per trace line | `node`, `status`, `seconds`, `tokens_in`, `tokens_out`, `error` |
| `status` | when `meta.json` status changes | `run_id`, `status`, `error` |
| `heartbeat` | after 15 s without any message | `ts` |
| `done` | once, at the end | the public run metadata (verdict, impact_score, findings_count, ...) |

A real trace line from a run made in the UI (`reports/ui/<id>/trace.jsonl`, git-ignored):

```json
{"ts":"2026-12-12T00:50:29.309840+00:00","run_id":"8c56afe27c91","node":"ingest","status":"ok","seconds":0.034694,"tokens_in":0,"tokens_out":0,"error":null}
```

Note that the `run_id` inside the trace (`8c56afe27c91`) is the **pipeline's** own id, not the UI's run id
(`dbaea8e806cc45ad`): the child does not know it was started by the web server. That is the isolation working.

Why the browser does not use the standard `EventSource` object to read this stream is a frontend story: `EventSource`
cannot send our `X-Prreview-Token` header. Part 40 shows the small parser that replaces it.

### Defense line
"Progress is streamed with Server-Sent Events built by tailing the same `trace.jsonl` every node already writes; a
reconnecting browser first receives all lines already written, and every stream ends with one `done` event."

---

## 6. Startup and shutdown: no orphans, no ghosts

`RunManager.startup()` (lines 240-268), called by the lifespan hook from Part 36: every run folder whose `meta.json`
still says `running` or `queued` is from a server that died (Ctrl+C, WSL crash). It is marked `failed` with
"Server restarted before run completed (orphan cleanup)." Otherwise the UI would show a run "running" forever, and the
queue count (which reads these files) would stay full forever.

`RunManager.shutdown()` (lines 270-284): set the shutdown flag, set the active run's cancel flag, kill its process
group, put `None` in the queue to stop the worker, and wait up to 5 s for it. Pressing Ctrl+C on `prreview serve` leaves
nothing running.

---

## 7. Try it

Look at a run folder made by the UI, if you have used it (read-only; these folders are git-ignored):
```bash
ls reports/ui | head -3; d=$(ls -t reports/ui | head -1); ls reports/ui/$d; head -c 300 reports/ui/$d/trace.jsonl; echo
```
Expected: run ids that are 16 hex characters, then `final.json meta.json report.md stderr.log stdout.log trace.jsonl`,
then the first trace line (`"node":"ingest"`). If `reports/ui` does not exist, you have not started a run from the UI
yet; that is fine.

Three light tests, one per command. They use a **fake child** (a tiny script written by the test that appends trace
lines and sleeps) instead of a real review, so they take a few seconds and need no LLM or Docker:
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_queue_cap_cancel_process_group_and_timeout
```
Expected: `1 passed` in about 4 s. It submits 4 runs (200, queued, queued, **409**), waits until the fake child has
started a **grandchild** (`sleep 60`) and written its pid, cancels all three runs, and asserts the grandchild's pid is
dead (`_assert_pid_dead`). Then it sets `run_timeout_s=1` with a child that sleeps 10 s and checks the run ends
`failed` with "timed out". It also checks `PRREVIEW_UI_TOKEN` is not in `build_child_env()`.
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_sse_events_order_reconnect_and_heartbeat
```
Expected: `1 passed` in about 3 s. Stage events arrive in order (`["ingest", "dependency"]`), the last event is `done`,
a second connection after the end replays the same stages plus `done`, and with a 0.05 s heartbeat interval a
`heartbeat` event appears.
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_memory_guard_and_orphan_cleanup
```
Expected: `1 passed` in about 2 s. A low memory reader gives 409 on a heavy run; a stale `running` run folder is marked
`failed` at startup.

Not run here, because it does a real review: `test_web_real_e2e_review_ar1_cycle` runs `prreview review --mode none
--no-llm` on `regress/ar1-cycle` through the manager (about 6 s) and checks the verdict is `comment`. It is part of the
normal `pytest -q` run.

---

## 8. Honest weaknesses

1. **The `synthesize` option is ignored** (section 1 note). A real, small gap between UI and behaviour.
2. **Absolute paths in run metadata.** `_public_meta` removes `cmd`, but `params.repo` and `params.config_resolved` are
   absolute local paths and are returned by `GET /api/runs/{id}`. Not secrets, and only on loopback with the token, but
   the 7c replays had to strip such paths before being committed (Part 42).
3. **SSE re-reads the whole trace file every 0.15 s.** Fine for a 9-line trace; wasteful for a huge one. A real tail would
   remember the byte offset.
4. **Queue counting reads every `meta.json`** on each submit. Fine for dozens of runs; slow for thousands. Old runs are
   never deleted automatically.
5. **Cancel races.** If cancel arrives in the few milliseconds between "child exited" and "meta written", the run can show
   `cancelled` even though it finished. Rare and harmless.
6. **POSIX only.** `os.killpg`, `start_new_session` and `/proc/meminfo` are Linux (WSL) features. The project targets WSL,
   so this is a stated scope, not a hidden bug.

---

## 9. One-page recap

| Piece | Code | One-sentence defense |
|---|---|---|
| Subprocess per review | `_default_cmd_builder`, `Popen(..., start_new_session=True)` | "The exact evaluated CLI runs as a killable child; the server never analyses code." |
| Queue | `MAX_IN_FLIGHT_JOBS = 3`, one worker thread, lock | "One review at a time, two waiting, 409 beyond; counted from disk under a lock." |
| Memory guard | `_check_memory_if_heavy`, 3072 MB | "LLM or Docker runs are refused below 3 GB, checked at submit and again at start." |
| Cancel / timeout | `_kill_process_group`: SIGTERM, 2 s, SIGKILL | "The whole process tree dies, grandchildren included; a test proves it." |
| Capped logs | `_drain_stream_capped`, 5 MB / 1 MB | "Child output is bounded on disk and never held in memory." |
| SSE | `stream_events`: stage, status, heartbeat, done | "Live progress is the trace we already had, tailed and replayed on reconnect." |
| Startup / shutdown | orphan cleanup, kill on stop | "No run stays 'running' forever and no process outlives the server." |

---

## Check Questions

1. Give two reasons why a review runs as a subprocess (`python -m prreview review ...`) instead of calling `run_review()`
   inside the web server.
2. What does `start_new_session=True` change, and what would happen on cancel without it during a Docker-mode review?
3. A user reloads the page while a review is at the `verify` node. Explain, using `sent_lines`, why the pipeline diagram
   still shows `ingest`, `plan` and the analysts as done.

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. Any two of: (a) **crash isolation**: if the review crashes, runs out of memory or hangs, only the child dies and the
   server keeps serving the page; (b) **clean cancel and timeout**: a process can be killed, a function running inside
   your own process cannot be safely stopped; (c) **reuse of the exact tested code path**: the child runs the same CLI
   command used in Phases 4 to 6 and the TEST evaluation, so the web layer adds no new analysis code and touches no
   frozen file (D9 rationale).
2. It makes the child the leader of a **new process group**, so git, Semgrep and `docker run` started by the review all
   belong to that group, and the server does not. `_kill_process_group` then sends SIGTERM (and after 2 s SIGKILL) to the
   whole group with `os.killpg`. Without it, cancel would kill only the `python -m prreview review` process; the
   `docker run` grandchild would keep running and keep its memory, and the test's grandchild pid would survive, so
   `test_web_queue_cap_cancel_process_group_and_timeout` would fail.
3. Reloading opens a **new** SSE connection, and `stream_events` starts each connection with `sent_lines = 0`
   (line 713). On its first loop it reads `trace.jsonl` and yields every line already there (`ingest`, `plan`, `debt`,
   `dependency`, `security`, `join`, `enrich`) as `stage` events, then continues with new lines as the child appends
   them. The browser rebuilds the diagram from these replayed events.

</details>
