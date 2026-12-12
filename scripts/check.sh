#!/usr/bin/env bash
# The project's quality gate (Phase 7c): lint, format check, types, unit tests.
# Docker tests (pytest -m docker) and real-LLM tests (pytest -m integration) are opt-in and not run here.
# Usage: scripts/check.sh   (with the venv active, or it activates ~/.venvs/prreview if present)
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -z "${VIRTUAL_ENV:-}" && -f "$HOME/.venvs/prreview/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "$HOME/.venvs/prreview/bin/activate"
fi
echo "== ruff check";        ruff check .
echo "== ruff format check"; ruff format --check .
echo "== mypy";              mypy src/prreview eval
echo "== pytest";            pytest -q -p no:warnings
echo "All checks passed."
