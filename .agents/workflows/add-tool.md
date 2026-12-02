---
description: Add a new analysis tool function (typed, documented, traced, tested)
---
# /add-tool <tool name and purpose>
1. Decide which analyst owns it (dependency, debt, security) and whether it is deterministic (preferred).
2. Define input/output pydantic models in `schemas.py` or the analyst package.
3. Write the function with a typed signature and a Google-style docstring (Args, Returns, example of format) - the
   docstring is a prompt for the LLM if the tool is exposed to it.
4. Make it a pure function over base/head data where possible; keep I/O in an adapter.
5. Bound it: timeout, size caps, deterministic ordering of results.
6. Return evidence objects usable in `Finding.evidence`.
7. Add unit tests on `tests/fixtures/toy_repo_*` (positive, negative, failure case).
8. Register the tool in the analyst's tool list. Do NOT create MCP wrappers (decision D4) until asked.
9. Update `docs/PROJECT_SPEC.md` only if the contract changed, and tell me.
