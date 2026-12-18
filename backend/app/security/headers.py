"""Security headers on every answer of the API (Phase 10, step 3; plan task 10.9).

The API only ever returns JSON (and the widget script is served by the frontend), so the headers are the strictest ones:

  * X-Content-Type-Options: nosniff     a browser must not guess a different type for an answer;
  * X-Frame-Options: DENY               and a Content-Security-Policy with frame-ancestors 'none': no page may frame the API;
  * Referrer-Policy: no-referrer        a link followed from an answer reveals nothing about where it came from;
  * Cache-Control: no-store             on /api paths, so a shared cache never keeps a visitor's or merchant's data;
  * Strict-Transport-Security           outside development only (it is meaningful over https; a local http server must not set it).

A header the application already set is left alone. The interactive docs pages exist only in development and need scripts, so they
get no Content-Security-Policy.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

DOC_PATHS = ("/docs", "/redoc", "/openapi.json")
HSTS = "max-age=31536000; includeSubDomains"


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {key.lower() for key, _ in message["headers"]}
                wanted = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                ]
                if not path.startswith(DOC_PATHS):
                    wanted.append((b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"))
                if path.startswith("/api/"):
                    wanted.append((b"cache-control", b"no-store"))
                if self.hsts:
                    wanted.append((b"strict-transport-security", HSTS.encode()))
                message = dict(message)
                message["headers"] = [*message["headers"], *[(k, v) for k, v in wanted if k not in present]]
            await send(message)

        await self.app(scope, receive, send_with_headers)
