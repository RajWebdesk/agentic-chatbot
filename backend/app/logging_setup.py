"""Structured logs and request ids (Phase 10, step 1; docs/PHASE10_DESIGN.md section 4.1).

One JSON line per event (or plain text in development), each carrying the id of the request it belongs to. Every response
carries that id in `X-Request-Id`, so a merchant's "it failed at 3pm" can be matched to the log lines, and nothing else.

What is NEVER logged by this module: the query string, headers, cookies, bodies, tokens, contact details or message text. The
request line holds the method, the ROUTE TEMPLATE (`/api/projects/{project_id}/store`, not the path with real ids), the status and
the time taken. Other log lines are written by our code under the existing rule: event names, ids, counts and timings.
"""

import contextvars
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone

from starlette.types import ASGIApp, Message, Receive, Scope, Send

request_logger = logging.getLogger("app.request")

# One small dict per request, shared with the worker threads that run sync endpoints (a plain value set in a thread would be lost).
_context: contextvars.ContextVar[dict | None] = contextvars.ContextVar("request_context", default=None)
_ACCEPTED_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
HEADER = "X-Request-Id"


def bind_project(project_id: uuid.UUID | str) -> None:
    """Called once the backend has resolved which project a request belongs to (never from anything the caller typed)."""
    context = _context.get()
    if context is not None:
        context["project_id"] = str(project_id)


def current_request_id() -> str | None:
    context = _context.get()
    return context["request_id"] if context else None


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        context = _context.get() or {}
        record.request_id = context.get("request_id")
        record.project_id = context.get("project_id")
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname, "logger": record.name, "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None), "project_id": getattr(record, "project_id", None),
        }
        for name in ("method", "route", "status", "duration_ms"):
            if hasattr(record, name):
                entry[name] = getattr(record, name)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps({k: v for k, v in entry.items() if v is not None}, ensure_ascii=False, default=str)


def configure(log_format: str) -> None:
    """Set up the "app" loggers only, so uvicorn's and libraries' output is unchanged. Safe to call again."""
    app_logger = logging.getLogger("app")
    for handler in list(app_logger.handlers):
        app_logger.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.addFilter(ContextFilter())
    handler.setFormatter(
        JsonFormatter() if log_format == "json"
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s")
    )
    app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)


class RequestContextMiddleware:
    """Outermost layer: gives the request an id, answers with it, and writes the one request line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = dict(scope["headers"]).get(HEADER.lower().encode(), b"").decode("latin-1")
        # A caller's id is kept only if it is a plain token (so a hostile value can never forge a log line); otherwise ours.
        request_id = supplied if _ACCEPTED_REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex
        context = {"request_id": request_id, "project_id": None}
        token = _context.set(context)
        started, status = time.perf_counter(), 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", []), (HEADER.lower().encode(), request_id.encode())]}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            route = getattr(scope.get("route"), "path", None) or "(no route)"
            request_logger.info(
                "request", extra={"method": scope["method"], "route": route, "status": status,
                                  "duration_ms": round((time.perf_counter() - started) * 1000)},
            )
            _context.reset(token)
