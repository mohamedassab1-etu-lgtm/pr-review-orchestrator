---
description: End a work session - verify, update PROGRESS.md, propose a commit
---
# /end-session
1. Run `pytest -q` and `ruff check .`. Report the result honestly.
2. Update `docs/PROGRESS.md`: done today, next step, open problems, decisions needing my approval.
3. Check that no secrets, data files or large files are staged (`git status`).
4. Propose a commit message (`type(scope): summary`) and list files to commit. Do not commit unless I say so.
5. Give me 3 questions I should be able to answer about today's code (to prepare the defense).
