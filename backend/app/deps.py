"""Shared FastAPI dependencies."""

import uuid

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import DEFAULT_PROJECT_ID
from app.project_context import ProjectContext, load_project_context
from app.sessions import ResolvedSession, SessionError, resolve_session


def get_chat_session(
    x_session_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ResolvedSession:
    """The TRUSTED project resolver for customer requests (Phase 6, D-073).

    The project and the visitor session come from the signed session token, checked against the database. The request
    body, the query string and the AI have no say. Answers 401 when the session has ended (the widget then asks for a
    new one) and 403 when the project is suspended.
    """
    try:
        return resolve_session(db, x_session_token)
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def get_project_context(
    visitor: ResolvedSession = Depends(get_chat_session),
    db: Session = Depends(get_db),
) -> ProjectContext:
    """The resolved project's context (name, settings, platform), built by the backend (Phase 6, task 6.6)."""
    try:
        return load_project_context(db, visitor)
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def get_dev_user_id(x_dev_user_id: str | None = Header(default=None)) -> uuid.UUID:
    """TEMPORARY stand-in for login (Phase 7): who is calling a management endpoint.

    The caller names itself in the `X-Dev-User-Id` header (a UUID). This is NOT security: anyone who can reach the API can
    claim to be anyone, which is why every management endpoint also refuses to run outside development (D-075). It exists
    so the role checks (`app/access.py`) can be built and tested now; real login replaces ONLY this function.
    """
    if not x_dev_user_id:
        raise HTTPException(status_code=401, detail="Say who you are with the X-Dev-User-Id header (development only).")
    try:
        return uuid.UUID(x_dev_user_id)
    except ValueError:
        raise HTTPException(status_code=401, detail="X-Dev-User-Id must be a UUID.") from None


def require_development() -> None:
    """TEMPORARY guard: there is no login yet (Phase 7), so project management exists only in development.

    Outside development the endpoints that use this answer 403 (decision D-075).
    """
    if settings.environment != "development":
        raise HTTPException(status_code=403, detail="Project management is not available yet.")


def get_current_project_id() -> uuid.UUID:
    """Tell the endpoint which project this request belongs to.

    TEMPORARY (until Phase 6): there is only one project, so this always returns the
    Default project. In Phase 6 this becomes the trusted project resolver (public widget
    ID + validated origin and session). Every query already filters by this value, so
    swapping in the real resolver changes only this function. The project must NEVER
    come from the request body or from the AI.
    """
    return DEFAULT_PROJECT_ID
