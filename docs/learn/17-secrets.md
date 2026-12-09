# Part 17 — Added-Lines Secret Scanner, Shannon Entropy, and Redaction (`secrets.py`)

Even a single accidentally committed password or API key in a pull request is critical—because Git keeps it permanently in commit history even if someone deletes it later. That is why the Synthesizer's scoring formula (`docs/PROJECT_SPEC.md` §10) sets the verdict to **`"block"`** whenever `SEC_secret` appears. This part explains `src/prreview/agents/security/secrets.py`: added-lines multiset diffing, the three patterns, Shannon entropy, placeholder filtering, and strict redaction.

---

## 1. Secret Scanning on Added Lines Only & `base_secret_ids`

### 1. In plain words + analogy
Secret scanners look for credentials (API keys, passwords, private keys) hard-coded into source or config files. Unlike Semgrep (which scans only `.py` files), `scan_added_secrets` checks **every non-binary text file** in `PRContext.file_details` (`.py`, `.yaml`, `.env`, `.md`, etc.) with `status in ("A", "M", "R")`.

To enforce **Invariant 3 (delta-only)** without running `git diff` again, `secrets.py` uses **two layers** of filtering:
1. **`_extract_added_lines` (stripped-line `Counter` multiset instead of `difflib`):** Counts `line.strip()` across `base_lines`. Walking `head_lines`, if a stripped line matches a remaining count in `base`, it decrements the count and skips it; otherwise it marks the line as added. Why `Counter` instead of `difflib`? It runs in fast linear time (`O(N)`), ignores pure re-indentation (`    SECRET = ...`), and still catches newly duplicated lines!
2. **`base_secret_ids` (`(pattern, sha256(value))`):** Scans all `base_lines` first and records every `(pattern, value_sha256)` pair already in `base`. If a PR edits a comment at the end of an old secret line (so `_extract_added_lines` considers the line changed), `hit.identity in base_secret_ids` **still suppresses it**!

```
base_lines ---> _scan_line_for_secrets ---> base_secret_ids: {(pattern, sha256(val))}
     |
     +---> Counter(line.strip())
                 |
head_lines ------+---> _extract_added_lines ---> scan each added line
                                                    |
                                  in base_secret_ids? --YES--> skip (old secret)
                                                    |--NO---> emit redacted Finding!
```

**Analogy:** Checking a bank vault after a remodel: you take a fingerprint list of every gold bar already sitting in the vault (`base_secret_ids`). Even if the builders move an old bar to another shelf or polish its label (`re-indent`), its fingerprint matches the existing list—only a bar with a **brand-new** fingerprint triggers the alarm!

### 2. Why THIS project needs it
- **Invariant 3 (Delta-only):** Stops pre-existing secrets in old files from blocking unrelated PRs (tested in `test_security_agent.py` line 243: re-indented `EXISTING_SECRET` after rename is ignored).
- **Security (`02-security-sandbox.md`):** Never trusts raw secret values in memory beyond computing their SHA-256 and 4-char redacted preview.

### 3. The real code (`src/prreview/agents/security/secrets.py`, lines 78–90, 209–220)
```python
 78: def _extract_added_lines(base_lines: list[str], head_lines: list[str]) -> list[tuple[int, str]]:
 79:     """Return `(1-indexed head line_no, raw_line)` using a whitespace-normalized line multiset."""
 80:     base_counts = Counter(line.strip() for line in base_lines if line.strip())
 81:     added: list[tuple[int, str]] = []
 82:     for line_no, raw_line in enumerate(head_lines, start=1):
 83:         key = raw_line.strip()
 84:         if not key:
 85:             continue
 86:         if base_counts.get(key, 0) > 0:
 87:             base_counts[key] -= 1
 88:             continue
 89:         added.append((line_no, raw_line))
 90:     return added
```
```python
209:         base_secret_ids = {
210:             hit.identity
211:             for idx, line in enumerate(base_lines, start=1)
212:             for hit in _scan_line_for_secrets(idx, line)
213:         }
...
218:             for hit in _scan_line_for_secrets(line_no, line_text):
219:                 if hit.identity in base_secret_ids:
220:                     continue
```
Notice `fd.old_path or fd.path` at line 199: renamed files compare against the old file in `base_dir` cleanly.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest -q tests/test_security_agent.py::test_secrets_patterns_placeholders_rename_redaction_and_logging
```
Expected behavior: verifies re-indented `EXISTING_SECRET` across a rename is ignored, all 3 patterns fire (`aws_access_key`, `private_key_header`, `generic_secret`), and placeholders/low-entropy strings are skipped.

### 5. What would break if we removed it
Without `base_secret_ids` and `_extract_added_lines`, re-indenting a legacy config file or fixing a typo on a line holding an old secret would trigger a `"block"` verdict on a clean PR.

### 6. Honest weaknesses
- Because `base_secret_ids` uses a `set` rather than a `Counter`, if `head` **duplicates** a secret whose exact `(pattern, sha256)` already existed elsewhere in `base` of the same file, `hit.identity in base_secret_ids` skips the duplicate too (whereas `diff_sast_matches` uses a `Counter`).

### 7. Defense line
*"We scan only added lines via a linear stripped-line multiset and suppress any `(pattern, sha256(value))` already present in `base`, so moved or re-indented legacy secrets never trigger false alarms."*

---

## 2. The Three Patterns, Shannon Entropy, and Placeholder Rules

### 1. In plain words + analogy
`secrets.py` uses **three** complementary detectors:
1. **`aws_access_key` (`_AWS_KEY_RE`):** matches `\b(?:AKIA|ASIA)[0-9A-Z]{16}\b` (20-character AWS Access Key IDs).
2. **`private_key_header` (`_PRIVATE_KEY_RE`):** matches `-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----` (RSA, EC, OpenSSH, or generic PEM headers).
3. **`generic_secret` (`_GENERIC_ASSIGN_RE`):** matches `name = "value"` or `name: "value"` where `name` contains `api_key`, `apikey`, `secret`, `secret_key`, `token`, `password`, `passwd`, `pwd`, `private_key`, or `client_secret`, and `value` is a **single- or double-quoted string of `>= 16` chars** (`MIN_SECRET_LENGTH = 16`) passing **three filters**:
   - **Not an env lookup (`_ENV_LOOKUP_RE`):** skips lines containing `os.environ` or `os.getenv` (reading secrets from environment variables is the *fix*, not a leak!).
   - **Not a placeholder (`_is_placeholder`):** skips `changeme`, `example`, `your_`, `xxxx`, `<...>`, `${...}`.
   - **High randomness (`shannon_entropy(val) >= 3.5`):** filters out dummy strings like `"aaaaaaaaaaaaaaaa"` or `"zzzzzzzzzzzzzzzzzzzzzzzz"`.

#### Shannon Entropy from Zero
**Shannon entropy** ($H$) measures **how unpredictable (mixed)** the characters in a string are, in **bits per character**:
$$H(X) = -\sum_{i} p_i \log_2(p_i)$$
where $p_i = \text{count}(\text{char}_i) / N$ is each character's fraction of the string.
- **Hand example 1 — `"aaaaaaaaaaaaaaaa"` (16 `a`s):** Only 1 unique character with $p_1 = 1.0$. $\log_2(1.0) = 0 \implies H = \mathbf{0.0 < 3.5}$ -> **skipped!**
- **Hand example 2 — `"9X7kQ2mZ8pL4vR6t"` (16 distinct characters):** Each character appears once ($p_i = 1/16$).
  $$H = -16 \cdot \frac{1}{16}\log_2\left(\frac{1}{16}\right) = -(-4) = \mathbf{4.0 \ge 3.5}$$ -> **flagged!**
- A realistic token like `"sk_live_9X7kQ2mZ8pL4vR6tW1nB"` has **$H \approx 4.59 \ge 3.5$** -> **flagged!**

#### Crucial Design Rule: Why `_is_placeholder` Does NOT Apply to `_AWS_KEY_RE`!
Look closely at `secrets.py` lines 99–102: `_is_placeholder` runs **only** on `generic_secret`, **never** on `aws_access_key`!
Why? AWS's own official documentation key (`"AKIA" + "IOSFODNN7EXAMPLE"`, which literally ends with `"EXAMPLE"`) is the exact key planted in `regress/sec-secret` and common in leaked copy-pasted tutorials. If `_is_placeholder` filtered `_AWS_KEY_RE`, `"example"` would hide our AWS key test and real leaked doc keys!

**Analogy:** A metal detector with three modes: Mode 1 rings immediately for an unmistakable handcuff key (`AKIA...`, even if stamped `"EXAMPLE"`), Mode 2 rings for a safe header (`-----BEGIN PRIVATE KEY-----`), and Mode 3 checks suspiciously labeled envelopes (`API_SECRET = "..."`), ignoring obvious dummy notes (`"your_key_here"` or `"aaaaaaaaaaaaaaa"`).

### 2. Why THIS project needs it
- **Precision without external APIs:** Combining variable-name keywords + quote length `>= 16` + placeholder checks + `entropy >= 3.5` keeps false positives low on CPU with zero dependencies.
- **Security (`02-security-sandbox.md`):** Distinguishes `os.environ[...]` from hard-coded credentials.

### 3. The real code (`src/prreview/agents/security/secrets.py`, lines 23–31, 60–75, 99–146)
```python
 23: _AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
 24: _PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
 25: _GENERIC_ASSIGN_RE = re.compile(
 26:     r"(?i)\b(?:[A-Za-z0-9_]*_)?(?:api[_-]?key|apikey|secret(?:[_-]?key)?|token|"
 27:     r"password|passwd|pwd|private[_-]?key|client[_-]?secret)\b"
 28:     r"""\s*(?:[:=])\s*(['"])([^\r\n'"]{16,})\1"""
 29: )
```
```python
 60: def shannon_entropy(text: str) -> float:
 61:     """Compute base-2 Shannon entropy (bits per character) of `text`."""
 62:     if not text:
 63:         return 0.0
 64:     counts = Counter(text)
 65:     n = len(text)
 66:     return -sum((c / n) * math.log2(c / n) for c in counts.values())
```
```python
 99:     for match in _AWS_KEY_RE.finditer(line):
100:         # Important: placeholder filtering never applies to AWS key patterns (official example
101:         # keys are intentionally planted in benchmarks and toy branches).
```
- **Line 28:** `(['"])([^\r\n'"]{16,})\1` uses backreference `\1` so opening and closing quotes match (`'...'` or `"..."`), and excludes newlines.
- **Line 127:** `if not _ENV_LOOKUP_RE.search(line):` skips any line calling `os.environ` or `os.getenv`.

### 4. Try it
Verify the exact Shannon entropy numbers with Python's standard library:
```bash
python3 -c 'import math; from collections import Counter; h=lambda s: -sum((c/len(s))*math.log2(c/len(s)) for c in Counter(s).values()); print("a*16:", round(h("a"*16), 4), "16-unique:", round(h("9X7kQ2mZ8pL4vR6t"), 4), "sample:", round(h("sk_live_"+"9X7kQ2mZ8pL4vR6tW1nB"), 4))'
```
Observed output:
```text
a*16: -0.0 16-unique: 4.0 sample: 4.5931
```

### 5. What would break if we removed it
- Remove `shannon_entropy >= 3.5`: dummy placeholders like `SECRET_KEY = "zzzzzzzzzzzzzzzzzzzzzzzz"` trigger false `"block"` findings.
- Apply `_is_placeholder` to `_AWS_KEY_RE`: `regress/sec-secret` (`AKIA...EXAMPLE`) silently stops firing!

### 6. Honest weaknesses
- Regexes miss unquoted secrets, non-AWS provider prefixes assigned to generic variable names (e.g. `header = "ghp_..."` without `token`/`secret`/`key` in the variable name), and multi-line strings.
- High-entropy strings `>= 16` chars assigned to `token = "..."` (such as a random UUID or base64 test fixture lacking `"example"`/`"your_"`) can trigger false positives.

### 7. Defense line
*"We combine AWS/private-key regexes with a quoted-assignment check gated by Shannon entropy `>= 3.5` and placeholder/`os.environ` exclusions—intentionally exempting AWS key regexes from placeholder filtering so documented example keys aren't missed."*

---

## 3. Strict Redaction, Zero-Leak Rule, Split Test Literals, and Caps

### 1. In plain words + analogy
If a developer accidentally commits a secret, **the worst thing a security reviewer can do is copy that secret into a JSON report, log file, or LLM prompt!**

`secrets.py` enforces **strict redaction** (`_redacted_repr` + `Evidence`):
- Keeps **only** the first **4 characters** + `"****"` (e.g. `"AKIA****"`), `length` (`20`), and a **12-char SHA-256 prefix** (`sha256_prefix`).
- The full secret value **never** appears in `Finding` (`id`, `title`, `explanation`, `evidence`), logs, errors, test output, or LLM prompts!
- **Why tests split secret literals (`"AKIA" + "IOSFODNN7EXAMPLE"`):** Both `toy_repo.py` and `test_security_agent.py` build test keys dynamically from two concatenated string pieces. Why? Because **GitHub Push Protection** blocks `git push` if a real-looking `AKIA...` literal sits verbatim in source code—and our own `test_toy_repo.py` asserts the full literal never appears in the generator source!
- **Caps (`MAX_SECURITY_FINDINGS = 30` in `security/agent.py`):** sorts combined Semgrep + secret findings by `(severity, path, start_line, id)`, keeps at most `30`, and sets `metrics["truncated"] = 1.0` if exceeded.

**Analogy:** When a security guard spots an exposed house key in the hallway, they write `"Found silver key starting with AKIA**** (length 20)"` in the incident log—they never photocopy the key's teeth into the public report!

### 2. Recorded Fact (`regress/sec-secret`)
Running `prreview security` on `regress/sec-secret` produces:
- `category`: `"SEC_secret"`, `severity`: `"high"`, `confidence`: `0.9`
- `evidence[0].data`: `{"pattern": "aws_access_key", "redacted": "AKIA****", "length": 20, "sha256_prefix": "<12-hex>"}`
- The full key itself never appears anywhere in stdout, stderr, or JSON!

### 3. The real code (`src/prreview/agents/security/secrets.py`, lines 93–94, 221–248)
```python
 93: def _redacted_repr(secret_val: str) -> str:
 94:     return f"{secret_val[:REDACTED_PREFIX_LEN]}****"
...
221:                 sha_prefix = hit.value_sha256[:SHA256_PREFIX_LEN]
222:                 location = Location(path=fd.path, start_line=hit.line_no, end_line=hit.line_no)
223:                 ev_data = {
224:                     "pattern": hit.pattern,
225:                     "redacted": hit.redacted,
226:                     "length": hit.length,
227:                     "sha256_prefix": sha_prefix,
228:                 }
229:                 evidence = Evidence(tool="secrets", kind="secret_match", data=ev_data)
230:                 key_ev = {"pattern": hit.pattern, "sha256_prefix": sha_prefix, "line": hit.line_no}
231:                 findings.append(
232:                     Finding(
233:                         id=make_finding_id("SEC_secret", location, key_ev),
...
241:                         explanation=(
242:                             f"Potential hard-coded secret matching pattern '{hit.pattern}' "
243:                             f"detected at line {hit.line_no} (redacted={hit.redacted})."
244:                         ),
```
Look at line 230: even `make_finding_id` hashes `sha256_prefix` rather than the raw secret!

### 4. Try it (light command on `/tmp/teach-toy`, then delete `/tmp/teach-toy`)
```bash
source ~/.venvs/prreview/bin/activate
python scripts/make_toy_repo.py /tmp/teach-toy
BASE=$(git -C /tmp/teach-toy/repo rev-parse main)
HEAD=$(git -C /tmp/teach-toy/repo rev-parse regress/sec-secret)
prreview security --repo /tmp/teach-toy/repo --base "$BASE" --head "$HEAD" --mode none --cleanup
rm -rf /tmp/teach-toy
```
Expected behavior: prints `AgentReport` JSON with one `SEC_secret` finding (`"pattern": "aws_access_key"`, `"redacted": "AKIA****"`, `"length": 20`, `"sha256_prefix"`), and the full AWS key never appears in the output.

### 5. What would break if we removed it
Without `_redacted_repr`: `FinalReview` JSON, trace logs, or Markdown PR comments would echo live production passwords straight onto GitHub or disk logs.

### 6. Honest weaknesses
- Showing the first 4 characters (`AKIA****`) slightly reveals the provider prefix (useful for recognition like `AKIA` or `sk_l`), though the secret itself remains hidden; and in `secrets.py`, `_read_text_allowing_dash_filename` duplicates most of `read_worktree_text_safely` (to handle leading `-` filenames like `--config=evil.py`).

### 7. Defense line
*"Every detected secret is immediately redacted to `first4****`, length, and a 12-char SHA-256 prefix—so raw credentials never enter a `Finding`, log, trace, test output, or LLM prompt."*

---

## Check Questions (Answers at the bottom)

1. Why does `_extract_added_lines` use a stripped-line multiset (`Counter`) AND why does `scan_added_secrets` *also* track `base_secret_ids`?
2. Why does `_is_placeholder` skip `"changeme"` / `"example"` on `generic_secret` matches, yet **intentionally NOT** run on `_AWS_KEY_RE`?
3. Why do `toy_repo.py` and `test_security_agent.py` construct test keys as `"AKIA" + "IOSFODNN7EXAMPLE"` instead of writing the 20-character string directly?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `_extract_added_lines` compares `line.strip()` counts in fast `O(N)` time so pure re-indentation does not look like a new line while duplicated secret lines are still caught. `base_secret_ids` (`{(pattern, sha256(value))}`) catches the case where an existing line was slightly edited (e.g., adding a comment) around an *old* secret—suppressing it because the exact `(pattern, value_sha256)` already existed in `base`.
2. Because AWS's own official documentation key (`"AKIA" + "IOSFODNN7EXAMPLE"`) ends with `"EXAMPLE"`. Filtering `"example"` on `_AWS_KEY_RE` would silently miss both our `regress/sec-secret` test branch and real credentials accidentally copied from AWS docs.
3. Splitting the literal prevents GitHub Push Protection (secret scanning on `git push`) and our own static checks from flagging the test generator source file itself as a leaked credential.

</details>
