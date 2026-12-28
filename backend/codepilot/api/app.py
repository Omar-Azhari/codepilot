"""FastAPI application factory.

Middleware (outermost first): request id + access log, security headers, request-size limit.
All API routes live under /api; liveness and readiness are /healthz and /readyz.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codepilot.api.errors import (
    ApiError,
    _body,
    api_error_handler,
    http_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from codepilot.api.routes import auth, findings, pulls, repositories, runs, system, webhooks, workspaces
from codepilot.config import get_settings
from codepilot.db import get_engine
from codepilot.logging_setup import configure_logging, request_id_var

log = logging.getLogger("codepilot.api")
REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
WEBHOOK_LIMIT = 2 * 1024 * 1024

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]
API_CSP = b"default-src 'none'; frame-ancestors 'none'"
DOCS_CSP = (
    b"default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    b"style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
    b"frame-ancestors 'none'"
)


class RequestContextMiddleware:
    """Assigns a request id, sets security headers and writes one structured access log line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        scope.setdefault("state", {})["request_id"] = rid
        path: str = scope.get("path", "")
        started = time.perf_counter()
        status_holder: dict[str, int] = {}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                hdrs = list(message.get("headers", []))
                hdrs.append((b"x-request-id", rid.encode()))
                hdrs.extend(SECURITY_HEADERS)
                hdrs.append(
                    (b"content-security-policy", DOCS_CSP if path.startswith("/api/docs") else API_CSP)
                )
                if path.startswith("/api/"):
                    hdrs.append((b"cache-control", b"no-store"))
                message["headers"] = hdrs
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            log.exception("unhandled error", extra={"path": path})
            if "status" not in status_holder:
                import json

                body = json.dumps(
                    _body(
                        "internal_error",
                        "Something went wrong on our side. Quote the request id if you report it.",
                    )
                ).encode()
                await send_wrapper(
                    {
                        "type": "http.response.start",
                        "status": 500,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    }
                )
                await send_wrapper({"type": "http.response.body", "body": body})
        finally:
            if path not in ("/healthz", "/readyz"):
                log.info(
                    "request",
                    extra={
                        "method": scope.get("method"),
                        "path": path,
                        "status": status_holder.get("status", 500),
                        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )
            request_id_var.reset(token)


class BodyLimitMiddleware:
    """Rejects bodies over the limit, by Content-Length and while streaming (chunked bodies)."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit = WEBHOOK_LIMIT if scope.get("path", "").startswith("/api/webhooks/") else self.limit
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None and length.isdigit() and int(length) > limit:
            await self._reject(send, limit)
            return
        received = 0
        too_big = False

        async def limited_receive() -> Message:
            nonlocal received, too_big
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    too_big = True
                    raise _TooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _TooLarge:
            await self._reject(send, limit)

    @staticmethod
    async def _reject(send: Send, limit: int) -> None:
        import json

        body = json.dumps(_body("payload_too_large", f"Request body exceeds {limit} bytes.")).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    log.info("api starting")
    yield
    log.info("api stopping; disposing database pool")
    get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_for_startup()
    configure_logging()
    app = FastAPI(
        title="CodePilot API",
        version="1.0.0",
        description="Read-only repository inspection, deterministic static analysis and evidence-linked PR review. "
        "All state-changing requests need the session cookie and an X-CSRF-Token header.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    handlers: list[tuple[Any, Any]] = [
        (ApiError, api_error_handler),
        (RequestValidationError, validation_error_handler),
        (StarletteHTTPException, http_error_handler),
        (Exception, unhandled_error_handler),
    ]
    for exc_type, handler in handlers:
        app.add_exception_handler(exc_type, handler)
    for module in (auth, workspaces, repositories, runs, pulls, findings, webhooks):
        app.include_router(module.router, prefix="/api")
    app.include_router(system.router)
    # Added last = outermost.
    app.add_middleware(BodyLimitMiddleware, limit=settings.max_request_bytes)
    app.add_middleware(RequestContextMiddleware)
    return app
