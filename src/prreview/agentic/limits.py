"""Every bound of agent mode in one place (invariant 5: everything is bounded)."""

from __future__ import annotations

MAX_TURNS = 5  # LLM answers per investigation, the final answer included (course ch. 3: max_turns)
MAX_SEND_BACKS = 1  # the supervisor may ask for one more investigation, once
MAX_LLM_CALLS = 28  # hard stop for a whole review
AGENT_MAX_TOKENS = 200_000  # agents reread their notes at every turn, so they need more than the default
AGENT_TIME_SHARE = 0.7  # part of RUN_TIMEOUT_S the agents may use; the rest is kept for the verdict

MAX_CODE_LINES = 80  # lines shown by one tool call
MAX_LINE_CHARS = 200
MAX_SEARCH_HITS = 20
MAX_LISTED = 25  # modules, users or files listed by one tool call
MAX_CODE_CHARS_PER_REVIEW = 80_000  # source text that may leave the machine during one review
MAX_NOTES_CHARS = 16_000  # memory of one investigation; older notes are shortened first
OLD_NOTE_CHARS = 400

MAX_FINDINGS_PER_AGENT = 8
MAX_NEW_FINDINGS = 3  # per investigation
MAX_REMARKS = 8  # unconfirmed AI remarks kept in the report

REMOTE_CALLS_PER_MINUTE = 14  # stay just under the free-tier limit instead of being refused
REFUSED_WAIT_S = 65.0  # longest pause when every key reached its limit per minute (HTTP 429)
OVERLOADED_WAITS_S = (4.0, 12.0)  # pauses before retries when Gemini is overloaded (HTTP 503)
LOCAL_PROMPT_CHARS = 9_000  # about 3,000 tokens: the local model has a 4,096-token window

THOUGHT_WORDS = 40
REASON_WORDS = 40
QUESTION_WORDS = 60
