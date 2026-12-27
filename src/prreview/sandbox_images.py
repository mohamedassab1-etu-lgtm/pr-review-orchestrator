"""Delete the sandbox images left behind by older versions of the code.

Design note: `ensure_image` (frozen, `sandbox.py`) builds a new image each time `src/` changes and tags it
twice, `latest` and a 12-character hash of the code. Only `latest` is ever used, but the hash tag kept every
old image alive. This module removes them from the outside, after a command that used Docker.
It is careful by construction: only images with our own label, only hash tags or untagged leftovers, never
`--force` (Docker then refuses to delete an image that a container still uses), and it never raises.
"""

from __future__ import annotations

import logging
import re
import subprocess

from prreview.config import Settings
from prreview.sandbox import SANDBOX_LABEL, _minimal_docker_env

logger = logging.getLogger(__name__)

_HASH_TAG = re.compile(r"[0-9a-f]{12}")
_TIMEOUT_S = 60


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        env=_minimal_docker_env(),
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        shell=False,
        check=False,
    )


def _is_old(repository: str, tag: str, sandbox_repository: str) -> bool:
    if repository == "<none>":
        return True  # our label, but no name left: replaced by a newer build
    return repository == sandbox_repository and _HASH_TAG.fullmatch(tag) is not None


def remove_old_images(settings: Settings) -> list[str]:
    """Remove old sandbox images and return their names. The image in use (`SANDBOX_IMAGE`) is kept."""
    current = settings.sandbox_image
    sandbox_repository = current.rsplit(":", 1)[0]
    removed: list[str] = []
    try:
        if _docker("image", "inspect", current).returncode != 0:
            return []  # no current image: keep what is there
        listing = _docker(
            "images",
            "--filter",
            f"label={SANDBOX_LABEL}",
            "--format",
            "{{.Repository}}\t{{.Tag}}\t{{.ID}}",
        )
        for line in listing.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) != 3 or not _is_old(parts[0], parts[1], sandbox_repository):
                continue
            name = parts[2] if parts[0] == "<none>" else f"{parts[0]}:{parts[1]}"
            if name == current:
                continue
            if _docker("image", "rm", name).returncode == 0:
                removed.append(name)
            else:
                logger.info("Old sandbox image %s is still used by a container, kept", name)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Old sandbox images were not cleaned: %s", type(exc).__name__)
    if removed:
        logger.info("Removed %d old sandbox image tag(s)", len(removed))
    return sorted(removed)
