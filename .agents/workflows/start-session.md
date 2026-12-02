---
description: Start a work session - load context, check repo health, propose today's plan
---
# /start-session
1. Read `DECISIONS.md`, `docs/PROGRESS.md`, `docs/ROADMAP.md`. State which week and which roadmap item we are on.
2. Run `git status` and `git log --oneline -10`. Report uncommitted changes.
3. Run `pytest -q` and `ruff check .`. Report failures (do not fix yet).
4. Read the relevant section of `docs/PROJECT_SPEC.md` for the next item.
5. Propose a plan for this session: at most 3 tasks, each with goal, files to touch, tests to add, and the
   invariants involved (see `01-design-invariants.md`).
6. STOP and wait for my approval before changing any file.
