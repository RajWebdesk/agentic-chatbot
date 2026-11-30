"""Turns AI failures into clear, safe HTTP answers.

The text sent to the user is fixed and generic: no provider names, keys, or internal
details. The real cause is already logged by the AI service.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.ai.types import AIServiceError, AITimeoutError, AIUnavailableError

# Checked in order: the first matching class wins.
_AI_ERROR_ANSWERS: list[tuple[type[AIServiceError], int, str]] = [
    (AITimeoutError, 504, "The assistant took too long to answer. Please try again."),
    (AIUnavailableError, 503, "The assistant is busy or unavailable right now. Please try again."),
    # Config errors (missing key, rejected key) are our problem, not the user's.
    # The detail is deliberately vague.
    (AIServiceError, 503, "The assistant is not available right now."),
]


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AIServiceError)
    async def handle_ai_error(request: Request, exc: AIServiceError) -> JSONResponse:
        for error_type, status_code, message in _AI_ERROR_ANSWERS:
            if isinstance(exc, error_type):
                return JSONResponse(status_code=status_code, content={"detail": message})
        return JSONResponse(  # unreachable: the last entry matches everything
            status_code=503, content={"detail": "The assistant is not available right now."}
        )
