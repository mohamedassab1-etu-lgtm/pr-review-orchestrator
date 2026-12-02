# PR Review Orchestrator

Multi-agent system that reviews a pull request and detects architectural regressions (cycles, layer violations,
coupling spikes, API breaks) plus technical-debt and security findings, with an evidence-backed verdict and impact score.

Module: AI Agentique, Master 2 AI Systems Engineering, FSBM (Pr. Chemlal).
Start here: `docs/SETUP.md`, then `FIRST_PROMPT.md`. Decisions: `DECISIONS.md`. Spec: `docs/PROJECT_SPEC.md`.

Quick start (after setup): `prreview ingest --repo PATH --base SHA --head SHA`
