---
name: check
description: Run the project's standard checks (tests, lint, format, types, secret grep, leftover sandbox containers, git status) with the venv active, and summarise the result. Use when the user types /check or asks whether everything is green.
disable-model-invocation: true
---

# /check

Run these one after the other from the repository root and show the last lines of each output.
Do not fix anything unless the user asks; report what failed and the likely cause.

```
source ~/.venvs/prreview/bin/activate
which python
ollama stop qwen2.5-coder:7b 2>/dev/null; true
pytest -q
ruff check . && ruff format --check . && mypy src/prreview eval
grep -rnE "AKIA[0-9A-Z]{16}" --include=*.py --include=*.md --include=*.yaml --include=*.json --include=*.html . | grep -v docs/learn
docker ps -a --filter label=org.prreview.sandbox=1
git status --short
```

Expected: all tests pass, ruff and mypy clean, the secret grep prints nothing, no sandbox containers.

Known causes of failures (from docs/HANDOFF.md):
- Many `OSError` on temporary folders: `/tmp/pytest-of-mohamed` is owned by root. Ask the user to run
  `sudo rm -rf /tmp/pytest-of-mohamed`, then rerun. Never run pytest with sudo.
- Docker errors: Docker Desktop is not running or crashed. Ask the user to restart it.
- If the user adds "docker" as an argument ($ARGUMENTS), also run `pytest -m docker` after stopping
  Ollama, one Docker test file at a time if memory is below 5 GB available (`free -h`).
