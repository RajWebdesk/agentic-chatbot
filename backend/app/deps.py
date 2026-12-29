"""Shared FastAPI dependencies."""

import uuid

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from app import rls
from app.access import AccessError, Permission, authorize
from app.auth import SIGN_IN_AGAIN, AuthError, Claims, email_is_confirmed, user_for_claims, verify_token
from app.client_address import is_direct_local_request
from app.config import settings
from app.db import get_db
from app.invites import accept_invites, has_open_invite
from app.logging_setup import bind_project
from app.models import User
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
        visitor = resolve_session(db, x_session_token)
        db.commit()  # give the connection back: the request may now wait for a free thread
        return visitor
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def get_project_context(
    visitor: ResolvedSession = Depends(get_chat_session),
    db: Session = Depends(get_db),
) -> ProjectContext:
    """The resolved project's context (name, settings, platform), built by the backend (Phase 6, task 6.6)."""
    try:
        context = load_project_context(db, visitor)
        db.commit()
        return context
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def _join_invited_projects(db: Session, user: User, claims: Claims) -> None:
    """Accept open invitations for this person's email, once it is confirmed that the address is theirs."""
    if not user.email or not claims.email_verified:
        return
    rls.use(db, user_email=user.email)  # the database shows this request the invitations addressed to that email
    confirmed = has_open_invite(db, user.email) and email_is_confirmed(db, claims)
    if not confirmed:
        rls.use(db, user_email=None)
    elif accept_invites(db, user, email_verified=True):
        db.commit()  # the person has just joined one or more projects


def get_current_user_id(
    request: Request,
    authorization: str | None = Header(default=None),
    x_dev_user_id: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> uuid.UUID:
    """Who is calling a management (dashboard) endpoint (Phase 7, D-082).

    Normal path: `Authorization: Bearer <Neon Auth access token>`, verified by `app/auth.py`; the answer is OUR user id.
    Tests only: the `X-Dev-User-Id` header (a UUID) names the caller without any login, so the role checks can be
    tested without Neon Auth. That header is NOT security: it is ignored (401) unless ENVIRONMENT is "development", the
    ALLOW_DEV_USER_HEADER setting is on AND the request came straight from this computer (never through a tunnel).
    A request that carries a bearer token never falls back to the development header.
    """
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer":
            raise HTTPException(status_code=401, detail=SIGN_IN_AGAIN)
        try:
            claims = verify_token(token.strip())
            user = user_for_claims(db, claims)
            rls.use(db, user_id=user.id)
            _join_invited_projects(db, user, claims)
            db.commit()  # give the connection back: the endpoint runs later, on another thread (app/release.py)
            return user.id
        except AuthError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    if x_dev_user_id and settings.environment == "development" and settings.allow_dev_user_header and is_direct_local_request(request):
        try:
            dev_user = uuid.UUID(x_dev_user_id)
            rls.use(db, user_id=dev_user)
            db.commit()
            return dev_user
        except ValueError:
            raise HTTPException(status_code=401, detail="X-Dev-User-Id must be a UUID.") from None
    raise HTTPException(status_code=401, detail="Sign in to continue.")


def allowed_in_project(permission: Permission):
    """A dependency that answers with the project id only if the signed-in caller holds `permission` in that project."""

    def check(
        project_id: uuid.UUID,
        db: Session = Depends(get_db),
        user_id: uuid.UUID = Depends(get_current_user_id),
    ) -> uuid.UUID:
        try:
            authorize(db, project_id, user_id, permission)
        except AccessError as error:
            raise HTTPException(status_code=error.status, detail=error.message) from None
        rls.use(db, project_id=project_id)  # the database now shows this project's rows to this request, and nothing else
        bind_project(project_id)  # only after the caller was allowed in: a refused request is not tied to the project in the logs
        db.commit()
        return project_id

    return check
