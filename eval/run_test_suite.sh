#!/usr/bin/env bash
# Sequential, memory-safe, resumable TEST-split runner for B1, A2, A1, B3, and B0.
# Do NOT run until DEV tuning is frozen and tagged (`git tag dev-freeze`), on a clean tree.
set -euo pipefail

DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    *)
      echo "Usage: $0 [--dry-run]" >&2
      exit 2
      ;;
  esac
done

PYTHON_BIN="${PYTHON_BIN:-$HOME/.venvs/prreview/bin/python}"
MODE="${SANDBOX_MODE:-none}"
MODEL_NAME="${LLM_MODEL_SMALL:-qwen2.5-coder:7b}"
MIN_AVAIL_MB=3072
LOG_FILE="reports/eval/test_suite.log"

CONFIGS=(
  "b1:eval/configs/b1.yaml:$MODE:no_llm:~1.5 min"
  "a2:eval/configs/a2.yaml:$MODE:no_llm:~1.5 min"
  "a1:eval/configs/a1.yaml:$MODE:llm:~2 min"
  "b3:eval/configs/b3.yaml:$MODE:llm:~3 min"
  "b0:eval/configs/b0.yaml:none:llm:~15-20 min"
)

avail_mb() {
  awk '/MemAvailable:/ {print int($2/1024)}' /proc/meminfo
}

guard_summary() {
  "$PYTHON_BIN" -c '
import hashlib, json
from pathlib import Path
from eval.run_benchmark import _git_head_commit, _list_dirty_files
dirty = _list_dirty_files()
commit = _git_head_commit()
mhash = hashlib.sha256(Path("eval/datasets/injection_manifest.json").read_bytes()).hexdigest()[:16]
print(f"COMMIT={commit}")
print(f"MANIFEST_HASH={mhash}")
if dirty:
    print("TREE_GUARD=DIRTY:" + ",".join(dirty))
else:
    print("TREE_GUARD=CLEAN")
ledger = Path("eval/datasets/test_runs.jsonl")
if ledger.is_file():
    done = [json.loads(l)["config_name"] for l in ledger.read_text().splitlines() if l.strip() and json.loads(l).get("status") == "completed"]
    print("COMPLETED_LEDGER=" + (",".join(done) if done else "none"))
else:
    print("COMPLETED_LEDGER=none")
'
}

if [ "$DRY_RUN" -eq 1 ]; then
  echo "=== DRY RUN: TEST Suite Plan (executes and writes nothing) ==="
  echo "Mode: $MODE | Small/Large model: $MODEL_NAME"
  echo "Run order (cheapest first):"
  idx=1
  for item in "${CONFIGS[@]}"; do
    IFS=: read -r name cfg cfg_mode kind est <<< "$item"
    echo "  $idx. $name ($cfg, mode=$cfg_mode, kind=$kind, est=$est)"
    idx=$((idx + 1))
  done
  echo "Total estimated duration: ~23-28 min"
  echo "=== Guards ==="
  guard_summary
  echo "=== Memory status ==="
  free -h
  avail=$(avail_mb)
  echo "MemAvailable: ${avail} MB (required before LLM configs: >= ${MIN_AVAIL_MB} MB)"
  exit 0
fi

mkdir -p "$(dirname "$LOG_FILE")"
exec > >(tee -a "$LOG_FILE") 2>&1

log_line() {
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"
}

stop_ollama_model() {
  if command -v ollama >/dev/null 2>&1; then
    log_line "Stopping Ollama model ($MODEL_NAME) before no-LLM config..."
    ollama stop "$MODEL_NAME" >/dev/null 2>&1 || true
  fi
}

wait_for_ram() {
  local cfg_name="$1"
  local attempt=1
  while [ "$attempt" -le 5 ]; do
    local avail
    avail=$(avail_mb)
    if [ "$avail" -ge "$MIN_AVAIL_MB" ]; then
      log_line "RAM check OK for $cfg_name: ${avail} MB >= ${MIN_AVAIL_MB} MB"
      return 0
    fi
    log_line "LOW RAM before $cfg_name: ${avail} MB < ${MIN_AVAIL_MB} MB (retry $attempt/5 in 60s)..."
    sleep 60
    attempt=$((attempt + 1))
  done
  log_line "ERROR: Available memory stayed below ${MIN_AVAIL_MB} MB after 5 retries; aborting before $cfg_name."
  return 1
}

log_line "=== Starting TEST Suite ==="
guard_info=$(guard_summary)
echo "$guard_info"
if echo "$guard_info" | grep -q "^TREE_GUARD=DIRTY:"; then
  log_line "ERROR: unclean working tree. Commit changes and tag dev-freeze first."
  exit 1
fi

FAILED_CONFIGS=()
for item in "${CONFIGS[@]}"; do
  IFS=: read -r name cfg cfg_mode kind est <<< "$item"
  free -h
  if [ "$kind" = "no_llm" ]; then
    stop_ollama_model
  else
    if ! wait_for_ram "$name"; then
      FAILED_CONFIGS+=("$name(low_ram)")
      break
    fi
  fi

  log_line "=== Running $name ($cfg, --split test --mode $cfg_mode --final, est $est) ==="
  set +e
  "$PYTHON_BIN" eval/run_benchmark.py --config "$cfg" --split test --mode "$cfg_mode" --final
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    log_line "WARNING: config $name failed with exit code $rc; continuing remaining configs."
    FAILED_CONFIGS+=("$name(rc=$rc)")
  else
    log_line "Config $name finished cleanly."
  fi
done

stop_ollama_model
free -h

log_line "=== Generating final TEST comparison report ==="
set +e
"$PYTHON_BIN" eval/report.py --final
rep_rc=$?
set -e

if [ "${#FAILED_CONFIGS[@]}" -gt 0 ] || [ "$rep_rc" -ne 0 ]; then
  log_line "TEST SUITE FINISHED WITH FAILURES: ${FAILED_CONFIGS[*]} report_rc=$rep_rc"
  exit 1
fi

log_line "=== TEST SUITE COMPLETED CLEANLY ==="
