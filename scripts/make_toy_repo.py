"""Build the deterministic `myapp` toy repository at a target directory."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from fixtures.toy_repo import build_toy_repo  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the deterministic myapp toy git repository with 13 test branches.",
    )
    parser.add_argument("dest", type=Path, help="Empty or non-existent target directory.")
    args = parser.parse_args()

    dest: Path = args.dest.expanduser().resolve()
    if dest.exists():
        if not dest.is_dir():
            print(f"Error: destination exists and is not a directory: {dest}", file=sys.stderr)
            return 1
        if any(dest.iterdir()):
            print(f"Error: destination directory is not empty: {dest}", file=sys.stderr)
            return 1

    toy = build_toy_repo(dest)
    print(f"repo_path: {toy.repo_path}")
    print(f"expected:  {toy.expected_path}")
    print(f"main_sha:  {toy.main_sha}")
    print("\nBranches:")
    for branch, sha in toy.branches.items():
        print(f"  {branch:<28} {sha}")

    sample_branch = "regress/ar1-cycle"
    sample_sha = toy.branches[sample_branch]
    print("\nExample command:")
    print(f"  prreview ingest --repo {toy.repo_path} --base {toy.main_sha} --head {sample_sha}")
    print("\nTip: look up any branch SHA with:")
    print(f"  git -C {toy.repo_path} rev-parse {sample_branch}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
