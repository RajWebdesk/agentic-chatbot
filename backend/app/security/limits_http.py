"""Limits on what an HTTP request may be, applied before anything reads it (D-094).

* A body bigger than `MAX_REQUEST_BODY_BYTES` is refused with 413 while it is still arriving, so nobody can make the server
  hold hundreds of megabytes by posting to a public path. The two large uploads (knowledge documents, chat attachments) have their
  own limits in their routes, which check who is calling first.
* The interactive API pages (development only) answer only to this computer, never through a tunnel.
"""

import re

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.client_address import is_direct_local_request
from app.config import settings

_UPLOAD_PATH = re.compile(r"^/api/projects/[^/]+/knowledge/documents/?$")
_ATTACHMENT_PATH = re.compile(r"^/api/attachments/?$")  # its own limit in routers/attachments.py, after the session check
_DOC_PATHS = ("/docs", "/redoc", "/openapi.json")
TOO_LARGE = "That request is too large."


class RequestLimitsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path.startswith(_DOC_PATHS) and not is_direct_local_request(Request(scope)):
            await JSONResponse(status_code=404, content={"detail": "Not Found"})(scope, receive, send)
            return
        limit = settings.max_request_body_bytes
        if not limit or scope["method"] not in ("POST", "PUT", "PATCH", "DELETE") or _UPLOAD_PATH.match(path) or _ATTACHMENT_PATH.match(path):
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        size, more = 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return  # the caller went away
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > limit:
                await JSONResponse(status_code=413, content={"detail": TOO_LARGE})(scope, receive, send)
                return
            chunks.append(chunk)
            more = message.get("more_body", False)

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": b"".join(chunks), "more_body": False}

        await self.app(scope, replay, send)
