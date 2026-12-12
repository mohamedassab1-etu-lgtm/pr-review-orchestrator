# Part 37 — The Web Security Model: Token, Host, Origin, CSP, Paths and Secrets

**Estimated reading time:** 30 minutes
**Phase:** 7a (web backend), commit `e0c90a0`
**Files:** [`src/prreview/web/security.py`](../../src/prreview/web/security.py) (all the checks),
[`src/prreview/web/app.py`](../../src/prreview/web/app.py) (the middleware that applies them, Part 36),
[`src/prreview/web/runs.py`](../../src/prreview/web/runs.py) (where a new review is validated),
[`tests/test_web_backend.py`](../../tests/test_web_backend.py), decision **D9** in [`DECISIONS.md`](../../DECISIONS.md)

Part 36 showed the server's shape. This part answers the professor's obvious question: *"You put a web
server on a machine that runs git on local folders and shows text from hostile repositories. Why is that
safe?"* There are seven locks. Each one stops one concrete attack.

---

## 0. The threat model in one picture

A **threat model** is the list of who could attack, through which door, to get what. Ours:

```text
                       YOUR LAPTOP
  +-------------------------------------------------------------+
  |  Browser                                                    |
  |   tab 1: our page  http://127.0.0.1:8765        (friendly)  |
  |   tab 2: evil.example  (any site you visit)     (hostile)  -+--- tries to call our API
  |                                                             |
  |  prreview serve  (127.0.0.1:8765)                           |
  |   - starts `prreview review` on a repo path   <- input      |
  |   - runs git on that path                                   |
  |   - returns findings: file names, module names, messages    |
  |     written by the analysed repo's author     (hostile)  ---+--- tries to run script in tab 1
  +-------------------------------------------------------------+
   Other computers on the Wi-Fi                   (hostile)  ---- tries to reach port 8765
```

Three attackers:
1. **Another computer** on the network. Stopped by binding to loopback (Part 36).
2. **A hostile web page in another tab.** Your browser will happily send requests to `127.0.0.1` for it.
   Stopped by the token, the Host check and the Origin check (sections 1 to 3).
3. **The analysed repository itself.** Its file names and comments end up on our page. Stopped by the CSP
   and by building the page with `textContent` (section 4 here, details in Part 40). Its *paths* and
   *SHAs* are inputs to git. Stopped by validation (sections 5 and 6).

Plus one rule for everything: **never send a secret back** (section 7).

Course link, **Ch.3 (tool use and sandbox)**: the analysers already run in a locked container (D8). The web
server is a new door into the same machine, so it gets its own locks. Same idea, one layer up.

---

## 1. The per-launch token (and why the compare is "constant-time")

### In plain words
- A **token** is a long random password made fresh at every `prreview serve` (Part 36:
  `secrets.token_urlsafe(32)`). Every `/api` request must carry it in the header `X-Prreview-Token`.
- **Constant-time compare**: comparing two strings in a way that always takes the same time, whether they
  differ at the first character or the last.

**Analogy.** A normal `==` is a guard who reads your badge number one digit at a time and stops at the first
wrong digit. If you time him with a stopwatch, a fast "no" means the first digit was wrong; a slower "no"
means you got it right and the error is later. Guess digit by digit and you find the whole number. A
constant-time guard always reads all the digits before answering, so the stopwatch tells you nothing.

### The real code
`security.py`, lines 107 to 111:

```python
107 def verify_token(provided: str | None, expected: str) -> bool:
108     """Constant-time comparison for the per-launch `X-Prreview-Token` header."""
109     if not provided or not expected:
110         return False
111     return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
```

- **109-110**: missing header, or (by a bug) an empty expected token, means "no". An empty token can never
  match an empty header.
- **111**: `hmac.compare_digest` is the standard library's constant-time compare.

Where it is used: `require_api_token` in `app.py` lines 224-228, the router-level dependency from Part 36.
The token is accepted **only from the header**, never from the URL or a cookie. The test checks that
`/api/about?token=<right token>` still gets 401.

### Why a header and not a cookie
A **cookie** is sent by the browser automatically with every request to the site, *even when another site
triggers the request*. That is the root of CSRF (section 3). A custom header is only sent by JavaScript that
already knows the token, and a page from another site cannot read our token. Bonus: a request from another
site that carries a custom header is not even sent before the browser asks our server for permission (a
**CORS preflight**), and our server never grants it (it sends no CORS headers). Decision log D9, 7b entry:
"Rejected: ... a cookie session (adds CSRF surface)".

### What would break without it
Any page in any tab could `POST /api/runs` to `127.0.0.1:8765` and start reviews, or read your evaluation
data and run history.

### Defense line
"Every API call needs a random per-launch token sent as a custom header, compared in constant time; a cookie
was rejected because browsers attach cookies to cross-site requests automatically."

---

## 2. The Host check: stopping DNS rebinding

### In plain words
- **DNS** turns a name (`evil.example`) into an IP address.
- **DNS rebinding** is a trick: the attacker's site first answers "`evil.example` is at *my* server" (you
  load their page), then quickly changes the answer to "`evil.example` is at `127.0.0.1`". Now the page's
  JavaScript calls `http://evil.example:8765/api/...`, the browser thinks it is talking to the same site
  (so its safety rules do not block it), but the request lands on **your** local server.
- The **`Host` header** is part of every HTTP request and carries the name the browser *thinks* it is
  talking to. In the rebinding attack it still says `evil.example:8765`.

**Analogy.** A letter addressed to "Evil Corp" is redirected by a crooked postman into your mailbox. The
envelope still says "Evil Corp". Your rule: open only letters addressed to *your* name.

### The real code
`security.py` lines 59-68 build the allow-list; lines 114-118 check it:

```python
59  def allowed_hosts(self) -> frozenset[str]:
60      """Exact `Host` header values allowed (mitigates DNS rebinding)."""
61      hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}
        ...                                   # with --unsafe-bind, the chosen host is added too
68      return frozenset(hosts)

114 def is_allowed_host_header(host_header: str | None, allowed_hosts: frozenset[str]) -> bool:
116     if not host_header:
117         return False
118     return host_header.strip().lower() in allowed_hosts
```

- **61**: exact `name:port` strings, including the port. `127.0.0.1:9999` is refused too (the test checks it).
- **116-117**: no Host header at all means "no".
- **118**: an exact membership test, no "starts with" or "contains" (those are easy to fool:
  `127.0.0.1.evil.example`).

The middleware calls it first, before anything else (`app.py` line 110). It applies to **every** path, even
the public page, so a rebinding attack cannot even load our JavaScript under the attacker's name.

### What would break without it
The token would be the only lock left. Without the token too (a common mistake in local tools), a rebinding
page could drive the API freely. This attack has hit real local developer tools; that is why the 7a prompt
asked for it by name.

### Defense line
"Requests whose Host header is not exactly `127.0.0.1`, `localhost` or `[::1]` with our port are refused, which
defeats DNS rebinding even before the token is checked."

---

## 3. The Origin check: stopping CSRF

### In plain words
- **CSRF** (Cross-Site Request Forgery): a hostile page makes *your* browser send a state-changing request
  (here: "start a review", "cancel a run") to another site.
- The **`Origin` header** is added by the browser to cross-site and `POST` requests; it says which site the
  calling page came from, like `http://evil.example`. Page JavaScript cannot fake it.
- **Safe methods** (`GET`) should only read. **Unsafe methods** (`POST`, `PUT`, `PATCH`, `DELETE`) change
  something; those are the ones to protect.

**Analogy.** A bank teller accepts withdrawal slips only if the stamp on the back is the bank's own branch
stamp. A slip stamped by "Evil Shop" is torn up, even if it looks correct otherwise.

### The real code
`security.py` lines 121-134:

```python
121 def is_allowed_origin_header(method: str, origin_header: str | None, allowed_origins: frozenset[str]) -> bool:
126     """Reject foreign or `'null'` `Origin` headers on state-changing HTTP methods."""
127     if method.upper() not in _UNSAFE_METHODS:
128         return True
129     if origin_header is None:
130         return True
131     normalized = origin_header.strip().rstrip("/").lower()
132     if not normalized or normalized == "null":
133         return False
134     return normalized in allowed_origins
```

- **127-128**: `GET` is not checked here (it changes nothing; it still needs the token).
- **129-130**: **no** Origin header is allowed. Browsers always send Origin on a cross-site `POST`, so a
  missing Origin means a non-browser client such as `curl` or the test client, which has no stolen cookies to
  abuse and still needs the token.
- **132-133**: `Origin: null` is refused. Browsers send `null` from sandboxed frames and local files, a known
  way to hide where a request comes from.
- **134**: otherwise it must be exactly `http://127.0.0.1:8765`, `http://localhost:8765` or
  `http://[::1]:8765` (lines 70-80).

### What would break without it
If the token ever leaked (say, in a screenshot), a hostile page could start reviews with it. The Origin check
is a second, independent lock on the dangerous endpoints. Security people call this **defense in depth**: no
single lock has to be perfect.

### Defense line
"State-changing requests from a foreign or `null` Origin are refused, a second lock behind the token against
cross-site request forgery."

---

## 4. The security headers: CSP and friends

### In plain words
Headers that the server adds to **every** response to tell the browser what it may do with the page.
- **CSP** (Content Security Policy): a list of where scripts, styles, images and connections may come from.
- **XSS** (Cross-Site Scripting): when text from an attacker ends up executed as code in your page. Our risk:
  a repo can contain a file named `<img src=x onerror=alert(1)>.py`, and that name appears in a finding.

**Analogy.** The CSP is the guest list at a club door: "only people from this house may perform on stage".
Even if a stranger sneaks a note onto the stage saying "let me sing", the bouncer refuses.

### The real code
`security.py` lines 24-32 and 274-283:

```python
24  CSP_HEADER_VALUE = (
25      "default-src 'self'; "        # by default, only our own server
26      "script-src 'self'; "         # scripts only from our /static files; NO inline <script>, NO eval
27      "style-src 'self'; "          # styles only from our CSS file; no style="..." attributes
28      "img-src 'self' data:; "      # images from us, plus data: URLs (small inline SVG/PNG)
29      "connect-src 'self'; "        # fetch() may only call our own API
30      "frame-ancestors 'none'; "    # no other site may put our page in an <iframe> (clickjacking)
31      "object-src 'none'"           # no plugins (Flash, Java applets)
32  )

274 def make_security_headers(*, is_api: bool) -> dict[str, str]:
276     headers = {
277         "Content-Security-Policy": CSP_HEADER_VALUE,
278         "X-Content-Type-Options": "nosniff",
279         "Referrer-Policy": "no-referrer",
280     }
281     if is_api:
282         headers["Cache-Control"] = "no-store"
283     return headers
```

(The comments on the right are added here for you; they are not in the file.)

- **CSP**: because it has no `'unsafe-inline'`, even if an attacker's text got into the page *as HTML*, the
  browser would refuse to run any inline script or `onerror=` handler. It is the safety net under the main
  rule of Part 40 (always `textContent`, never `innerHTML`).
- **`nosniff`**: the browser must trust the declared type. A JSON answer is never guessed to be HTML or
  JavaScript.
- **`no-referrer`**: when you click a link out of our page, the browser does not tell the next site our URL
  (which could contain the token at first load).
- **`no-store`** on `/api`: answers (run results, status) are not kept in the browser cache on disk.

The middleware stamps these on every response (Part 36, `app.py` lines 148-152).

### What would break without it
One mistake in the frontend (one `innerHTML` with a file name) would become a working XSS: the hostile repo's
author could run JavaScript in your page, read the token from `sessionStorage`, and use the API as you.

### Defense line
"A strict CSP with no inline scripts, `nosniff`, `no-referrer` and `no-store` is stamped on every response, so
text from a hostile repository can never execute even if the frontend made a mistake."

---

## 5. Path validation: no file outside its folder

### In plain words
- **Path traversal**: using `..` ("go up one folder") in a path to escape the intended folder:
  `/static/../../.env`.
- **Allow-list** vs **block-list**: an allow-list says what is OK and refuses everything else; a block-list
  tries to name everything bad. Allow-lists are safer because you cannot forget a bad case.

**Analogy.** A librarian who fetches books only from shelf B. A request slip saying "shelf B, then walk out the
back door, then the director's desk" is refused, whatever its wording.

### The real code
Three helpers, all allow-lists (`security.py`):

```python
34  _RUN_ID_RE = re.compile(r"^[0-9a-f]{12,32}$")                   # run ids: lowercase hex only
35  _SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$") # replay / eval names: one plain segment

151 def safe_join_under(base_dir: Path, rel_path: str) -> Path:
153     if not rel_path or "\x00" in rel_path:
154         raise WebValidationError("Empty or invalid relative path", status_code=400)
155     candidate = Path(rel_path)
156     if candidate.is_absolute() or ".." in candidate.parts:
157         raise WebValidationError("Path traversal rejected", status_code=400)
158     root_resolved = base_dir.resolve()
159     target = (base_dir / candidate).resolve()
160     if not target.is_relative_to(root_resolved):
161         raise WebValidationError("Path escapes allowed base directory", status_code=400)
162     return target
```

- **153**: `\x00` (the "null byte") has been used to cut file names short in some programs; refused.
- **156**: absolute paths (`/etc/passwd`) and any `..` part are refused up front.
- **158-161**: belt and braces. `.resolve()` follows **symlinks** (shortcut files). If a symlink inside the
  folder points outside, the resolved target is outside, and line 160 refuses it.

Where they are used: `/static/{path}` (`app.py` line 239), every run folder (`runs.py` lines 287-288: first
`validate_run_id`, then `safe_join_under`), replays (`replays.py` lines 70-77) and eval runs (`evaldata.py`
lines 420-425). Run ids are made by the server and are hex, so a strict pattern costs nothing.

### Defense line
"Every file the server reads is reached through an allow-list name pattern and `safe_join_under`, which refuses
absolute paths, `..` and symlinks that resolve outside the base folder."

---

## 6. Validating a new review: repo path, roots, SHAs, config

### In plain words
`POST /api/runs` is the most dangerous endpoint: it makes the machine run git and a whole review on a folder.
So its inputs go through four checks before anything is queued.
- **Allowed roots**: the only folders under which a repo may live.
- **Option injection**: passing a value that starts with `-` so that a program reads it as an option
  (`--output=/home/you/.bashrc`) instead of data.

**Analogy.** A courier service that only picks up from addresses in its delivery zone, checks the parcel is
really a parcel, and refuses labels written in its own internal codes.

### The real code
Step 1, the body shape, is pydantic (`runs.py` lines 56-80): `extra="forbid"` (unknown fields refused),
`repo` at most 1000 characters, `base`/`head` 7 to 40 characters, `mode` only `"docker"` or `"none"`.

Step 2, `RunManager.submit`, `runs.py` lines 361-373:

```python
361     repo_path = validate_repo_path(repo_str, self.security.allowed_roots,
                                       timeout_s=min(self.settings.tool_timeout_s, 15))
366     base_sha = validate_git_sha(raw_base, label="base")
367     head_sha = validate_git_sha(raw_head, label="head")
368     config_path = validate_config_path(req.options.config, repo_root=self.repo_root,
                                           allowed_roots=self.security.allowed_roots)
373     self._check_memory_if_heavy(req.options)        # Part 38
```

`validate_repo_path`, `security.py` lines 185-209:

```python
195     resolved = Path(raw_repo).expanduser().resolve(strict=True)    # must exist; symlinks followed
199     if not resolved.is_dir(): ...                                   # 400
201     if not any(resolved.is_relative_to(root.resolve()) for root in allowed_roots):
202         raise WebValidationError("Repository path is outside allowed roots (pass --allow-root to permit)",
204                                  status_code=403)
207     return _verify_git_repo(resolved, timeout_s)                    # must be a git repo
```

- The allowed roots (`compute_allowed_roots`, lines 165-182): the project's `data/repos` (benchmark hosts),
  `PRREVIEW_WORKDIR` (with the toy and demo repos inside), plus any `--allow-root PATH` you give `serve`.
  Your home folder, `~/.ssh` and the project root itself are **not** in the list.
- **207**: reuses `_verify_git_repo` from the ingestion code (Phase 1). It runs `git rev-parse --git-dir`
  through the hardened `_run_git` (`nodes/ingest.py` lines 140-157), which disables hooks
  (`core.hooksPath=/dev/null`) and fsmonitor (`core.fsmonitor=false`) and uses a minimal environment. Those
  two git settings are known ways for a hostile repo's `.git/config` to run a program when you call git in it.

`validate_git_sha` (lines 212-217) reuses `validate_sha` from ingestion: 7 to 40 hexadecimal characters only.
So `main;rm` (a shell trick) and `--output=x` (option injection) are refused. SHAs are also passed to
subprocesses as **argument lists**, never through a shell (Part 38), so even a strange value could not start a
second command.

`validate_config_path` (lines 220-246): an optional `architecture.yaml` must exist, end in `.yaml`/`.yml`, and
live in `eval/datasets/arch/` or an allowed root.

### Try it
All checks at once, in pure Python (no server, no network, nothing written):
```bash
source ~/.venvs/prreview/bin/activate && python -c "
from pathlib import Path
from prreview.web.security import *
cfg = WebSecurityConfig(token='t')
print(sorted(cfg.allowed_hosts()))
for h in ['127.0.0.1:8765','evil.example:8765','127.0.0.1:9999']: print(h, is_allowed_host_header(h, cfg.allowed_hosts()))
O = cfg.allowed_origins()
for m,o in [('GET','http://evil.example'),('POST','http://evil.example'),('POST','null'),('POST',None),('POST','http://127.0.0.1:8765')]: print(m, o, is_allowed_origin_header(m,o,O))
print(verify_token('abc','abc'), verify_token('abd','abc'), verify_token(None,'abc'))
for p in ['index.html','../pyproject.toml','/etc/passwd']:
    try: print(p, '->', safe_join_under(Path('src/prreview/web/static'), p).name)
    except WebValidationError as e: print(p, '->', e.status_code, e)
for s in ['3ca1023','main;rm','--output=x']:
    try: print(s, validate_git_sha(s))
    except WebValidationError as e: print(s, '->', e)
"
```
Expected output:
```text
['127.0.0.1:8765', '[::1]:8765', 'localhost:8765']
127.0.0.1:8765 True
evil.example:8765 False
127.0.0.1:9999 False
GET http://evil.example True
POST http://evil.example False
POST null False
POST None True
POST http://127.0.0.1:8765 True
True False False
index.html -> index.html
../pyproject.toml -> 400 Path traversal rejected
/etc/passwd -> 400 Path traversal rejected
3ca1023 3ca1023
main;rm -> Invalid sha: Invalid git SHA 'main;rm': expected 7-40 hex characters
--output=x -> Invalid sha: Invalid git SHA '--output=x': expected 7-40 hex characters
```
Read line 5: a `GET` from a foreign origin passes *this* check (reading is not CSRF); it still needs the token.

The two tests that attack the real app (one command each):
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_host_rebinding_origin_csrf_and_body_cap
```
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_backend.py::test_web_path_traversal_repo_roots_and_sha_validation
```
Expected: `.` (1 passed) each. The first sends `Host: evil.example:8765`, `Host: 127.0.0.1:9999`, `Origin:
http://evil.example`, `Origin: null` and a 400-byte body against a 256-byte cap: 403, 403, 403, 403, 413. The
second builds a real tiny git repo inside and one outside the allowed roots, then checks: bad run ids 400,
`/static/..%2f..%2fpyproject.toml` 400, repo outside roots 403, non-git folder 400, SHA `main;rm` 400.

### What would break without it
- No allowed roots: `{"repo": "/home/mohamed"}` would make the server run git in your home folder, and later
  show file names from anywhere on your disk.
- No SHA check: `{"base": "--output=/home/mohamed/.bashrc"}` reaches git as an option. Some git commands accept
  options that write files.

### Defense line
"Before a review is queued, the repo must exist under an allowed root and be a git repository checked with hooks
and fsmonitor disabled, and both SHAs must be 7 to 40 hex characters, which blocks traversal and option injection."

---

## 7. Never return a secret

### In plain words
The server knows secrets (`GITHUB_TOKEN` from `.env`, the UI token). Error messages from a failed review could
contain them by accident. **Scrubbing** means replacing them with `[REDACTED]` before anything is sent.

### The real code
`security.py` lines 249-266:

```python
249 def collect_runtime_secrets(settings: Settings) -> list[str]:
251     secrets_list: list[str] = []
252     if settings.github_token:
253         secrets_list.append(settings.github_token)
254     for key, val in os.environ.items():
255         if val and len(val) >= 6 and _SECRET_ENV_RE.search(key):     # names with KEY|TOKEN|SECRET|PASSWORD
256             secrets_list.append(val)
257     return secrets_list

260 def scrub_sensitive_text(text: str, settings: Settings) -> str:
262     cleaned = redact_secrets(text)                    # Phase 3 regexes: AWS keys, GitHub tokens, ...
263     for secret_val in collect_runtime_secrets(settings):
264         if secret_val in cleaned:
265             cleaned = cleaned.replace(secret_val, "[REDACTED]")
266     return cleaned
```

- Two nets: **262** catches anything that *looks* like a secret (the same `redact_secrets` used before LLM
  prompts in Phase 3, Part 17); **263-265** catches the *actual* values loaded on this machine, whatever they
  look like.
- Used on every run error line (`runs.py` line 89, `_one_line`) and in `_public_meta` (lines 430-435), which
  also removes the internal `cmd` list (it contains absolute paths) before a run is returned.
- `/api/status` says `"github_token_configured": true/false` (`status.py` line 276), never the value.
- `build_child_env` (lines 269-271) removes any `PRREVIEW_UI_TOKEN*` variable from the child's environment, so
  the review subprocess never holds the UI token.

The test `test_web_status_degraded_and_no_secret_leak` sets `GITHUB_TOKEN=ghp_FakeSecretValueMustNeverLeak987654`
and asserts that this string appears nowhere in the `/api/status` answer.

### Defense line
"Error text is scrubbed twice, by secret-shaped regexes and by the exact secret values loaded on the machine, and
status reports only whether a token is configured, never its value."

---

## 8. Honest weaknesses (what a critical reviewer could say)

1. **The token is visible once**: in the terminal and in the first URL (so in the browser history for one
   entry). Fine for a single-user laptop, not for a shared machine.
2. **A missing `Origin` is accepted** on `POST`. This is a deliberate choice for `curl` and tests; browsers
   always send `Origin` on cross-site `POST`, and the token is still required. A stricter tool would demand it.
3. **The child process inherits the environment** except the UI token (`build_child_env`). So
   `GITHUB_TOKEN` reaches the review subprocess. That child is our own trusted CLI, and the CLI itself passes a
   minimal environment to git, Semgrep and Docker (Phase 1 and D8), but a reviewer could ask for an
   allow-list here too.
4. **Scrubbing is string matching.** A secret that is split, encoded (base64) or very short (under 6 characters
   in the environment loop) would not be caught.
5. **No HTTPS, no rate limit, no login.** All normal for a single-user loopback tool and listed as such in D9;
   not acceptable if this ever became a shared service. That would be a different project.
6. **Allowed roots are folders, not repos.** Any git repo under `PRREVIEW_WORKDIR` can be reviewed, including
   ones you did not mean to expose. It is still your own machine and your own folders.

---

## 9. One-page recap

```text
Request arrives at 127.0.0.1:8765  (lock 0: loopback bind, Part 36)
   |
   |-- Host exactly 127.0.0.1|localhost|[::1] : port ?      no -> 403   (lock 2: DNS rebinding)
   |-- POST with foreign or null Origin ?                     yes -> 403  (lock 3: CSRF)
   |-- body > 64 KB ?                                         yes -> 413
   |-- /api and token header wrong (constant-time) ?          yes -> 401  (lock 1)
   |-- path parts: run id hex, safe names, safe_join_under    bad -> 400  (lock 5)
   |-- POST /api/runs: repo under allowed root + git repo,    bad -> 400/403 (lock 6)
   |                   SHAs 7-40 hex, config .yaml in place
   v
Route runs -> answer scrubbed of secrets (lock 7)
   |
Response leaves with CSP, nosniff, no-referrer, no-store     (lock 4: XSS safety net)
```

| Lock | Attack stopped | One-sentence defense |
|---|---|---|
| Token (header, constant-time) | Any page calling our API | "A per-launch random header token, never a cookie, compared in constant time." |
| Host allow-list | DNS rebinding | "Only exact loopback `name:port` Host values are served." |
| Origin check | CSRF | "Foreign or `null` Origins cannot change state." |
| CSP + headers | XSS from repo text | "No inline script can ever run, even after a frontend mistake." |
| Path allow-lists | Path traversal | "Hex run ids, single-segment names, and `safe_join_under` with symlink resolution." |
| Repo / SHA / config validation | Reviewing arbitrary folders, option injection | "Allowed roots, hardened git check, 7-40 hex SHAs." |
| Scrubbing | Secret leaks | "Regex plus exact-value redaction; status shows a boolean, never a token." |

---

## Check Questions

1. Why is a custom header (`X-Prreview-Token`) safer than a cookie for this app? Give the attack name.
2. In a DNS rebinding attack, the request really arrives at `127.0.0.1`. So what exactly does our server look at
   to refuse it, and why does the comparison use exact membership instead of "starts with `127.0.0.1`"?
3. `safe_join_under` already refuses any path containing `..`. Why does it *also* resolve the path and check
   `is_relative_to` (lines 158-161)?

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. Browsers attach cookies automatically to every request to a site, even when the request is triggered by a page
   from another site. That is **CSRF** (Cross-Site Request Forgery). A custom header is only sent by JavaScript
   that knows the token, a page from another origin cannot read our token, and a cross-site request with a custom
   header triggers a CORS preflight that our server never approves. Decision D9 lists "a cookie session (adds CSRF
   surface)" as rejected.
2. The `Host` header. The browser still writes the name it thinks it is talking to, `evil.example:8765`, so
   `is_allowed_host_header` (lines 114-118) finds it is not in `{127.0.0.1:8765, localhost:8765, [::1]:8765}` and the
   middleware returns 403. Exact membership matters because "starts with" or "contains" can be fooled by names like
   `127.0.0.1.evil.example`, and it also pins the port (`127.0.0.1:9999` is refused; the test checks it).
3. Because of **symlinks**. A file `static/logo.svg` could be a symlink pointing to `/home/mohamed/.env`; its text
   has no `..`, but `.resolve()` follows the link to the real location, and `is_relative_to(root_resolved)` then
   fails, so it is refused with "Path escapes allowed base directory". Checking the text alone is not enough;
   checking where the path really leads is.

</details>
