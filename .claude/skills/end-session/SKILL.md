---
name: end-session
description: Close a work session the way the project always did. Follows .agents/workflows/end-session.md (update docs/PROGRESS.md and give defense practice questions), and also updates docs/HANDOFF.md so the next session can continue. Use when the user types /end-session.
disable-model-invocation: true
argument-hint: "[optional focus for the practice questions]"
---

# /end-session

1. Read `.agents/workflows/end-session.md` and follow it exactly. It updates `docs/PROGRESS.md`
   and gives the user practice questions for the defense. Focus (may be empty): $ARGUMENTS
2. Then update `docs/HANDOFF.md`:
   - section 3 (table): add or complete the row of the phase that finished (tests count, commit hash);
   - section 7 (current state): what is committed, what is not, open problems, in a few lines;
   - section 8 (next): the ordered next steps.
   Keep the file short: replace outdated lines instead of adding history (history is in git).
3. Show `git diff --stat` and propose:
   ```
   git add docs/PROGRESS.md docs/HANDOFF.md
   git commit -m "docs: end of session progress"
   git push
   ```
   Wait for the user's ok before running it.
4. Give the user the practice questions in the chat, without the answers (the answers go at the end of
   the progress entry if the workflow file says so).
