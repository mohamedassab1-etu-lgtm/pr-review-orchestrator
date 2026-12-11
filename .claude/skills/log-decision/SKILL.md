---
name: log-decision
description: Record a design decision in DECISIONS.md following .agents/workflows/log-decision.md. Use when a phase prompt says /log-decision, when the user asks to record a decision, or when an implementation choice changes a documented decision.
argument-hint: "[the decision in one sentence]"
---

# /log-decision

Decision to record: $ARGUMENTS

1. Read `.agents/workflows/log-decision.md` and follow it exactly (format, numbering, where in
   `DECISIONS.md` the entry goes, the log row).
2. If the workflow file is missing, add a row to the decision log in `DECISIONS.md` with today's date,
   the decision, the reason, and the alternatives rejected, in the same style as the existing rows.
3. Show the user `git diff DECISIONS.md`. Do not commit on your own: the phase commit includes it.
