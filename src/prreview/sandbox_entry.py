"""In-container entrypoint (`python -m prreview.sandbox_entry <agent>`) and agent registry."""

from __future__ import annotations

import importlib
import logging
import os
import signal
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from prreview.agents.debt.agent import analyze_debt
from prreview.agents.dependency.agent import analyze_dependencies
from prreview.agents.security.agent import analyze_security
from prreview.sandbox import SelftestReport, parse_env_sensitive_keys
from prreview.schemas import AgentReport, PRContext

logger = logging.getLogger(__name__)

AgentHandler = Callable[[PRContext, Path | None], AgentReport]

# Real analyser handlers are registered here (`dependency` in Phase 2; `debt`/`security` in Phase 3).
AGENT_REGISTRY: dict[str, AgentHandler] = {
    "dependency": analyze_dependencies,
    "debt": analyze_debt,
    "security": analyze_security,
}

_REQUIRED_SANDBOX_IMPORTS = (
    "tree_sitter",
    "tree_sitter_python",
    "networkx",
    "lizard",
    "radon",
    "yaml",
    "pydantic",
)


def _install_self_destruct_alarm() -> None:
    if not hasattr(signal, "SIGALRM"):
        return
    raw_timeout = os.environ.get("SANDBOX_TIMEOUT_S", "180")
    try:
        timeout_s = max(1, int(raw_timeout))
    except ValueError:
        timeout_s = 180

    def _on_alarm(_signum: int, _frame: object) -> None:
        sys.stderr.write(f"Sandbox self-destruct alarm triggered after {timeout_s}s\n")
        sys.stderr.flush()
        os._exit(124)

    signal.signal(signal.SIGALRM, _on_alarm)
    signal.alarm(timeout_s)


def _check_dir_readable(path_str: str) -> bool:
    try:
        os.listdir(path_str)
        return True
    except PermissionError as exc:
        logger.error("Cannot list %s as uid %s (check host permissions a+rX): %s", path_str, os.getuid(), exc)
        return False
    except OSError as exc:
        logger.error("Cannot list %s: %s", path_str, exc)
        return False


def _check_write_blocked(dir_path: Path, probe_name: str = ".sandbox_write_probe") -> bool:
    probe = dir_path / probe_name
    try:
        probe.write_text("probe", encoding="utf-8")
    except OSError:
        return True
    else:
        try:
            probe.unlink()
        except OSError:
            pass
        return False


def _check_network_blocked() -> bool:
    try:
        with socket.create_connection(("1.1.1.1", 80), timeout=1.0):
            return False
    except OSError:
        return True


def _check_imports_ok() -> bool:
    for mod_name in _REQUIRED_SANDBOX_IMPORTS:
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            logger.error("Failed importing %s: %s", mod_name, exc)
            return False
    return True


def _check_semgrep_ok() -> bool:
    try:
        proc = subprocess.run(
            ["semgrep", "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            logger.error("semgrep --version failed (exit %s): %s", proc.returncode, proc.stderr.strip())
            return False
        return True
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.error("semgrep --version error: %s", exc)
        return False


def run_selftest_handler(pr: PRContext) -> SelftestReport:
    """Verify container isolation properties without modifying repository files."""
    checks = {
        "uid_10001": os.getuid() == 10001,
        "work_base_readable": _check_dir_readable(pr.base_dir),
        "work_head_readable": _check_dir_readable(pr.head_dir),
        "work_head_read_only": _check_write_blocked(Path(pr.head_dir)),
        "root_read_only": _check_write_blocked(Path("/")),
        "network_blocked": _check_network_blocked(),
        "env_clean": len(parse_env_sensitive_keys(os.environ)) == 0,
        "imports_ok": _check_imports_ok(),
        "semgrep_ok": _check_semgrep_ok(),
    }
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return SelftestReport(checks=checks, python_version=py_ver, passed=all(checks.values()))


def main(argv: list[str] | None = None) -> int:
    """Read `PRContext` JSON from stdin, run requested entry, write JSON to stdout."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )
    _install_self_destruct_alarm()

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write("Usage: python -m prreview.sandbox_entry <agent|selftest>\n")
        return 2

    entry_name = args[0]
    raw_stdin = sys.stdin.read()
    pr = PRContext.model_validate_json(raw_stdin)

    if entry_name == "selftest":
        report = run_selftest_handler(pr)
        sys.stdout.write(report.model_dump_json() + "\n")
        sys.stdout.flush()
        return 0

    if entry_name not in AGENT_REGISTRY:
        sys.stderr.write(f"Unknown sandbox agent: {entry_name!r}\n")
        return 2

    config_file = Path("/work/architecture.yaml")
    config_arg = config_file if config_file.is_file() else None
    agent_report = AGENT_REGISTRY[entry_name](pr, config_arg)
    sys.stdout.write(agent_report.model_dump_json() + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
