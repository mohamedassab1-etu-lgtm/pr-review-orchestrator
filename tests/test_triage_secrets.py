"""The code window sent by the triage step of the default rules must not contain a recognisable secret."""

from __future__ import annotations

from pathlib import Path

from prreview.llm_steps.triage import _build_triage_user_prompt
from prreview.schemas import Evidence, Finding, Location, PRContext

_RANDOM = "q7Zr2Xb9Lm4Kp8Wd3Vt6Ny1Hc5Js0GfQe7Ra2TbU"  # invented, the size of an AWS secret key


def test_triage_window_hides_secrets_and_keeps_the_code(tmp_path: Path) -> None:
    head = tmp_path / "head"
    head.mkdir()
    (head / "app.py").write_text(
        f'AWS_SECRET_ACCESS_KEY = "{_RANDOM}"\n'
        f'DSN = "postgres://bob:{_RANDOM[:14]}@db/orders"\n'
        'query = "SELECT * FROM users WHERE name = " + name\n',
        encoding="utf-8",
    )
    pr = PRContext(
        repo="local/x",
        base_sha="0" * 40,
        head_sha="1" * 40,
        base_dir=str(tmp_path),
        head_dir=str(head),
        changed_files=["app.py"],
        languages={"python": 1},
    )
    finding = Finding(
        id="SEC_sast:cafebabe12345678",
        agent="security",
        category="SEC_sast",
        title="py-sql-injection",
        severity="high",
        confidence=0.85,
        location=Location(path="app.py", start_line=3, end_line=3),
        evidence=[Evidence(tool="semgrep", kind="rule_match", data={"rule_id": "py-sql-injection"})],
    )

    prompt = _build_triage_user_prompt(finding, pr)

    assert _RANDOM[:8] not in prompt
    assert "AWS_SECRET_ACCESS_KEY" in prompt and "SELECT * FROM users" in prompt
