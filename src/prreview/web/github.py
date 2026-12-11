"""Read-only GitHub PR preview and optional blobless fetch helper (never posts to GitHub)."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

from prreview.config import Settings
from prreview.web.security import WebValidationError, safe_join_under, validate_git_sha

_GITHUB_PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?$")


def parse_github_pr_url(url: str) -> tuple[str, str, int]:
    """Parse and strictly validate a public GitHub pull request URL."""
    match = _GITHUB_PR_URL_RE.fullmatch(url.strip())
    if not match:
        raise WebValidationError(
            "Invalid GitHub PR URL: expected https://github.com/<owner>/<repo>/pull/<number>",
            status_code=400,
        )
    owner, repo, num_str = match.group(1), match.group(2), match.group(3)
    if ".." in owner or ".." in repo:
        raise WebValidationError("Invalid GitHub owner or repository name", status_code=400)
    return owner, repo, int(num_str)


def fetch_github_pr_preview(
    url: str,
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch read-only metadata for a GitHub PR (title is returned as untrusted data only)."""
    owner, repo, number = parse_github_pr_url(url)
    api_url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "prreview-local-demo",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"

    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.get(api_url, headers=headers)
    except httpx.HTTPError as exc:
        raise WebValidationError(f"GitHub API request failed: {exc}", status_code=502) from exc

    if resp.status_code == 404:
        raise WebValidationError("GitHub PR not found or private", status_code=404)
    if resp.status_code >= 400:
        raise WebValidationError(f"GitHub API returned HTTP {resp.status_code}", status_code=502)

    data = resp.json()
    if not isinstance(data, dict):
        raise WebValidationError("Unexpected GitHub API payload", status_code=502)

    base_sha = str(((data.get("base") or {}).get("sha")) or "")
    head_sha = str(((data.get("head") or {}).get("sha")) or "")
    return {
        "owner": owner,
        "repo": repo,
        "number": number,
        "title": str(data.get("title") or ""),
        "state": str(data.get("state") or "unknown"),
        "base_sha": base_sha,
        "head_sha": head_sha,
        "changed_files": int(data.get("changed_files") or 0),
        "untrusted_notice": "PR title/metadata is untrusted data only and is never sent to any LLM.",
        "posting_disabled": True,
    }


def _git_net_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
    }


def prepare_github_pr_repo(
    url: str,
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[Path, str, str]:
    """Blobless-clone `<owner>/<repo>` under `<PRREVIEW_WORKDIR>/gh` and fetch `pull/<n>/head`."""
    preview = fetch_github_pr_preview(url, settings, transport=transport)
    owner = str(preview["owner"])
    repo = str(preview["repo"])
    number = int(preview["number"])
    base_sha = validate_git_sha(str(preview["base_sha"]), label="base")
    head_sha = validate_git_sha(str(preview["head_sha"]), label="head")

    gh_root = settings.prreview_workdir.expanduser().resolve() / "gh"
    gh_root.mkdir(parents=True, exist_ok=True)
    repo_dir = safe_join_under(gh_root, f"{owner}__{repo}")
    remote_url = f"https://github.com/{owner}/{repo}.git"

    if not (repo_dir / ".git").exists():
        clone_proc = subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout", remote_url, str(repo_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=_git_net_env(),
        )
        if clone_proc.returncode != 0:
            raise WebValidationError(
                f"git clone failed: {' '.join(clone_proc.stderr.split())[:200]}",
                status_code=502,
            )

    fetch_proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_dir),
            "fetch",
            "origin",
            base_sha,
            f"refs/pull/{number}/head:refs/remotes/origin/pr-{number}",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=_git_net_env(),
    )
    if fetch_proc.returncode != 0:
        raise WebValidationError(
            f"git fetch PR refs failed: {' '.join(fetch_proc.stderr.split())[:200]}",
            status_code=502,
        )
    return repo_dir, base_sha, head_sha
