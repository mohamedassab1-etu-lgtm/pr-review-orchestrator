#!/usr/bin/env bash
# Prove that a fresh copy of the project installs and works (Phase 7c).
#
# What it does, in a temporary folder that is deleted at the end:
#   1. get the project: `git clone SOURCE` (default), or with --working-tree a copy of the files the
#      next commit would contain (tracked + new, ignored files excluded), to test before committing;
#   2. create a new venv and install exactly: pip install -r requirements.lock, then
#      pip install -e ".[dev,data,security,web]"   (needs network for pip);
#   3. build the toy repo, run `prreview ingest` and a tools-only review (no LLM, no Docker);
#   4. run a quick subset of tests (skip with --no-tests).
#
# Usage:
#   scripts/reproduce.sh                       # clone this checkout's committed HEAD
#   scripts/reproduce.sh git@github.com:mohamedassab1-etu-lgtm/pr-review-orchestrator.git
#   scripts/reproduce.sh --working-tree        # what the next commit would contain
# Nothing from an analysed repository is ever executed: the review only parses the toy repo.
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
SOURCE="$PROJECT"
MODE="clone"
RUN_TESTS=1
for arg in "$@"; do
  case "$arg" in
    --working-tree) MODE="copy" ;;
    --no-tests) RUN_TESTS=0 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) SOURCE="$arg" ;;
  esac
done
PYTHON="${PYTHON:-python3}"

TMP="$(mktemp -d -t prreview-repro-XXXXXX)"
cleanup() { rm -rf -- "$TMP"; }
trap cleanup EXIT
step() { printf '\n== %s (%ss)\n' "$1" "$SECONDS"; }

step "1/4 get the project into $TMP/repo ($MODE)"
if [[ "$MODE" == "copy" ]]; then
  mkdir -p "$TMP/repo"
  (cd "$PROJECT" && git ls-files -z --cached --others --exclude-standard \
    | xargs -0 -I{} sh -c 'test -e "$1" && echo "$1"' _ {} \
    | tar -cf - -T -) | tar -xf - -C "$TMP/repo"
  git -C "$TMP/repo" init -q && git -C "$TMP/repo" add -A
  git -C "$TMP/repo" -c user.name=repro -c user.email=repro@example.invalid commit -qm "working tree"
else
  git clone --quiet "$SOURCE" "$TMP/repo"
fi
git -C "$TMP/repo" log --oneline -1

step "2/4 fresh venv + exact install"
"$PYTHON" -m venv "$TMP/venv"
# shellcheck disable=SC1091
source "$TMP/venv/bin/activate"
cd "$TMP/repo"
pip install --quiet --upgrade pip
pip install --quiet -r requirements.lock
# --no-deps: every dependency is already pinned by the lock; `pip check` below proves nothing is missing.
pip install --quiet --no-deps -e ".[dev,data,security,web]"
pip check
python -c "import prreview, sys; print('prreview', prreview.__file__, 'python', sys.version.split()[0])"

step "3/4 toy repo, ingest, tools-only review"
python scripts/make_toy_repo.py "$TMP/toy" > /dev/null
TOY="$TMP/toy/repo"
BASE="$(git -C "$TOY" rev-parse main)"
HEAD="$(git -C "$TOY" rev-parse regress/ar1-cycle)"
export PRREVIEW_WORKDIR="$TMP/work"
prreview ingest --repo "$TOY" --base "$BASE" --head "$HEAD" | head -5
prreview review --repo "$TOY" --base "$BASE" --head "$HEAD" --mode none --no-llm \
  --out "$TMP/out" --workdir "$TMP/work" > /dev/null 2> "$TMP/review.log"
python - "$TMP/out/final.json" <<'EOF'
import json, sys
final = json.load(open(sys.argv[1]))
print("verdict", final["verdict"], "impact", final["impact_score"], "findings", len(final["findings"]))
assert final["verdict"] == "comment", "expected verdict comment on regress/ar1-cycle"
EOF

if [[ "$RUN_TESTS" == "1" ]]; then
  step "4/4 quick test subset"
  python -m pytest -q -p no:warnings tests/test_schemas.py tests/test_toy_repo.py tests/test_rescore.py tests/test_demo.py
else
  step "4/4 tests skipped (--no-tests)"
fi

step "done: clean install works (temporary folder removed on exit)"
