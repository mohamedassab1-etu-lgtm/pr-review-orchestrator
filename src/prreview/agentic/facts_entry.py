"""Runs `compute_facts` inside the analyser container (or in-process when SANDBOX_MODE=none)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from prreview.agentic.facts import RepoFacts, compute_facts
from prreview.config import Settings
from prreview.sandbox import _run_container, _run_popen_capped
from prreview.schemas import PRContext

logger = logging.getLogger(__name__)

_DEFAULT_ENTRY = ["prreview.sandbox_entry", "facts"]
_FACTS_ENTRY = ["prreview.agentic.facts_entry"]


def _run_facts_command(cmd: list[str], **kwargs: Any) -> tuple[int, bytes, bytes]:
    # Design note: same hardened `docker run` command as the analysers (no network, read-only, non-root).
    # Only the Python module started inside changes, because the default entry point is frozen.
    if cmd[-2:] != _DEFAULT_ENTRY:
        raise RuntimeError("unexpected sandbox command")
    return _run_popen_capped([*cmd[:-2], *_FACTS_ENTRY], **kwargs)


def collect_facts(pr: PRContext, config_path: Path | None, settings: Settings) -> RepoFacts:
    """Compute the facts with the same isolation as the analysers."""
    if settings.sandbox_mode == "none":
        logger.warning("Computing agent facts WITHOUT Docker sandbox (SANDBOX_MODE=none)")
        return compute_facts(pr, config_path)
    return _run_container(
        "facts",
        pr,
        RepoFacts,
        config_path=config_path,
        settings=settings,
        popen_runner_fn=_run_facts_command,
    )


def main() -> int:
    """Container side: PRContext JSON on stdin, RepoFacts JSON on stdout."""
    from prreview.sandbox_entry import _install_self_destruct_alarm, _parse_stdin_input, _read_bounded_stdin

    logging.basicConfig(level=logging.INFO, stream=sys.stderr, force=True)
    _install_self_destruct_alarm()
    try:
        pr, _payload = _parse_stdin_input(_read_bounded_stdin())
    except ValueError as exc:  # pydantic's ValidationError is a ValueError
        sys.stderr.write(f"Invalid sandbox input: {exc}\n")
        return 2
    config = Path("/work/architecture.yaml")
    sys.stdout.write(compute_facts(pr, config if config.is_file() else None).model_dump_json() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
