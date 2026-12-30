"""Cross-origin access for the chat widget (Phase 8, task 8.2; decision D-083).

The widget runs on a customer's website, which is a different origin from this API, so the browser asks permission first
(CORS). The public chat paths answer "yes" to any website. That is safe because CORS is not what protects them:

  * `POST /api/session` checks the project's own allowed-websites list itself (`app/sessions.py`, D-073);
  * `/api/chat`, `/api/identity`, `/api/attachments` and `/api/conversations/...` need the signed session token, sent in a header the page must hold;
  * no cookies are used and credentials are never allowed, so a hostile page cannot ride on a visitor's login.

Every other path (the dashboard, health, knowledge ...) is untouched: only the configured frontend origin may call it.
A pure ASGI middleware, placed outermost, so a preflight never reaches the rest of the application.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

PUBLIC_PATHS = ("/api/session", "/api/chat", "/api/widget-config", "/api/attachments", "/api/identity")
PUBLIC_PREFIXES = ("/api/conversations/", "/api/actions/")
ALLOWED_METHODS = "GET, POST, OPTIONS"
ALLOWED_HEADERS = "Content-Type, X-Widget-Id, X-Session-Token"
PREFLIGHT_MAX_AGE = "7200"  # seconds a browser may skip asking permission again (Chrome's maximum)


def is_widget_path(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


class WidgetCORSMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_widget_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope["headers"]}
        origin = headers.get(b"origin")
        if origin is None:  # not a browser cross-origin call: nothing to add
            await self.app(scope, receive, send)
            return

        if scope["method"] == "OPTIONS" and b"access-control-request-method" in headers:
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"access-control-allow-origin", origin),
                        (b"access-control-allow-methods", ALLOWED_METHODS.encode()),
                        (b"access-control-allow-headers", ALLOWED_HEADERS.encode()),
                        (b"access-control-max-age", PREFLIGHT_MAX_AGE.encode()),
                        (b"vary", b"Origin"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept = [(k, v) for k, v in message["headers"] if k.lower() not in (b"access-control-allow-origin", b"access-control-expose-headers", b"vary")]
                kept += [(b"access-control-allow-origin", origin), (b"access-control-expose-headers", b"Retry-After"), (b"vary", b"Origin")]
                message = {**message, "headers": kept}
            await send(message)

        await self.app(scope, receive, send_with_cors)
