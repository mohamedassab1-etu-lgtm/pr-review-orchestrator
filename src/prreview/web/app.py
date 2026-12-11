"""FastAPI application factory and defensive middleware for `prreview serve` (Phase 7a)."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from prreview.config import Settings, load_settings
from prreview.web.evaldata import (
    list_eval_runs,
    load_about_payload,
    load_eval_final,
    load_eval_manifest,
    load_eval_run_detail,
    load_eval_stress,
    load_eval_summary,
)
from prreview.web.github import fetch_github_pr_preview
from prreview.web.replays import list_replays, load_replay
from prreview.web.runs import CreateRunRequest, RunConflictError, RunManager
from prreview.web.scenarios import list_scenarios
from prreview.web.security import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    WebSecurityConfig,
    WebValidationError,
    compute_allowed_roots,
    is_allowed_host_header,
    is_allowed_origin_header,
    make_security_headers,
    safe_join_under,
    validate_bind_host,
    verify_token,
)
from prreview.web.status import get_system_status

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

ASGIApp = Callable[
    [dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]],
    Awaitable[None],
]


class GitHubPreviewRequest(BaseModel):
    """Validated `POST /api/github/preview` payload."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=15, max_length=500)


class _BodyTooLargeError(Exception):
    """Raised internally when a streamed request body exceeds `max_body_bytes`."""


async def _send_json_error(
    send: Callable[[dict[str, Any]], Awaitable[None]],
    *,
    status_code: int,
    detail: str,
    is_api: bool,
) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    raw_headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    for k, v in make_security_headers(is_api=is_api).items():
        raw_headers.append((k.lower().encode("ascii"), v.encode("ascii")))
    await send({"type": "http.response.start", "status": status_code, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


class _SecurityGuardMiddleware:
    """Pure ASGI middleware enforcing Host, Origin, body cap, and security headers without buffering SSE."""

    def __init__(self, app: Any, security: WebSecurityConfig) -> None:
        self.app = app
        self.security = security
        self._allowed_hosts = security.allowed_hosts()
        self._allowed_origins = security.allowed_origins()

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "/")
        is_api = path == "/api" or path.startswith("/api/")
        headers_map: dict[str, str] = {}
        for raw_k, raw_v in scope.get("headers") or []:
            headers_map[raw_k.decode("latin-1").lower()] = raw_v.decode("latin-1")

        if not is_allowed_host_header(headers_map.get("host"), self._allowed_hosts):
            await _send_json_error(send, status_code=403, detail="Invalid Host header", is_api=is_api)
            return

        method = str(scope.get("method") or "GET").upper()
        if not is_allowed_origin_header(method, headers_map.get("origin"), self._allowed_origins):
            await _send_json_error(send, status_code=403, detail="Forbidden Origin header", is_api=is_api)
            return

        raw_cl = headers_map.get("content-length")
        if raw_cl is not None:
            try:
                content_len = int(raw_cl)
            except ValueError:
                await _send_json_error(send, status_code=400, detail="Invalid Content-Length", is_api=is_api)
                return
            if content_len > self.security.max_body_bytes:
                await _send_json_error(send, status_code=413, detail="Request body too large", is_api=is_api)
                return

        seen_bytes = 0
        max_bytes = self.security.max_body_bytes

        async def capped_receive() -> dict[str, Any]:
            nonlocal seen_bytes
            message = await receive()
            if message.get("type") == "http.request":
                seen_bytes += len(message.get("body") or b"")
                if seen_bytes > max_bytes:
                    raise _BodyTooLargeError()
            return message

        sec_headers = [
            (k.lower().encode("ascii"), v.encode("ascii"))
            for k, v in make_security_headers(is_api=is_api).items()
        ]
        sec_names = {k for k, _ in sec_headers}

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                existing = [(k, v) for (k, v) in (message.get("headers") or []) if k.lower() not in sec_names]
                message = {**message, "headers": existing + sec_headers}
            await send(message)

        try:
            await self.app(scope, capped_receive, send_with_headers)
        except _BodyTooLargeError:
            await _send_json_error(send, status_code=413, detail="Request body too large", is_api=is_api)


def create_app(
    settings: Settings | None = None,
    *,
    security: WebSecurityConfig | None = None,
    repo_root: Path | None = None,
    runs_dir: Path | None = None,
    manager: RunManager | None = None,
) -> Any:
    """Build the hardened local FastAPI application for the live demo web UI."""
    cfg = settings or load_settings()
    root = (repo_root or Path(__file__).resolve().parents[3]).resolve()

    if security is None:
        allowed_roots = compute_allowed_roots(cfg, root)
        sec = WebSecurityConfig(host=DEFAULT_HOST, port=DEFAULT_PORT, allowed_roots=allowed_roots)
    else:
        validate_bind_host(security.host, unsafe_bind=security.unsafe_bind)
        allowed_roots = security.allowed_roots or compute_allowed_roots(cfg, root)
        sec = WebSecurityConfig(
            host=security.host,
            port=security.port,
            unsafe_bind=security.unsafe_bind,
            token=security.token,
            allowed_roots=allowed_roots,
            max_body_bytes=security.max_body_bytes,
        )

    effective_runs_dir = (runs_dir or (root / "reports" / "ui")).resolve()
    run_mgr = manager or RunManager(
        runs_dir=effective_runs_dir,
        settings=cfg,
        repo_root=root,
        security=sec,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        run_mgr.startup()
        try:
            yield
        finally:
            run_mgr.shutdown()

    fastapi_app = FastAPI(
        title="PR Review Orchestrator Demo API",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    fastapi_app.state.settings = cfg
    fastapi_app.state.security = sec
    fastapi_app.state.repo_root = root
    fastapi_app.state.run_manager = run_mgr

    @fastapi_app.exception_handler(WebValidationError)
    async def _validation_error_handler(_request: Request, exc: WebValidationError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @fastapi_app.exception_handler(RunConflictError)
    async def _conflict_error_handler(_request: Request, exc: RunConflictError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    def require_api_token(
        x_prreview_token: Annotated[str | None, Header(alias="X-Prreview-Token")] = None,
    ) -> None:
        if not verify_token(x_prreview_token, sec.token):
            raise WebValidationError("Missing or invalid X-Prreview-Token", status_code=401)

    @fastapi_app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        index_path = safe_join_under(STATIC_DIR, "index.html")
        if not index_path.is_file():
            raise WebValidationError("Frontend index.html missing", status_code=404)
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    @fastapi_app.get("/static/{asset_path:path}", include_in_schema=False)
    def serve_static(asset_path: str) -> FileResponse:
        target = safe_join_under(STATIC_DIR, asset_path)
        if not target.is_file():
            raise WebValidationError("Static asset not found", status_code=404)
        return FileResponse(target)

    api = APIRouter(prefix="/api", dependencies=[Depends(require_api_token)])

    @api.get("/status")
    def api_status(refresh: bool = False) -> dict[str, Any]:
        return get_system_status(cfg, repo_root=root, cache_ttl_s=0.0 if refresh else 5.0)

    @api.get("/about")
    def api_about() -> dict[str, Any]:
        return load_about_payload(root)

    @api.get("/scenarios")
    def api_scenarios() -> dict[str, Any]:
        return list_scenarios(cfg.prreview_workdir, root)

    @api.get("/replays")
    def api_replays() -> dict[str, Any]:
        return list_replays(root / "demo" / "replays")

    @api.get("/replays/{name}")
    def api_replay_detail(name: str) -> dict[str, Any]:
        return load_replay(root / "demo" / "replays", name)

    @api.get("/eval/summary")
    def api_eval_summary() -> dict[str, Any]:
        return load_eval_summary(root)

    @api.get("/eval/final")
    def api_eval_final() -> dict[str, Any]:
        return load_eval_final(root)

    @api.get("/eval/runs")
    def api_eval_runs() -> dict[str, Any]:
        return list_eval_runs(root)

    @api.get("/eval/runs/{eval_run_id}")
    def api_eval_run_detail(eval_run_id: str) -> dict[str, Any]:
        return load_eval_run_detail(root, eval_run_id)

    @api.get("/eval/stress")
    def api_eval_stress() -> dict[str, Any]:
        return load_eval_stress(root)

    @api.get("/eval/manifest")
    def api_eval_manifest(
        kind: str | None = None,
        split: str | None = None,
        host: str | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        return load_eval_manifest(root, kind=kind, split=split, host=host, page=page, page_size=page_size)

    @api.post("/runs")
    def api_create_run(req: CreateRunRequest) -> dict[str, Any]:
        return run_mgr.submit(req)

    @api.get("/runs")
    def api_list_runs() -> dict[str, Any]:
        return {"runs": run_mgr.list_runs()}

    @api.get("/runs/{run_id}")
    def api_get_run(run_id: str) -> dict[str, Any]:
        return run_mgr.get_run(run_id)

    @api.get("/runs/{run_id}/report.md")
    def api_get_report_md(run_id: str) -> PlainTextResponse:
        md = run_mgr.get_report_markdown(run_id)
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")

    @api.get("/runs/{run_id}/events")
    async def api_stream_events(run_id: str, request: Request) -> StreamingResponse:
        # Eagerly validate existence before entering SSE generator so missing run_id gives 400/404.
        run_mgr.get_run(run_id)
        return StreamingResponse(
            run_mgr.stream_events(run_id, request.is_disconnected),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    @api.post("/runs/{run_id}/cancel")
    def api_cancel_run(run_id: str) -> dict[str, Any]:
        return run_mgr.cancel(run_id)

    @api.post("/github/preview")
    def api_github_preview(req: GitHubPreviewRequest) -> dict[str, Any]:
        return fetch_github_pr_preview(req.url, cfg)

    fastapi_app.include_router(api)
    fastapi_app.add_middleware(_SecurityGuardMiddleware, security=sec)
    return fastapi_app
