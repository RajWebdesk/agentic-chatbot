"""Turns failures into clear, safe HTTP answers.

The text sent to the user is fixed and generic: no provider names, keys, or internal
details. The real cause is already logged by the AI service (for AI failures) or by
`CatchAllErrorsMiddleware` below (for anything unexpected).
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.ai.types import AIServiceError, AITimeoutError, AIUnavailableError

logger = logging.getLogger(__name__)

UNEXPECTED_ERROR_ANSWER = "Something went wrong on our side. Please try again."
BUSY_ANSWER = "The server is busy right now. Please try again in a moment."


class CatchAllErrorsMiddleware:
    """Answers any unexpected crash with a safe JSON 500, INSIDE the CORS layer.

    Why a middleware and not `@app.exception_handler(Exception)`: Starlette runs that handler
    OUTSIDE every middleware, including CORS. The browser then receives a 500 without CORS
    headers, refuses to show it to the page, and reports a confusing "could not reach the
    server". This class must be added BEFORE the CORS middleware so it sits inside it and its
    answer gets the CORS headers.

    The answer never contains the error's text (it could echo customer data or credentials);
    the full cause, with its stack trace, is logged for the developer. Expected errors (a 404,
    a rejected request, an AI failure) are handled earlier by FastAPI and never reach here.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception:
            logger.exception("unhandled error (%s %s)", scope.get("method"), scope.get("path"))
            if response_started:
                raise  # part of an answer is already on its way: it cannot be replaced
            answer = JSONResponse(status_code=500, content={"detail": UNEXPECTED_ERROR_ANSWER})
            await answer(scope, receive, send)

# Checked in order: the first matching class wins.
_AI_ERROR_ANSWERS: list[tuple[type[AIServiceError], int, str]] = [
    (AITimeoutError, 504, "The assistant took too long to answer. Please try again."),
    (AIUnavailableError, 503, "The assistant is busy or unavailable right now. Please try again."),
    # Config errors (missing key, rejected key) are our problem, not the user's.
    # The detail is deliberately vague.
    (AIServiceError, 503, "The assistant is not available right now."),
]


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def handle_bad_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default answer repeats the rejected input. That could echo a pasted access token, so only the
        # place and the reason are sent back.
        problems = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": problems})

    @app.exception_handler(PoolTimeoutError)
    async def handle_database_busy(request: Request, exc: PoolTimeoutError) -> JSONResponse:
        # Every database connection stayed in use for the whole wait: too much at once, not a fault in the request.
        logger.error("no database connection became free (%s %s)", request.method, request.url.path)
        return JSONResponse(status_code=503, content={"detail": BUSY_ANSWER}, headers={"Retry-After": "5"})

    @app.exception_handler(AIServiceError)
    async def handle_ai_error(request: Request, exc: AIServiceError) -> JSONResponse:
        for error_type, status_code, message in _AI_ERROR_ANSWERS:
            if isinstance(exc, error_type):
                return JSONResponse(status_code=status_code, content={"detail": message})
        return JSONResponse(  # unreachable: the last entry matches everything
            status_code=503, content={"detail": "The assistant is not available right now."}
        )
