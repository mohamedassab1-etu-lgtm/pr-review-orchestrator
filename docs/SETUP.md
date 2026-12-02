# SETUP.md — step by step (you, the human)

Goal: end with a project folder that Antigravity understands, datasets downloaded, and FIRST_PROMPT.md ready to paste.
The project follows a **2-week plan** (`docs/ROADMAP.md`) and uses **no Docker** (decision D8).

## 0. Install once
- **Git**, **Python 3.11+**, **Antigravity** (signed in with your Google account).
- **No Docker.** Do not install or configure it for this project; it is only considered after everything else is done.
- **Windows users:** Semgrep does not run natively. Open the project from **WSL2** (Ubuntu) and run the whole project
  there, or run only the Security agent from WSL2. If Semgrep is unavailable, the Security agent degrades to a
  partial report (secret scan only) and the rest of the project still works.

## 1. Create the project folder
1. Create a folder, e.g. `pr-review-orchestrator`, and copy the whole content of the workspace bundle into it
   (the hidden `.agents/` folder must be copied too; on Windows enable "show hidden files").
2. Keep your own `DECISIONS.md` (the bundle contains the same one with an extra log row).
3. The empty `docker/` folder is not needed: delete it.
4. In a terminal inside the folder:
```
git init
git add .
git commit -m "chore: bootstrap workspace (rules, workflows, specs, dataset script)"
```
Do NOT put `.agents/` in `.gitignore`: Antigravity must be able to index it.

## 2. Python environment
```
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev,data]"
```
`pip install -e ".[security]"` installs Semgrep (Linux/macOS/WSL2). If an install fails because of a version
problem, tell the agent: it should adapt `pyproject.toml`, then run `pip freeze > requirements.lock`.

## 3. Secrets
Copy `.env.example` to `.env`. Fill only what you have today. Never commit `.env`.
Two different LLMs exist in this project, do not confuse them:
- **Antigravity's agent** (writes the code with you) — configured inside Antigravity.
- **The project's runtime LLM** (called by your orchestrator when it reviews a PR; decision D3) — needs an API key
  in `.env`. Options: a free-tier API key from a provider you already use, or a local model (Ollama). Check the
  current free-tier limits yourself; the code keeps the provider swappable. Choose two sizes: small and large.
  **Decide this on Day 1**: with only 2 weeks there is no time to lose on it.

## 4. Open the folder in Antigravity and check it sees your files
1. File > Open Folder > select the project root.
2. Open the Agent panel; use the "..." menu > **Customizations**.
3. **Rules** tab: you should see `AGENTS.md` and the five rules from `.agents/rules/`. They are meant to be always on.
   If a rule is not active, set it to "Always On" in the UI.
4. **Workflows** tab: you should see `/start-session`, `/implement-task`, `/add-tool`, `/make-toy-repo`,
   `/run-eval`, `/end-session`, `/log-decision`.
5. If nothing appears: confirm the folder is the workspace root and the files are in `.agents/`. Older builds read
   `.agent/` (singular); copying the folder to `.agent/` is a harmless fallback.
(Menu names can change between Antigravity versions; the concepts stay the same.)

## 5. Safe agent settings (recommended for a student project)
- Use **Planning mode** for anything bigger than a small edit (the agent writes a plan you can comment on first).
- Set review/terminal policies to ask you before running commands or changing many files, at least during Days 1–3.
- Keep browser tools off unless needed. Never let the agent run destructive git commands without asking
  (the security rule already forbids it).
- Read every diff. You must be able to explain every line at the defense; use `/end-session` to get 3 practice questions.

## 6. Download the datasets
Follow `docs/DATASETS.md` (SWE-bench lite + subset + 2–3 repos). CodeReviewer is optional and comes last.
Commit only `eval/datasets/swebench_subset.json`, never `data/`.

## 7. Ask your professor (send today)
Submission format and deadline (this plan assumes 2 weeks from 2026-12-02) · is LangGraph acceptable (or is a framework
imposed) · live demo expected · any restriction on LLM provider/external APIs.

## 8. Start
1. Open a new conversation in the Agent Manager, mode: Planning.
2. Paste the content of `FIRST_PROMPT.md`.
3. Read the plan the agent produces, comment on it, approve, then review the result.

## 9. Working rhythm for the next two weeks
`/start-session` -> pick one task -> `/implement-task <task>` (plan, tests first, implement, verify invariants) ->
review diff -> commit -> `/end-session`. At the end of each phase check its exit test in `docs/ROADMAP.md`.
Use `/log-decision` for any change to `DECISIONS.md`. Never ask the agent to "build everything". If you fall behind,
use the "cut in this order" list at the bottom of the roadmap instead of skipping the evaluation or the report.