---
description: Generate a small toy Python repository with a layered architecture and planted regressions
---
# /make-toy-repo <name>
Goal: a reproducible fixture generator under `tests/fixtures/` that builds a git repo in a temp dir at test time (never commit a `.git` repository inside `tests/fixtures/`; `tests/fixtures/` only holds the generator and `expected.json`).
1. Create `tests/fixtures/make_toy_repo.py` (or extend it) that builds a git repository in a temp dir:
   package `myapp` containing the modules in `architecture.yaml` (`api`, `cli`, `services`, `domain`, `db`, `clients`, `legacy`), 200-500 lines total.
2. Create a clean history of ~10 commits on `main`.
3. Create branches, each from `main`, with exactly ONE planted change:
   cycle (AR1), layer violation (AR2), coupling spike (AR3), god module (AR5), API break (AR7),
   SQL injection snippet (SEC), hard-coded secret (SEC), plus 4 harmless branches
   (rename a variable, add docstring, reformat, move an import inside the same layer).
4. Write `expected.json` mapping each branch to its expected category (or none).
5. Add a test that builds the repo and checks the expected labels exist and that every file still parses.
6. Never execute the toy repo's code.
