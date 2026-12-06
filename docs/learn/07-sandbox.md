# Part 07 — The Ephemeral Docker Analyser Sandbox (`Dockerfile.sandbox`, `sandbox.py`, `sandbox_entry.py`)

Phase 1.5 added kernel-level isolation around the code analysers (Decision **D8**). Because analysed repositories are **untrusted** (`.agents/rules/02-security-sandbox.md`), any tool that reads PR files (`tree-sitter`, `lizard`, `radon`, `Semgrep`) runs inside a disposable, locked-down Linux container—never with network access, never as `root`, and never touching your home folder or `.env`.

```
Host Orchestrator (Python)                     Ephemeral Docker Container (uid 10001)
===========================                     =====================================
PRContext (host paths)
  |
  +-> check mounts inside PRREVIEW_WORKDIR
  +-> rewrite base_dir -> /work/base
  +-> rewrite head_dir -> /work/head
  +-> docker run --network none --read-only ...
        |
        +---- STDIN (PRContext JSON) ---------> sandbox_entry.py
        |                                         |-- SIGALRM self-destruct timer
        |                                         |-- reads /work/base, /work/head (ro)
        |                                         |-- runs analyst (or 9 selftest checks)
        |<--- STDOUT (<= 5 MB JSON) ------------+
        |<--- STDERR (<= 256 KB logs) ----------+
  +-> Pydantic validates AgentReport / SelftestReport
  +-> docker rm -f on timeout/error/cap overrun
```

---

## 1. Docker from Zero (Images, Containers, Layers, Digests, Bind Mounts, `tmpfs`)

### 1. In plain words + analogy
- **Image:** a read-only frozen template containing Linux libraries, Python 3.14.4, `semgrep`, `tree-sitter`, and our `src/prreview/` code—built once by `docker build`.
- **Container:** one live, isolated running copy created from an image (`docker run`). With `--rm`, the container vanishes as soon as it exits (**ephemeral**).
- **Layers & Build Cache:** every instruction in a `Dockerfile` (`FROM`, `RUN`, `COPY`) adds a cached layer. If you install heavy dependencies *before* copying your frequently-edited `src/` code, rebuilding after a `src/` edit takes ~1 second instead of reinstalling `semgrep` every time.
- **Digest Pinning (`@sha256:...`):** tags like `python:3.14.4-slim` can be silently overwritten online. Pinning `@sha256:2ca02f...` locks the exact cryptographic hash of the base image.
- **Bind Mount (`--mount type=bind,...,readonly`):** plugs a real host folder (`base_dir` / `head_dir`) into `/work/base` inside the container, locked **read-only** so container code can read files but never edit or delete them.
- **`tmpfs`:** a tiny temporary folder living purely in **RAM** (`/tmp`) that disappears the instant the container stops.

**Analogy:** A **Docker image** is a sterile surgical kit in shrink-wrap. Each **container** is one single-use operating room spun up for one patient (one PR analyst call), with glass windows looking at read-only copies of the blueprints (`--mount ...,readonly`) and zero phone lines outside (`--network none`), burned immediately afterward (`--rm`).

### 2. Why THIS project needs it
- **Security rule (`.agents/rules/02-security-sandbox.md`) & Decision D8:** Even parsing tools (`tree-sitter`, `Semgrep`, `lizard`) are complex C/OCaml/Python parsers that could have vulnerabilities or be tricked by malicious files. Kernel namespaces and cgroups enforce limits the host process cannot fake.
- **Course link:** Ch. 3 (tool sandboxing and defense against untrusted repo attacks).

### 3. The real code (`docker/Dockerfile.sandbox`, lines 1–22; `.dockerignore`, lines 1–14)

```dockerfile
# docker/Dockerfile.sandbox
 1: FROM python:3.14.4-slim@sha256:2ca02f32b4d9d893863367ce07ec1972819f476dd38d8612f2a9cb6a41cbb727
 2: 
 3: ARG SANDBOX_HASH=unknown
 4: LABEL org.prreview.sandbox="1" \
 5:       org.prreview.sandbox_hash="${SANDBOX_HASH}"
 6: 
 7: RUN groupadd --gid 10001 sandbox \
 8:     && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin sandbox
 9: 
10: COPY docker/requirements.sandbox.txt /tmp/requirements.sandbox.txt
11: RUN pip install --no-cache-dir -r /tmp/requirements.sandbox.txt \
12:     && rm -f /tmp/requirements.sandbox.txt
13: 
14: COPY src/ /app/src/
15: 
16: ENV PYTHONPATH=/app/src \
17:     PYTHONDONTWRITEBYTECODE=1 \
18:     PYTHONUNBUFFERED=1 \
19:     HOME=/tmp
20: 
21: WORKDIR /app
22: USER 10001:10001
```
- **Line 1:** Digest-pinned `python:3.14.4-slim` base image (supply-chain tamper-proof).
- **Lines 3–5:** Stamps `org.prreview.sandbox="1"` (for `cleanup`) and `org.prreview.sandbox_hash` (so `ensure_image` knows whether `src/` or `requirements.sandbox.txt` changed since the last build!).
- **Lines 7–8 & 22:** Creates an unprivileged user `10001:10001` with no home directory and no login shell (`/usr/sbin/nologin`), and switches to it via `USER 10001:10001`.
- **Lines 10–14 (Layer order!):** Copies and installs `docker/requirements.sandbox.txt` (78 pinned packages: `semgrep`, `tree-sitter`, `networkx`, `lizard`, `radon`, `pydantic`, `pyyaml`) **before** `COPY src/ /app/src/`. Changing a Python file in `src/` reuses the cached `pip install` layer (`test_sandbox.py` line 287 checks this!).
- **Lines 16–19:** Points Python to `/app/src`, disables `.pyc` bytecode writes (root filesystem is read-only!), disables stdout buffering, and points `HOME` to the writable `/tmp` tmpfs.

And `.dockerignore` (lines 1–14) uses **deny-by-default**:
- Line 2 `*` blocks everything (including `.env`, `.git/`, `data/`, `reports/`).
- Lines 3–8 allow *only* `src/`, `docker/`, and `rules/` (for Phase 3 Semgrep rules), while lines 11–14 strip `__pycache__`, `*.pyc`, and `*.egg-info`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_sandbox.py -k "dockerfile"
```
Expected behavior: `test_dockerfile_layer_order_digest_pin_and_dockerignore` verifies `@sha256:`, layer order (`pip install` before `COPY src/`), and that `.env`, `.git`, and `data/` are excluded by `.dockerignore`.

### 5. What would break if we removed it
- Without `.dockerignore` (`*`): `docker build` would upload `data/` (hundreds of MB of repos) and `.env` into the Docker build context.
- Without `COPY requirements` before `COPY src/`: every single edit to `src/` would trigger a slow multi-minute `pip install semgrep` rebuild.

### 6. Honest weaknesses
- Notice `Dockerfile.sandbox` runs Python `3.14.4`, whereas the host venv runs Python `3.11+` (`pyproject.toml`). Any Python 3.14-only behavior difference would only show up inside the container.
- `Dockerfile.sandbox` does not `COPY rules/` yet (even though `.dockerignore` already allows `!rules/**`)—Phase 3 will add that line when `rules/` is created.

---

## 2. Every `docker run` Flag & Threat Blocked (`build_docker_command`)

### 1. In plain words + analogy
`build_docker_command` constructs the exact list of `docker run` flags. Every single flag closes a specific attack door.

**Analogy:** Instead of locking just the front door, you put locks on the windows (`--network none`), bolt the furniture to the floor (`--read-only`), cut the power breaker limit (`--cpus`, `--memory`), and remove the master key (`--cap-drop ALL`).

### 2. Why THIS project needs it
- **Security rule (`.agents/rules/02-security-sandbox.md`) & Spec §13:** Guarantees exact container hardening on every invocation.

### 3. The Complete Flag-to-Threat Table (`src/prreview/sandbox.py`, lines 240–297)

| Flag in `build_docker_command` | Exact Threat It Blocks |
|---|---|
| `--rm` | Prevents dead containers from filling disk after normal exit. |
| `-i` | Keeps `STDIN` open so the host can stream `PRContext` JSON cleanly without temp files. |
| `--pull=never` | Never reaches out to Docker Hub at runtime (uses only the locally built image). |
| `--name prreview-...` | Gives every container a unique ID so `docker rm -f <name>` can kill just this run on timeout. |
| `--label org.prreview.sandbox=1` | Tags every sandbox container so `prreview sandbox cleanup` can find and remove orphans. |
| `--network none` | **Data exfiltration / SSRF:** completely disables networking (no internet, no LAN, no Ollama access). |
| `--read-only` | **Persistence / tampering:** mounts the container's root filesystem read-only (attacker cannot modify `/app/src` or system binaries). |
| `--tmpfs /tmp:rw,size=256m,noexec,nosuid` | Gives tools scratch space in RAM capped at 256 MB, while `noexec,nosuid` blocks executing binaries dropped into `/tmp`. |
| `--cap-drop ALL` | Removes all Linux kernel capabilities (cannot load kernel modules, sniff packets, or mount filesystems). |
| `--security-opt no-new-privileges` | Prevents any process from escalating privileges via `setuid` binaries or `sudo`. |
| `--cpus 2` | Stops a CPU infinite loop from starving the whole host laptop. |
| `--memory 2g` & `--memory-swap 2g` | Setting swap equal to memory (`2g`) disables extra swap—a memory bomb gets OOM-killed inside the container at 2 GB. |
| `--pids-limit 256` | Stops a **fork bomb** (`while True: os.fork()`) from spawning thousands of processes and freezing Linux. |
| `--user 10001:10001` | Runs as non-root uid/gid `10001`. |
| Explicit `-e` vars (`HOME=/tmp`, `SEMGREP_SEND_METRICS=off`, etc.) | Zero host environment variables leak in (no `.env`, no tokens); disables Semgrep telemetry & version checks (`--network none`). |
| `--mount type=bind,source=...,target=/work/...,readonly` | Replaces `-v` (which implicitly creates missing folders and has weird comma/colon parsing) with strict read-only bind mounts for `base`, `head`, and optional `architecture.yaml`. |

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_sandbox.py -k "hardening"
```
Expected behavior: `test_build_docker_command_hardening_flags_and_mounts` asserts every single flag above is present and `-v`, `--privileged`, `docker.sock`, `.env`, and `.ssh` are absent.

### 5. What would break if we removed it
- Drop `--network none`: compromised code/tool inside the container could exfiltrate source code or scan `localhost:11434`.
- Drop `--pids-limit 256` or `--memory-swap 2g`: a malicious file triggering an infinite recursion/fork loop could lock up your entire WSL2 VM right before your live demo!

### 6. Honest weaknesses
- Because worktrees on the host are mounted with uid `10001` inside the container, host worktree folders **must have world-readable/listable permissions (`o+rX` / `0o755`)**—remember `cli.py` lines 154 & 162–163 explicitly call `.chmod(0o755)` on `_selftest` directories for this exact reason!

---

## 3. `sandbox.py` Function by Function

### 1. In plain words + analogy
`sandbox.py` is the **host-side bodyguard** managing the container lifecycle: validating paths, building the image only when files change, streaming `STDIN`/`STDOUT`/`STDERR` safely with hard byte caps, enforcing timeouts, and cleaning up containers.

**Analogy:** An armored truck driver: checks the manifest before loading (`_validate_worktree_mount`), watches the clock and weight limit (`_run_popen_capped`), inspects the delivery receipt (`model_validate_json`), and locks the bay door even if the alarm trips (`finally: rm_container_fn`).

### 2. Why THIS project needs it
- **Invariant 5 & 6 (Bounded & resilient):** Caps stdout at `5 MB`, stderr at `256 KB`, build time at `900s`, run time at `SANDBOX_TIMEOUT_S = 180s`.
- **Invariant 7 (Typed boundary):** Rewrites host paths in `PRContext` to `/work/base` & `/work/head` on input, and validates `AgentReport` / `SelftestReport` with Pydantic on output.
- **Decision D8:** Explicit `SANDBOX_MODE=docker` (default) vs `SANDBOX_MODE=none` (dev fallback)—**never silently falls back** if Docker is missing when `docker` mode is requested!

### 3. Walkthrough of Every Function (`src/prreview/sandbox.py`)

1. **`_minimal_docker_env()` (lines 57–64):** Passes only `PATH`, `LC_ALL=C`, and Docker daemon vars (`DOCKER_HOST`, `DOCKER_CONTEXT`, `DOCKER_CONFIG`, `HOME`) so `.env` secrets never enter `docker` CLI calls.
2. **Mount validation (lines 67–98):**
   - `_validate_no_unsafe_mount_chars`: rejects commas `,`, quotes, newlines, and NUL bytes (which could inject extra `--mount` options!).
   - `_validate_worktree_mount`: rejects symlinks, missing dirs, and any path that does not resolve strictly inside `PRREVIEW_WORKDIR` (`resolved.is_relative_to(workdir_resolved)`).
   - `_validate_config_mount`: rejects symlinks, `.env`, `docker.sock`, and any path containing `.ssh`.
3. **`compute_sandbox_hash()` & `ensure_image()` (lines 105–224):**
   - Hashes every source file in `src/` (excluding `__pycache__`, `*.pyc`, `*.egg-info`), `Dockerfile.sandbox`, and `requirements.sandbox.txt` into a 12-char SHA-256 tag.
   - `ensure_image` checks `docker image inspect` for matching label `org.prreview.sandbox_hash`; if it already matches (and `force=False`), it skips `docker build` completely (`test_sandbox.py` line 380).
4. **`check_docker_available()` (lines 137–154):** Runs `docker version` with a 15s timeout and raises `DockerUnavailable` if Docker isn't running (`test_sandbox.py` line 187 proves `SANDBOX_MODE=docker` raises `DockerUnavailable` and *never* falls back silently to `none`!).
5. **`_remove_container()` & `_run_popen_capped()` (lines 300–415):**
   - Uses `subprocess.Popen` + `selectors.DefaultSelector` + non-blocking `os.read(fd, 65536)` instead of `subprocess.run(capture_output=True)`.
   - Why? So if a runaway container tries to flood `STDOUT` (`> 5 MB`) or `STDERR` (`> 256 KB`), the host stops reading *immediately*, kills the child process, and runs `docker rm -f <container_name>` in `finally:`!
   - Also tracks `deadline = time.monotonic() + timeout_s` and raises `SandboxTimeout` + runs `docker rm -f` if the container hangs.
6. **`_run_container()` (lines 418–472):**
   - Validates Docker + image + mounts.
   - Rewrites `pr` with `pr.model_copy(update={"base_dir": "/work/base", "head_dir": "/work/head"})` and encodes it as UTF-8 `stdin_bytes`.
   - Calls `popen_runner_fn`, logs a 300-char single-line snippet of `stderr`, checks `returncode == 0`, and validates `output_model.model_validate_json(stdout_text)`.
7. **`run_agent_sandboxed()` & `run_selftest_sandboxed()` (lines 475–518):**
   - If `sandbox_mode == "none"`, logs a visible `WARNING`, runs the registered Python handler in-process, and stamps `metrics["sandboxed"] = 0.0` (or `SelftestReport.sandboxed = False`).
   - If `sandbox_mode == "docker"`, calls `_run_container(...)` and stamps `metrics["sandboxed"] = 1.0` (or `sandboxed = True`).
8. **`cleanup_sandbox_containers()` & `parse_env_sensitive_keys()` (lines 521–559):**
   - `cleanup_sandbox_containers` lists all containers matching `label=org.prreview.sandbox=1` (`docker ps -aq`) and force-removes them (`docker rm -f`).
   - `parse_env_sensitive_keys` finds any env var name containing `KEY`, `TOKEN`, `SECRET`, or `PASSWORD` (used by `selftest`'s `env_clean` check).

### 4. Try it
Run all unit tests (no Docker daemon needed!):
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_sandbox.py
```
Expected behavior: all 10 non-Docker unit tests pass (covering flags, unsafe mount chars, outside-workdir rejection, 1 KB stdout/stderr cap kills in `_run_popen_capped`, invalid JSON handling, `DockerUnavailable`, `SANDBOX_MODE=none`, cleanup, `SIGALRM`, and Dockerfile/dockerignore checks); the 4 `@pytest.mark.docker` tests are skipped by default.

*(On your Ubuntu machine with Docker running, you can also run `pytest -m docker` and `prreview sandbox selftest`.)*

### 5. What would break if we removed it
- If `_run_popen_capped` were replaced with `subprocess.run(..., capture_output=True)`: a container printing 2 GB to `stdout` would exhaust host RAM before `subprocess.run` ever returned, and hitting a timeout on `docker run` can leave the container running in the background without `docker rm -f`!

### 6. Honest weaknesses
- `run_agent_sandboxed()` looks up `agent_name in AGENT_REGISTRY` on the **host** (`sandbox.py` line 483) before spawning Docker—and right now in Phase 1.5 `AGENT_REGISTRY` is empty `{}` until Phases 2–3 populate it.
- `_validate_config_mount()` validates against `.env`, `docker.sock`, `.ssh`, and symlinks, rather than restricting `architecture.yaml` inside `PRREVIEW_WORKDIR` (so a repo's `architecture.yaml` outside `PRREVIEW_WORKDIR` can be mounted read-only—which is intentional so you can pass `--config /path/to/repo/architecture.yaml`, though worth knowing).

---

## 4. `sandbox_entry.py` & the 9 `selftest` Checks

### 1. In plain words + analogy
`sandbox_entry.py` is the small dispatcher script running **inside** the Docker container (`python -m prreview.sandbox_entry <agent|selftest>`). It sets an internal self-destruct timer (`SIGALRM`), reads `PRContext` JSON from `STDIN`, runs either `selftest` or a registered analyser from `AGENT_REGISTRY`, and writes the resulting Pydantic JSON to `STDOUT`.

**Analogy:** `sandbox_entry.py` is the **mailbox inside the vault**: it takes one sealed request envelope from the slot (`STDIN`), sets a kitchen egg timer (`signal.alarm`), runs the requested check, and drops one sealed JSON envelope back out (`STDOUT`).

### 2. Why THIS project needs it
- **Defense in depth (two timeouts):** Even if the host disconnects, `_install_self_destruct_alarm()` uses Linux `SIGALRM` + `os._exit(124)` inside the container so a hung analyser self-terminates cleanly.
- **Live proof for your defense (`prreview sandbox selftest`):** Gives you a single command showing your professor 9 live checks proving isolation actually works.

### 3. The real code (`src/prreview/sandbox_entry.py`, lines 36–52, 117–168)

```python
 36: def _install_self_destruct_alarm() -> None:
 37:     if not hasattr(signal, "SIGALRM"):
 38:         return
 39:     raw_timeout = os.environ.get("SANDBOX_TIMEOUT_S", "180")
...
 45:     def _on_alarm(_signum: int, _frame: object) -> None:
 46:         sys.stderr.write(f"Sandbox self-destruct alarm triggered after {timeout_s}s\n")
 47:         sys.stderr.flush()
 48:         os._exit(124)
 49: 
 50:     signal.signal(signal.SIGALRM, _on_alarm)
 51:     signal.alarm(timeout_s)
```
- **Line 48 (`os._exit(124)`):** Exits the OS process immediately (code `124`, standard timeout exit code) without running Python `finally:` handlers that might hang.

Now look at all **9 isolation checks** in `run_selftest_handler` (lines 117–131):
```python
119:     checks = {
120:         "uid_10001": os.getuid() == 10001,
121:         "work_base_readable": _check_dir_readable(pr.base_dir),
122:         "work_head_readable": _check_dir_readable(pr.head_dir),
123:         "work_head_read_only": _check_write_blocked(Path(pr.head_dir)),
124:         "root_read_only": _check_write_blocked(Path("/")),
125:         "network_blocked": _check_network_blocked(),
126:         "env_clean": len(parse_env_sensitive_keys(os.environ)) == 0,
127:         "imports_ok": _check_imports_ok(),
128:         "semgrep_ok": _check_semgrep_ok(),
129:     }
```
1. `uid_10001`: confirms we are NOT `root` (`uid == 0`).
2. `work_base_readable`: confirms `/work/base` is readable by uid `10001`.
3. `work_head_readable`: confirms `/work/head` is readable by uid `10001`.
4. `work_head_read_only`: tries creating `/work/head/.sandbox_write_probe`; passes only if the kernel blocks the write (`OSError`).
5. `root_read_only`: tries writing to `/.sandbox_write_probe`; passes only if `--read-only` blocks it.
6. `network_blocked`: tries `socket.create_connection(("1.1.1.1", 80), timeout=1.0)`; passes only if `--network none` blocks it.
7. `env_clean`: confirms zero `KEY`/`TOKEN`/`SECRET`/`PASSWORD` env vars exist inside the container.
8. `imports_ok`: imports `tree_sitter`, `tree_sitter_python`, `networkx`, `lizard`, `radon`, `yaml`, `pydantic`.
9. `semgrep_ok`: runs `semgrep --version` cleanly offline.

### 4. Try it
Test `selftest` in `none` mode safely without Docker:
```bash
source ~/.venvs/prreview/bin/activate
prreview sandbox selftest --mode none
```
Expected behavior: prints a JSON `SelftestReport` with `"sandboxed": false`, `"warnings": ["NOT sandboxed (SANDBOX_MODE=none)"]`, and notice `uid_10001`, `root_read_only`, and `network_blocked` will be `false` on the host—immediately showing **why** Docker is needed! When you run `prreview sandbox selftest` (Docker mode) on Ubuntu with Docker running, all 9 checks return `true` and `"passed": true`.

### 5. What would break if we removed it
Without `sandbox_entry.py` + `selftest`:
- Every analyst container would need custom CLI parsing and JSON serialization duplicated per agent.
- On demo day, you'd have no single command proving to your professor that `--network none`, `--read-only`, and `uid 10001` actually block writes and sockets inside the running image.

### 6. Honest weaknesses
- Notice `_check_network_blocked()` probes `1.1.1.1:80` (IPv4 TCP); `--network none` removes all network interfaces except loopback (`127.0.0.1`), so loopback inside the container itself still exists (though the container has no shared host network, so it cannot reach Ollama on the host!).
- In `SANDBOX_MODE=none`, `sandbox_entry.py` relies on host `semgrep` being installed; on systems without Semgrep in the venv, `semgrep_ok` is `False`.

---

## 5. Why ONLY the Analysers Are Containerized (Decision D8)

### 1. In plain words + analogy
Only the deterministic analysers (`Dependency`, `Debt`, `Security`) touch raw untrusted PR code inside Docker. Everything else stays on the **host**:
- **Git ingestion (`ingest.py`):** needs the host repo `.git` database to create worktrees (mounting `.git` into a container is slow and unnecessary).
- **Ollama / LLM calls (`llm.py`) & Verifier / Synthesizer:** need localhost HTTP (`11434`) to reach Ollama; putting them in `--network none` containers would cut off the LLM!
- **LangGraph orchestration & pure-logic tests (`pytest -q`):** coordinate small validated Pydantic JSON objects on the host in milliseconds.

> **Docs vs Code alert:** Look at `docs/PROJECT_SPEC.md` line 6 (`"**no Docker** until everything else is finished"`) and line 23 (listing `"Docker sandbox"` under Stretch). Those two lines are stale leftovers from Dec 2—`DECISIONS.md` D8 (revised Dec 5) and `docs/PROJECT_SPEC.md` §3, §9, §10, §13 already reflect the real Phase 1.5 Docker analyser sandbox!

### 2. Why THIS project needs it
- **Speed + Security balance:** You get full Linux kernel isolation where untrusted code is parsed, while keeping `pytest -q` under seconds, `git` worktrees fast, and Ollama accessible on `localhost:11434`.

---

## Check Questions (Answers at the bottom)

1. Why does `docker/Dockerfile.sandbox` copy and `pip install docker/requirements.sandbox.txt` *before* `COPY src/ /app/src/`?
2. Why does `sandbox.py` use `_run_popen_capped` with `selectors` and non-blocking `os.read` instead of `subprocess.run(..., capture_output=True)`?
3. What happens if `SANDBOX_MODE=docker` is configured and Docker is stopped or missing—does `sandbox.py` automatically fall back to `SANDBOX_MODE=none`? Why or why not?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. Docker caches image build layers top-to-bottom. Putting `pip install` before `COPY src/` means editing Python code in `src/prreview/` only invalidates the final `COPY src/` layer (~1 second) instead of reinstalling all 78 packages (including `semgrep`).
2. `subprocess.run(capture_output=True)` buffers all output in memory until the container finishes. A buggy or malicious process inside the container could print gigabytes and exhaust host RAM. `_run_popen_capped` reads in 64 KB chunks via `selectors`, immediately kills and `docker rm -f`s the container if `stdout > 5 MB`, `stderr > 256 KB`, or `timeout_s` expires.
3. No—it raises `DockerUnavailable` and refuses to run. Per Decision D8 and `docs/PROJECT_SPEC.md` §13, `SANDBOX_MODE=none` must be chosen *explicitly* (emitting a visible `WARNING` and `sandboxed=0.0`/`False`), never via silent fallback, so a user never mistakenly believes untrusted code was sandboxed when it wasn't.

</details>
