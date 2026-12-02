---
trigger: always_on
description: Python coding standards, project layout and style for the PR Review Orchestrator
---
# Coding standards

- Python 3.11+. Source in `src/prreview/` (src layout). Tests in `tests/`. Evaluation code in `eval/`.
- Type hints everywhere. pydantic v2 for all data crossing a boundary. `ruff` for lint and format.
- Small pure functions for analysis (input -> output, no hidden state, no I/O inside metric functions).
  I/O (git, files, subprocess, network) lives in thin adapter functions that are easy to fake in tests.
- Deterministic outputs: sort collections before returning or serialising; stable ids via hashing
  (category + location + key evidence). Seed any randomness through a parameter.
- Errors: tools return a result object with `status`/`errors` or raise a specific exception that the node wrapper
  catches. No bare `except:`. Never swallow errors silently; log them in the trace.
- Logging: use `logging`, not `print`, except in CLI output. Every node writes a JSONL trace line
  (node, status, seconds, tokens) via `observability/trace.py`.
- Config: thresholds, budgets, model names live in `config.py` / YAML, never hard-coded in logic.
- Tool functions exposed to LLM agents: typed signature + Google-style docstring (Args/Returns, with an example of
  the expected format). The docstring is a technical prompt (course Ch.3). Keep tools few and coarse.
- Comments explain WHY, not what. The student must be able to defend each design choice: add a short
  "Design note" comment where a non-obvious choice is made, and link it to a decision (D#) or invariant.
- Keep functions under ~40 lines and modules focused. Prefer clarity over cleverness.
- Git: small commits, message format `type(scope): summary` (feat, fix, test, docs, refactor, chore).
  Do not commit `data/`, `.env`, `.venv/`, large files, or generated reports.
- Record exact versions in `requirements.lock` after install; tree-sitter, langgraph, semgrep, pydantic APIs have
  changed often, so check installed versions before copying snippets.
