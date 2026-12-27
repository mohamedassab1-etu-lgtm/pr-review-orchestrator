"""One analyst agent: a bounded loop of tool requests that ends with a typed answer."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict

from prreview.agentic.contracts import AnalystAnswer, AnalystStep, StepRecord, ToolCall
from prreview.agentic.limits import (
    MAX_FINDINGS_PER_AGENT,
    MAX_LISTED,
    MAX_NOTES_CHARS,
    MAX_TURNS,
    OLD_NOTE_CHARS,
    QUESTION_WORDS,
    THOUGHT_WORDS,
)
from prreview.agentic.llm import AgentLLM
from prreview.agentic.prompts import analyst_system
from prreview.agentic.tools import Toolbox
from prreview.llm_steps.redact import redact_secrets
from prreview.llm_steps.sanitize import sanitize_output_prose, wrap_untrusted
from prreview.schemas import AgentName, Finding, PRContext

StepLogger = Callable[[StepRecord], None]


class FinalStep(BaseModel):
    """Form of the last turn: no tool left, only the answer."""

    model_config = ConfigDict(extra="forbid")

    answer: AnalystAnswer


def describe_findings(findings: Sequence[Finding]) -> str:
    """Compact JSON of findings for a prompt; every text from the repository is marked untrusted.

    Hard-coded secrets are never sent to an LLM, not even redacted.
    """
    items: list[dict[str, Any]] = []
    for f in [f for f in findings if f.category != "SEC_secret"][:MAX_FINDINGS_PER_AGENT]:
        facts = redact_secrets(json.dumps(f.evidence[0].data, sort_keys=True, default=str))
        items.append(
            {
                "finding_id": f.id,
                "category": f.category,
                "severity": f.severity,
                "line": f.location.start_line,
                "path_and_facts": wrap_untrusted(f"{f.location.path} {facts}", max_chars=900),
            }
        )
    return json.dumps(items, indent=1)


def describe_changes(pr: PRContext) -> str:
    """Changed files with the line ranges after the PR (never the PR title or description)."""
    lines = []
    for item in pr.file_details[:MAX_LISTED]:
        ranges = ", ".join(f"{a}-{b}" for a, b in item.changed_ranges[:8])
        # The path comes first and alone: agents used to copy the word before it into the path.
        lines.append(f"{item.path} ({item.category}, {item.status}, lines {ranges or 'none'})")
    extra = len(pr.file_details) - MAX_LISTED
    if extra > 0:
        lines.append(f"... and {extra} more files")
    return wrap_untrusted("\n".join(lines))


def join_notes(notes: Sequence[str]) -> str:
    """Notes of the investigation, oldest first; old ones are shortened when space runs out."""
    kept = list(notes)
    for position in range(len(kept) - 1):  # the newest note is never shortened
        if sum(map(len, kept)) <= MAX_NOTES_CHARS:
            break
        if len(kept[position]) > OLD_NOTE_CHARS:
            kept[position] = kept[position][:OLD_NOTE_CHARS] + " [shortened]"
            if kept[position].count("<untrusted>") > kept[position].count("</untrusted>"):
                kept[position] += "\n</untrusted>"
    return "\n\n".join(kept) if kept else "none yet"


def investigate(
    agent: AgentName,
    question: str,
    findings: Sequence[Finding],
    pr: PRContext,
    toolbox: Toolbox,
    llm: AgentLLM,
    log: StepLogger,
) -> AnalystAnswer:
    """Let one analyst work on its question. LLM errors are raised: the caller applies default rules."""
    system = analyst_system(agent, toolbox.manual(agent))
    opening = (
        f"QUESTION FROM THE SUPERVISOR\n{sanitize_output_prose(question, QUESTION_WORDS)}\n\n"
        f"CHANGED FILES\n{describe_changes(pr)}\n\n"
        f"YOUR FINDINGS\n{describe_findings(findings)}\n\n"
        f"LEADS (facts computed by code, not judged yet)\n{toolbox.leads()}\n\n"
        f"CHANGED CODE (numbers = lines after the PR, + added, - removed)\n{toolbox.opening_change()}\n\n"
    )
    notes: list[str] = []
    asked: set[str] = set()
    for turn in range(1, MAX_TURNS):
        user = f"{opening}NOTES FROM YOUR TOOLS\n{join_notes(notes)}\n\nTURN {turn} OF {MAX_TURNS}"
        step = llm.ask(system, user, AnalystStep)
        thought = sanitize_output_prose(redact_secrets(step.thought), THOUGHT_WORDS)
        if step.action == "finish" and step.answer is not None:
            log(StepRecord(agent=agent, turn=turn, thought=thought, action="answer"))
            return step.answer
        assert step.call is not None  # guaranteed by the validator of AnalystStep
        label = _label(step.call)
        result = (
            "You already asked this; read your notes." if label in asked else toolbox.run(agent, step.call)
        )
        asked.add(label)
        notes.append(f"[{label}]\n{result}")
        outcome = "refused" if result.startswith("ERROR") else f"{len(result)} characters"
        log(StepRecord(agent=agent, turn=turn, thought=thought, action=label, result=outcome))

    user = f"{opening}NOTES FROM YOUR TOOLS\n{join_notes(notes)}\n\nLAST TURN: give your answer now."
    answer = llm.ask(system, user, FinalStep).answer
    log(StepRecord(agent=agent, turn=MAX_TURNS, action="answer", result="last turn"))
    return answer


def _label(call: ToolCall) -> str:
    target = sanitize_output_prose(redact_secrets(call.target), 12)[:120]
    where = f", line {call.line}" if call.line > 1 else ""
    side = ", before the PR" if call.side == "base" else ""
    return f"{call.tool}({target}{where}{side})"
