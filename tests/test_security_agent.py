"""Unit tests for the deterministic Security Reviewer (Phase 3a-2)."""

from __future__ import annotations

import json
import logging
import os
import stat
from pathlib import Path

import pytest

from prreview.agents.security import agent as sec_agent_mod
from prreview.agents.security.agent import MAX_SECURITY_FINDINGS, analyze_security
from prreview.agents.security.semgrep_runner import (
    SastMatch,
    diff_sast_matches,
    find_semgrep_binary,
    normalize_result_path,
    rules_dir,
)
from prreview.schemas import ChangedFile, PRContext


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_pr(base_dir: Path, head_dir: Path, file_details: list[ChangedFile]) -> PRContext:
    return PRContext(
        repo="local/sec-test",
        base_sha="0" * 40,
        head_sha="1" * 40,
        base_dir=str(base_dir),
        head_dir=str(head_dir),
        changed_files=[fd.path for fd in file_details],
        languages={"python": len(file_details)},
        file_details=file_details,
    )


def _runtime_aws_key() -> str:
    return "AKIA" + "IOSFODNN7EXAMPLE"


def _runtime_priv_header() -> str:
    return "-----BEGIN RSA " + "PRIVATE KEY-----"


def _runtime_high_entropy_secret() -> str:
    return "sk_live_" + "9X7kQ2mZ8pL4vR6tW1nB"


def test_rules_dir_prefers_app_rules_then_project_root(tmp_path: Path) -> None:
    fake_app_rules = tmp_path / "app" / "rules"
    fake_root = tmp_path / "repo"
    (fake_root / "rules").mkdir(parents=True)

    # Fallback when /app/rules does not exist
    assert rules_dir(app_rules_dir=fake_app_rules, project_root=fake_root) == fake_root / "rules"

    # Prefers /app/rules once directory exists
    fake_app_rules.mkdir(parents=True)
    assert rules_dir(app_rules_dir=fake_app_rules, project_root=fake_root) == fake_app_rules


def test_fingerprint_diff_moved_duplicated_and_renamed() -> None:
    m_base = SastMatch(
        rule_id="py-weak-hash",
        canonical_path="src/old.py",
        tree_rel_path="src/old.py",
        start_line=5,
        end_line=5,
        severity="medium",
        confidence=0.75,
        cwe="CWE-327",
        message="weak hash",
        normalized_snippet="h = hashlib.md5(data)",
        snippet_sha256="abc",
    )
    # Same snippet moved to line 40 under renamed canonical path -> NOT new
    m_head_moved = SastMatch(
        rule_id="py-weak-hash",
        canonical_path="src/old.py",
        tree_rel_path="src/new.py",
        start_line=40,
        end_line=40,
        severity="medium",
        confidence=0.75,
        cwe="CWE-327",
        message="weak hash",
        normalized_snippet="h = hashlib.md5(data)",
        snippet_sha256="abc",
    )
    assert diff_sast_matches([m_base], [m_head_moved]) == []

    # Duplicated copy at line 55 -> 1 existing consumed, 1 new reported
    m_head_dup = SastMatch(
        rule_id="py-weak-hash",
        canonical_path="src/old.py",
        tree_rel_path="src/new.py",
        start_line=55,
        end_line=55,
        severity="medium",
        confidence=0.75,
        cwe="CWE-327",
        message="weak hash",
        normalized_snippet="h = hashlib.md5(data)",
        snippet_sha256="abc",
    )
    diffed = diff_sast_matches([m_base], [m_head_moved, m_head_dup])
    assert len(diffed) == 1
    assert diffed[0].start_line == 55
    assert normalize_result_path("././src/new.py") == "src/new.py"
    assert normalize_result_path("./.hidden.py") == ".hidden.py"


def test_vendored_rules_single_batch_positive_and_negative(tmp_path: Path) -> None:
    semgrep_bin = find_semgrep_binary()
    if semgrep_bin is None:
        pytest.skip("semgrep binary not installed next to sys.executable")

    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()

    snippets: dict[str, str] = {
        "pos_sql.py": (
            "def f1(cursor, username):\n"
            "    cursor.execute('SELECT * FROM users WHERE name = ' + username)\n"
            "def f2(dsn, username):\n"
            '    query = "SELECT id FROM users WHERE name = \'" + username + "\'"\n'
            "    return execute_query(dsn, query)\n"
            "def f3(cursor, username):\n"
            "    cursor.execute(f'DELETE FROM users WHERE id = {username}')\n"
            "def f4(cursor, username):\n"
            "    cursor.execute('SELECT * FROM u WHERE x = {}'.format(username))\n"
            "def f5(cursor, username):\n"
            "    cursor.execute('SELECT * FROM u WHERE x = %s' % username)\n"
        ),
        "neg_sql.py": (
            "def n1(cursor, username):\n"
            "    cursor.execute('SELECT * FROM users WHERE name = %s', (username,))\n"
            "def n2(dsn, order_id, total):\n"
            "    sql = 'INSERT INTO orders (id, total) VALUES (%s, %s)'\n"
            "    return execute_query(dsn, sql, (order_id, total))\n"
            "def n3():\n"
            "    q = 'SELECT a ' + 'FROM users'\n"
            "    return q\n"
            "def n4(user_input):\n"
            "    msg = 'SELECT * FROM log WHERE name = ' + user_input\n"
            "    return len(msg)\n"
        ),
        "pos_subprocess.py": "import subprocess\ndef run(c):\n    return subprocess.run(c, shell=True)\n",
        "neg_subprocess.py": (
            "import subprocess\ndef run(c):\n    return subprocess.run(['echo', c], check=True)\n"
        ),
        "pos_os_system.py": "import os\ndef run(c):\n    return os.system('ls ' + c)\n",
        "neg_os_system.py": "import os\ndef run():\n    return os.system('ls -la')\n",
        "pos_yaml.py": "import yaml\ndef load(s):\n    return yaml.load(s)\n",
        "neg_yaml.py": "import yaml\ndef load(s):\n    return yaml.load(s, Loader=yaml.SafeLoader)\n",
        "pos_pickle.py": "import pickle\ndef load(b):\n    return pickle.loads(b)\n",
        "neg_pickle.py": "import json\ndef load(s):\n    return json.loads(s)\n",
        "pos_eval_exec.py": "def f(code):\n    return eval(code)\n",
        "neg_eval_exec.py": "def f():\n    return eval('1 + 2')\n",
        "pos_weak_hash.py": "import hashlib\ndef h(x):\n    return hashlib.md5(x).hexdigest()\n",
        "neg_weak_hash.py": (
            "import hashlib\n"
            "def h1(x):\n    return hashlib.sha256(x).hexdigest()\n"
            "def h2(x):\n    return hashlib.md5(x, usedforsecurity=False).hexdigest()\n"
        ),
        "pos_requests.py": "import requests\ndef get(u):\n    return requests.get(u, verify=False)\n",
        "neg_requests.py": "import requests\ndef get(u):\n    return requests.get(u)\n",
    }

    details: list[ChangedFile] = []
    for fname, content in sorted(snippets.items()):
        _write(head / fname, content)
        details.append(ChangedFile(path=fname, status="A", category="source", changed_ranges=[]))

    report = analyze_security(_make_pr(base, head, details))
    assert report.status == "ok", report.errors
    assert report.metrics["rules_loaded"] >= 8.0
    assert report.metrics["semgrep_available"] == 1.0

    by_file: dict[str, list[str]] = {}
    for f in report.findings:
        by_file.setdefault(f.location.path, []).append(f.evidence[0].data["rule_id"])

    # Every positive file triggers its rule; SQL has 5 distinct injection forms.
    assert len(by_file.get("pos_sql.py", [])) == 5
    for pos_name in (
        "pos_subprocess.py",
        "pos_os_system.py",
        "pos_yaml.py",
        "pos_pickle.py",
        "pos_eval_exec.py",
        "pos_weak_hash.py",
        "pos_requests.py",
    ):
        assert len(by_file.get(pos_name, [])) >= 1, f"Expected match in {pos_name}"

    for neg_name in (
        "neg_sql.py",
        "neg_subprocess.py",
        "neg_os_system.py",
        "neg_yaml.py",
        "neg_pickle.py",
        "neg_eval_exec.py",
        "neg_weak_hash.py",
        "neg_requests.py",
    ):
        assert neg_name not in by_file, f"Unexpected match in {neg_name}: {by_file.get(neg_name)}"

    # Raw snippet text must never be stored in SAST evidence.
    serialized = report.model_dump_json()
    assert "SELECT * FROM users WHERE name" not in serialized


def test_secrets_patterns_placeholders_rename_redaction_and_logging(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"

    aws_val = _runtime_aws_key()
    priv_val = _runtime_priv_header()
    secret_val = _runtime_high_entropy_secret()
    existing_val = "existing_token_" + "M7pQ2rX9vL4nK8zT3w"

    _write(
        base / "src/old_cfg.py",
        f'EXISTING_SECRET = "{existing_val}"\n',
    )
    _write(
        head / "src/new_cfg.py",
        "\n".join(
            [
                # Same secret re-indented after rename -> NOT new
                f'    EXISTING_SECRET = "{existing_val}"',
                # Real new secrets -> MUST be flagged
                f'AWS_ACCESS_KEY_ID = "{aws_val}"',
                f'KEY_HDR = "{priv_val}"',
                f'API_SECRET = "{secret_val}"',
                # Placeholders & env lookups -> MUST NOT be flagged
                'DEV_PASS = "changeme_super_secret_12345"',
                'PLACEHOLDER = "your_api_key_here_123456"',
                'TEMPLATED = "${API_KEY}_padding_123456"',
                'FROM_ENV = os.environ["SUPER_SECRET_TOKEN_NAME"]',
                'FROM_GETENV = os.getenv("ANOTHER_SECRET_TOKEN_NAME")',
                'LOW_ENTROPY = "aaaaaaaaaaaaaaaaaaaaaaaa"',
                'SECRET_KEY = "zzzzzzzzzzzzzzzzzzzzzzzz"',
            ]
        )
        + "\n",
    )

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/new_cfg.py",
                old_path="src/old_cfg.py",
                status="R",
                category="source",
                changed_ranges=[],
            )
        ],
    )
    missing_bin = tmp_path / "no_semgrep"
    with caplog.at_level(logging.DEBUG):
        report = analyze_security(pr, semgrep_bin=missing_bin)

    # Missing semgrep => partial status + secrets scan still runs
    assert report.status == "partial"
    assert report.metrics["semgrep_available"] == 0.0
    assert report.metrics["new_secrets"] == 3.0

    patterns = sorted(f.evidence[0].data["pattern"] for f in report.findings)
    assert patterns == ["aws_access_key", "generic_secret", "private_key_header"]
    for finding in report.findings:
        assert finding.category == "SEC_secret"
        assert finding.severity == "high"
        assert finding.evidence[0].data["redacted"].endswith("****")

    captured = capsys.readouterr()
    dumped = report.model_dump_json()
    for forbidden in (aws_val, priv_val, secret_val, existing_val):
        assert forbidden not in dumped
        assert forbidden not in caplog.text
        assert forbidden not in captured.out
        assert forbidden not in captured.err


def test_semgrep_timeout_kills_process_group_and_marks_partial(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _write(base / "a.py", "x = 1\n")
    _write(head / "a.py", "x = 2\n")

    fake_semgrep = tmp_path / "fake_semgrep"
    pid_file = tmp_path / "child.pid"
    fake_semgrep.write_text(
        f"#!/bin/sh\nsleep 30 &\necho $! > {pid_file}\nwait\n",
        encoding="utf-8",
    )
    fake_semgrep.chmod(fake_semgrep.stat().st_mode | stat.S_IEXEC)

    pr = _make_pr(
        base,
        head,
        [ChangedFile(path="a.py", status="M", category="source", changed_ranges=[(1, 1)])],
    )
    report = analyze_security(pr, timeout_s=1, semgrep_bin=fake_semgrep)
    assert report.status == "partial"
    assert any("timed out" in err.lower() for err in report.errors)
    if pid_file.exists():
        child_pid = int(pid_file.read_text(encoding="utf-8").strip())
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_semgrep_skipped_paths_errors_and_flag_injection(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()
    _write(head / "--config=evil.py", "import os\ndef f(x):\n    os.system(x)\n")

    args_log = tmp_path / "args.txt"
    fake_semgrep = tmp_path / "semgrep"
    fake_payload = {
        "results": [
            {
                "check_id": "rules.py-os-system-nonliteral",
                "path": "./--config=evil.py",
                "start": {"line": 3},
                "end": {"line": 3},
                "extra": {
                    "severity": "ERROR",
                    "message": "os.system non-literal",
                    "lines": "requires login",
                    "metadata": {"cwe": "CWE-78", "confidence": 0.85},
                },
            }
        ],
        "errors": [{"message": "Partial parse warning"}],
        "paths": {"skipped": [{"path": "./ignored.py", "reason": "size_limit"}]},
    }
    fake_semgrep.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(args_log)!r}, 'w').write('\\n'.join(sys.argv[1:]))\n"
        f"print({json.dumps(json.dumps(fake_payload))})\n",
        encoding="utf-8",
    )
    fake_semgrep.chmod(fake_semgrep.stat().st_mode | stat.S_IEXEC)

    pr = _make_pr(
        base,
        head,
        [ChangedFile(path="--config=evil.py", status="A", category="source", changed_ranges=[(1, 3)])],
    )
    report = analyze_security(pr, semgrep_bin=fake_semgrep)
    recorded_args = args_log.read_text(encoding="utf-8").splitlines()
    assert "--no-git-ignore" in recorded_args
    assert "./--config=evil.py" in recorded_args
    assert "--config=evil.py" not in recorded_args
    assert report.status == "partial"
    assert report.metrics["semgrep_skipped"] == 1.0
    assert report.findings[0].location.path == "--config=evil.py"
    # Verify real file line was hashed, never placeholder "requires login"
    assert "requires login" not in report.model_dump_json()


def test_security_cap_and_determinism(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()
    lines = [f'KEY_{idx} = "{_runtime_aws_key()}"' for idx in range(35)]
    _write(head / "keys.py", "\n".join(lines) + "\n")

    pr = _make_pr(
        base,
        head,
        [ChangedFile(path="keys.py", status="A", category="source", changed_ranges=[(1, 35)])],
    )
    monkeypatch.setattr(sec_agent_mod, "MAX_SECURITY_FINDINGS", 30)
    rep1 = analyze_security(pr, semgrep_bin=tmp_path / "missing")
    rep2 = analyze_security(pr, semgrep_bin=tmp_path / "missing")
    assert len(rep1.findings) == MAX_SECURITY_FINDINGS
    assert rep1.metrics["truncated"] == 1.0
    assert rep1.model_dump_json() == rep2.model_dump_json()
