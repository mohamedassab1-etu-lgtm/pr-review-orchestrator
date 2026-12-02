---
description: Implement one roadmap task safely - plan, tests first, code, verify invariants, update progress
---
# /implement-task <task description or roadmap item>
1. Restate the goal in 2 sentences and list acceptance criteria (testable).
2. Read the matching section in `docs/PROJECT_SPEC.md`. If the spec and the installed library API differ, say so.
3. Write a short plan (files, functions, data structures, edge cases, failure policy). WAIT for my approval if more
   than one file changes or a new dependency is needed.
4. Write tests first (fixtures in `tests/fixtures/`), including at least one failure-case test.
5. Implement the smallest solution that passes. Add "Design note" comments for non-obvious choices.
6. Run `pytest -q` and `ruff check . && ruff format .`.
7. Check the invariants checklist in `01-design-invariants.md` and the security rule `02-security-sandbox.md`.
8. Show me: what changed, why, how to run it, and what is still not done.
9. Append an entry to `docs/PROGRESS.md`.
