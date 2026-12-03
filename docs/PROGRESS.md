# PROGRESS.md — running log (updated by /end-session)

## Current status
- Plan: 2 weeks (14 days), assumed start 2026-12-02, Day 14 = 2026-12-15 (confirm the real deadline). No Docker until the project is finished.
- Day / phase: Day 1 — Phase 1 (Foundations)
- Done: workspace created (AGENTS.md, rules, workflows, specs, dataset script); plan and docs revised to the 2-week, no-Docker version; datasets downloaded and SWE-bench subset manifest (`eval/datasets/swebench_subset.json`) committed; LLM provider configured for local Ollama (`qwen2.5-coder:7b`) in `.env.example`.
- Next: Phase 1 Step 1 (Skeleton) through Step 6 (CLI).
- Open problems: none yet.
- Decisions needing approval: D3 set to local Ollama (`qwen2.5-coder:7b`); confirm open questions in `DECISIONS.md` with the professor.

## Log
| Date | Done | Next | Notes |
|------|------|------|-------|
| 2026-12-02 | Workspace bootstrapped | Week 1 scaffolding | |
| 2026-12-02 | Plan changed to 2 weeks; Docker removed from the MVP (D8, D10 updated) | Phase 1 scaffolding | Docker only after all deliverables are done |
| 2026-12-03 | Datasets downloaded (`swebench_subset.json` committed); docs/rules aligned with no-Docker safeguards and `.env.example` | Phase 1 Step 1 (Skeleton) | Local Ollama `qwen2.5-coder:7b` |