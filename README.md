# PR Review Orchestrator

Multi-agent system that reviews a pull request and detects architectural regressions (cycles, layer violations,
coupling spikes, API breaks) plus technical-debt and security findings, with an evidence-backed verdict and impact score.

Module: AI Agentique, Master 2 AI Systems Engineering, FSBM (Pr. Chemlal).
Start here: `docs/SETUP.md`, then `FIRST_PROMPT.md`. Decisions: `DECISIONS.md`. Spec: `docs/PROJECT_SPEC.md`.

## Quick start

```bash
source ~/.venvs/prreview/bin/activate
python scripts/make_toy_repo.py /tmp/toy-repo

# Look up SHAs from branch names, then ingest a branch PR:
BASE=$(git -C /tmp/toy-repo/repo rev-parse main)
HEAD=$(git -C /tmp/toy-repo/repo rev-parse regress/ar1-cycle)
prreview ingest --repo /tmp/toy-repo/repo --base "$BASE" --head "$HEAD"
```

Pass `--cleanup` to `prreview ingest` if you want to remove the created base/head worktrees right after printing JSON.
