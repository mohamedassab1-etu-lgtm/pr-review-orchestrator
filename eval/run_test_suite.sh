#!/usr/bin/env bash
# Sequential, memory-safe, resumable TEST-split runner for B1, A1, A2, B3, and B0.
# Do NOT run until DEV tuning is frozen and tagged (`git tag dev-freeze`), with a clean git tree.
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-$HOME/.venvs/prreview/bin/python}"
MODE="${SANDBOX_MODE:-none}"
MODEL_NAME="${LLM_MODEL_SMALL:-qwen2.5-coder:7b}"

check_free_ram() {
  echo "=== Memory status ===" >&2
  free -h >&2
}

stop_ollama_model() {
  if command -v ollama >/dev/null 2>&1; then
    echo "=== Stopping Ollama model ($MODEL_NAME) to free RAM ===" >&2
    ollama stop "$MODEL_NAME" >/dev/null 2>&1 || true
  fi
}

echo "=== Verifying clean working tree before --split test --final ===" >&2
if [ -n "$(git status --porcelain)" ]; then
  echo "ERROR: git working tree is dirty. Commit or stash changes and tag dev-freeze first." >&2
  exit 1
fi

check_free_ram

# 1. No-LLM configs first (keep Ollama unloaded)
stop_ollama_model
check_free_ram
echo "=== [1/5] Running B1 (tools-only) on TEST ===" >&2
"$PYTHON_BIN" eval/run_benchmark.py --config eval/configs/b1.yaml --split test --mode "$MODE" --final

check_free_ram
echo "=== [2/5] Running A2 (no triage; Verifier only) on TEST ===" >&2
"$PYTHON_BIN" eval/run_benchmark.py --config eval/configs/a2.yaml --split test --mode "$MODE" --final

# 2. LLM configs (A1, B3, B0): stop model afterward
check_free_ram
echo "=== [3/5] Running A1 (triage, no verify) on TEST ===" >&2
"$PYTHON_BIN" eval/run_benchmark.py --config eval/configs/a1.yaml --split test --mode "$MODE" --final

check_free_ram
echo "=== [4/5] Running B3 (full pipeline) on TEST ===" >&2
"$PYTHON_BIN" eval/run_benchmark.py --config eval/configs/b3.yaml --split test --mode "$MODE" --final

check_free_ram
echo "=== [5/5] Running B0 (zero-shot diff LLM baseline) on TEST ===" >&2
"$PYTHON_BIN" eval/run_benchmark.py --config eval/configs/b0.yaml --split test --mode none --final

stop_ollama_model
check_free_ram

echo "=== Generating final TEST comparison report ===" >&2
"$PYTHON_BIN" eval/report.py --final
