"""Security guards, validation helpers, and secret redaction for the local web UI."""

from __future__ import annotations

import hmac
import ipaddress
import os
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from prreview.config import Settings
from prreview.llm_steps.sanitize import redact_secrets
from prreview.nodes.ingest import IngestError, _verify_git_repo, validate_sha

MAX_REQUEST_BODY_BYTES = 64 * 1024
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

CSP_HEADER_VALUE = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'"
)

_RUN_ID_RE = re.compile(r"^[0-9a-f]{12,32}$")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SECRET_ENV_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)", re.IGNORECASE)
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class WebValidationError(Exception):
    """Raised when an HTTP input violates path, host, SHA, or root constraints."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class WebSecurityConfig:
    """Security policy for one web server launch (never exposed to child processes)."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    unsafe_bind: bool = False
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    allowed_roots: tuple[Path, ...] = ()
    max_body_bytes: int = MAX_REQUEST_BODY_BYTES

    def allowed_hosts(self) -> frozenset[str]:
        """Exact `Host` header values allowed (mitigates DNS rebinding)."""
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}
        normalized = self.host.strip().lower()
        if self.unsafe_bind and normalized:
            if ":" in normalized and not normalized.startswith("["):
                hosts.add(f"[{normalized}]:{self.port}")
            else:
                hosts.add(f"{normalized}:{self.port}")
        return frozenset(hosts)

    def allowed_origins(self) -> frozenset[str]:
        """Exact `Origin` header values allowed for mutating requests (CSRF guard)."""
        origins = {
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            f"http://[::1]:{self.port}",
        }
        normalized = self.host.strip().lower()
        if self.unsafe_bind and normalized:
            origins.add(f"http://{normalized}:{self.port}")
        return frozenset(origins)


def is_loopback_host(host: str) -> bool:
    """Return True only when `host` resolves lexically to a local loopback address."""
    cleaned = host.strip().lower().strip("[]")
    if cleaned in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def validate_bind_host(host: str, *, unsafe_bind: bool = False) -> str:
    """Refuse non-loopback bind addresses unless `--unsafe-bind` is explicitly set."""
    cleaned = host.strip()
    if not cleaned:
        raise WebValidationError("Bind host must not be empty", status_code=400)
    if not unsafe_bind and not is_loopback_host(cleaned):
        raise WebValidationError(
            f"Refusing non-loopback bind host {cleaned!r} without --unsafe-bind",
            status_code=400,
        )
    return cleaned


def verify_token(provided: str | None, expected: str) -> bool:
    """Constant-time comparison for the per-launch `X-Prreview-Token` header."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def is_allowed_host_header(host_header: str | None, allowed_hosts: frozenset[str]) -> bool:
    """Check `Host` header against exact `host:port` loopback allowlist."""
    if not host_header:
        return False
    return host_header.strip().lower() in allowed_hosts


def is_allowed_origin_header(
    method: str,
    origin_header: str | None,
    allowed_origins: frozenset[str],
) -> bool:
    """Reject foreign or `'null'` `Origin` headers on state-changing HTTP methods."""
    if method.upper() not in _UNSAFE_METHODS:
        return True
    if origin_header is None:
        return True
    normalized = origin_header.strip().rstrip("/").lower()
    if not normalized or normalized == "null":
        return False
    return normalized in allowed_origins


def validate_run_id(run_id: str) -> str:
    """Validate that `run_id` is strictly lowercase hex (prevents traversal/escape)."""
    if not _RUN_ID_RE.fullmatch(run_id):
        raise WebValidationError("Invalid run id format", status_code=400)
    return run_id


def validate_safe_name(name: str, *, label: str = "name") -> str:
    """Validate a single path-segment identifier (replay name, eval run id)."""
    if not _SAFE_NAME_RE.fullmatch(name) or ".." in name:
        raise WebValidationError(f"Invalid {label}", status_code=400)
    return name


def safe_join_under(base_dir: Path, rel_path: str) -> Path:
    """Join `rel_path` strictly under `base_dir` and reject escapes or escaping symlinks."""
    if not rel_path or "\x00" in rel_path:
        raise WebValidationError("Empty or invalid relative path", status_code=400)
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise WebValidationError("Path traversal rejected", status_code=400)
    root_resolved = base_dir.resolve()
    target = (base_dir / candidate).resolve()
    if not target.is_relative_to(root_resolved):
        raise WebValidationError("Path escapes allowed base directory", status_code=400)
    return target


def compute_allowed_roots(
    settings: Settings,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
) -> tuple[Path, ...]:
    """Compute deduplicated allowed root directories for local git review requests."""
    raw_roots = [
        repo_root / "data" / "repos",
        settings.prreview_workdir.expanduser(),
        settings.prreview_workdir.expanduser() / "demo" / "toy",
        *[Path(p).expanduser() for p in extra_roots],
    ]
    seen: list[Path] = []
    for root in raw_roots:
        resolved = root.resolve()
        if resolved not in seen:
            seen.append(resolved)
    return tuple(seen)


def validate_repo_path(
    raw_repo: str,
    allowed_roots: Sequence[Path],
    *,
    timeout_s: int = 30,
) -> Path:
    """Validate that `raw_repo` exists, lives under an allowed root, and is a git repository."""
    if not raw_repo or not raw_repo.strip() or "\x00" in raw_repo:
        raise WebValidationError("Repository path must not be empty", status_code=400)
    try:
        resolved = Path(raw_repo).expanduser().resolve(strict=True)
    except OSError as exc:
        raise WebValidationError(f"Repository path does not exist: {exc}", status_code=400) from exc

    if not resolved.is_dir():
        raise WebValidationError("Repository path is not a directory", status_code=400)
    if not any(resolved.is_relative_to(root.resolve()) for root in allowed_roots):
        raise WebValidationError(
            "Repository path is outside allowed roots (pass --allow-root to permit)",
            status_code=403,
        )
    try:
        return _verify_git_repo(resolved, timeout_s)
    except IngestError as exc:
        raise WebValidationError(str(exc), status_code=400) from exc


def validate_git_sha(sha: str, *, label: str = "sha") -> str:
    """Validate a base/head SHA using `prreview.nodes.ingest.validate_sha`."""
    try:
        return validate_sha(sha.strip())
    except IngestError as exc:
        raise WebValidationError(f"Invalid {label}: {exc}", status_code=400) from exc


def validate_config_path(
    raw_config: str | None,
    *,
    repo_root: Path,
    allowed_roots: Sequence[Path],
) -> Path | None:
    """Validate an optional architecture YAML path under project arch dir or allowed roots."""
    if raw_config is None or not raw_config.strip():
        return None
    if "\x00" in raw_config:
        raise WebValidationError("Invalid config path", status_code=400)
    raw_path = Path(raw_config).expanduser()
    candidate = raw_path if raw_path.is_absolute() else (repo_root / raw_path)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise WebValidationError(f"Config path does not exist: {exc}", status_code=400) from exc
    if not resolved.is_file() or resolved.suffix.lower() not in {".yaml", ".yml"}:
        raise WebValidationError("Config path must be an existing .yaml/.yml file", status_code=400)

    permitted = [
        (repo_root / "eval" / "datasets" / "arch").resolve(),
        *[r.resolve() for r in allowed_roots],
    ]
    if not any(resolved.is_relative_to(base) for base in permitted):
        raise WebValidationError("Config path is outside permitted directories", status_code=403)
    return resolved


def collect_runtime_secrets(settings: Settings) -> list[str]:
    """Gather non-empty secret strings from `settings` and environment for output scrubbing."""
    secrets_list: list[str] = []
    if settings.github_token:
        secrets_list.append(settings.github_token)
    if settings.gemini_api_key:
        secrets_list.append(settings.gemini_api_key)
    for key, val in os.environ.items():
        if val and len(val) >= 6 and _SECRET_ENV_RE.search(key):
            secrets_list.append(val)
    return secrets_list


def scrub_sensitive_text(text: str, settings: Settings) -> str:
    """Redact regex-matched secrets and any loaded secret environment values."""
    cleaned = redact_secrets(text)
    for secret_val in collect_runtime_secrets(settings):
        if secret_val in cleaned:
            cleaned = cleaned.replace(secret_val, "[REDACTED]")
    return cleaned


def build_child_env() -> dict[str, str]:
    """Return a copy of the host environment stripped of any web UI token variables."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("PRREVIEW_UI_TOKEN")}


def make_security_headers(*, is_api: bool) -> dict[str, str]:
    """Return mandatory defensive HTTP response headers."""
    headers = {
        "Content-Security-Policy": CSP_HEADER_VALUE,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }
    if is_api:
        headers["Cache-Control"] = "no-store"
    return headers
