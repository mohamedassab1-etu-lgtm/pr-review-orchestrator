"""Files written by agent mode: `agents.json`, and an "Agents" section in `report.md`."""

from __future__ import annotations

from pathlib import Path

from prreview.agentic.contracts import AgentLog
from prreview.llm_steps.sanitize import redact_secrets

AGENTS_FILE = "agents.json"
_METADATA_TITLE = "## Run Metadata"


def agents_section(log: AgentLog) -> str:
    """Markdown section: what was asked, decided and refused."""
    lines = ["## Agents"]
    lines += [f"- Task for {t.agent}: {t.question}" for t in log.plan]
    for d in log.decisions:
        if d.before != d.proposed:
            outcome = "accepted" if d.accepted else "refused, default rule kept"
            lines.append(f"- `{d.finding_id}`: {d.before} -> {d.proposed} ({outcome}: {d.why})")
    if log.verdict is not None:
        v = log.verdict
        proposal = f", supervisor proposed {v.proposed}" if v.proposed else ""
        lines.append(f"- Verdict: default rules {v.default_rules}{proposal}, final {v.final} ({v.why})")
    unproven = [r for r in log.remarks if r.status == "not_confirmed"]
    if unproven:
        lines += ["", "### AI remarks, not confirmed (they count for nothing)"]
        lines += [f"- {r.path}:{r.line} {r.subject}: {r.explanation} ({r.detail})" for r in unproven]
    return redact_secrets("\n".join(lines)) + "\n\n"


def write_agent_files(out_dir: Path, log: AgentLog, markdown: str) -> None:
    """Save the log and the report with the agents' section placed before the metadata."""
    (out_dir / AGENTS_FILE).write_text(log.model_dump_json(indent=2) + "\n", encoding="utf-8")
    head, title, tail = markdown.rpartition(_METADATA_TITLE)
    text = head + agents_section(log) + title + tail if title else markdown + "\n" + agents_section(log)
    (out_dir / "report.md").write_text(text, encoding="utf-8")
