"""Typed messages between the agents and the code (invariant 7).

The LLM never acts. It fills one of these forms, pydantic checks the form, then code decides what to do.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from prreview.agentic.limits import MAX_NEW_FINDINGS
from prreview.schemas import AgentName, Severity

ToolName = Literal[
    "read_code",
    "show_change",
    "search_code",
    "module_links",
    "impact_of",
    "compare_api",
    "new_packages",
]
Verdict = Literal["approve", "comment", "request_changes", "block"]
# `other` is for a real concern that no code check can confirm: it is shown, never counted.
NewCategory = Literal["AR5_god_module", "AR7_api_break", "AR8_new_infra_dep", "SEC_sast", "other"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolCall(_Strict):
    """One request to a read-only tool. Unused fields keep their default."""

    tool: ToolName
    target: str = Field(default="", max_length=300)
    line: int = Field(default=1, ge=1, le=1_000_000)
    side: Literal["head", "base"] = "head"


class Decision(_Strict):
    """What an analyst thinks of one finding made by the tools."""

    finding_id: str
    severity: Severity
    reason: str
    explanation: str
    suggestion: str = ""


class NewFinding(_Strict):
    """A problem the tools did not report. Code must confirm it before it counts."""

    category: NewCategory
    path: str = Field(max_length=300)
    line: int = Field(default=1, ge=1, le=1_000_000)
    subject: str = Field(max_length=200)  # name of the function, package or call
    explanation: str
    suggestion: str = ""


class AnalystAnswer(_Strict):
    """Final answer of one investigation."""

    decisions: list[Decision] = Field(default_factory=list)
    new_findings: list[NewFinding] = Field(default_factory=list, max_length=MAX_NEW_FINDINGS)


class AnalystStep(_Strict):
    """One turn: either ask for a tool, or finish with an answer."""

    thought: str
    action: Literal["use_tool", "finish"]
    call: ToolCall | None = None
    answer: AnalystAnswer | None = None

    @model_validator(mode="after")
    def _action_matches_content(self) -> AnalystStep:
        if self.action == "use_tool" and self.call is None:
            raise ValueError("action 'use_tool' needs 'call'")
        if self.action == "finish" and self.answer is None:
            raise ValueError("action 'finish' needs 'answer'")
        return self


class AgentTask(_Strict):
    """A question the supervisor gives to one analyst."""

    agent: AgentName
    question: str


class SupervisorPlan(_Strict):
    """The supervisor's plan: at most one task per analyst."""

    reason: str
    tasks: list[AgentTask] = Field(default_factory=list, max_length=3)


class SupervisorReview(_Strict):
    """Review of the analysts' work: accept it, or send one analyst back with a question."""

    reason: str
    send_back: AgentName | None = None
    question: str = ""


class VerdictProposal(_Strict):
    """Verdict proposed by the supervisor; code checks the limits."""

    verdict: Verdict
    reason: str


class StepRecord(BaseModel):
    """One line of the agents' log, shown in the interface."""

    agent: str
    turn: int = 0
    thought: str = ""
    action: str = ""
    result: str = ""


class DecisionRecord(BaseModel):
    """Outcome of one severity decision."""

    finding_id: str
    agent: str
    before: Severity
    proposed: Severity
    after: Severity
    accepted: bool
    why: str


class RemarkRecord(BaseModel):
    """A problem reported by an agent, with the result of the code check."""

    agent: str
    category: str
    path: str
    line: int
    subject: str
    explanation: str
    status: Literal["confirmed", "not_confirmed", "duplicate"]
    detail: str
    finding_id: str | None = None


class VerdictRecord(BaseModel):
    """How the final verdict was reached."""

    default_rules: Verdict
    computed: Verdict
    proposed: Verdict | None = None
    final: Verdict
    accepted: bool = False
    why: str = ""


class AgentLog(BaseModel):
    """Everything the agents did in one review (saved as `agents.json`)."""

    status: Literal["ok", "partial", "failed", "skipped"] = "ok"
    plan: list[AgentTask] = Field(default_factory=list)
    plan_reason: str = ""
    steps: list[StepRecord] = Field(default_factory=list)
    decisions: list[DecisionRecord] = Field(default_factory=list)
    remarks: list[RemarkRecord] = Field(default_factory=list)
    verdict: VerdictRecord | None = None
    problems: list[str] = Field(default_factory=list)
    llm_calls: int = 0
    code_chars_sent: int = 0
