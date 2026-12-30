"""Anonymous visitor sessions and the trusted project resolver (Phase 6, tasks 6.5, 6.6 and 6.13; decision D-073).

How a customer request finds its project:

  1. The widget asks for a session: `open_session(widget id, Origin header)`. The project is looked up by the PUBLIC
     widget id, must be active, and the request's `Origin` must be one of the project's allowed websites.
     A `visitor_sessions` row is created and the visitor receives a signed token.
  2. Every later request carries that token. `resolve_session(token)` checks the signature, loads the session row and
     takes the project FROM THE ROW. Nothing in the request body, and nothing the AI says, can name a project.

The token holds only two ids (session and project) and a signature made with `SESSION_SIGNING_KEY`: no personal data,
no expiry date (the DATABASE decides when a session ends, so a session can also be ended early). Functions here
change the session they are given but only commit when they changed something the caller would otherwise lose.
"""

import base64
import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import rls
from app.config import settings
from app.limits import check_session_allowed
from app.logging_setup import bind_project
from app.models import Project, ProjectOrigin, VisitorSession
from app.projects import ProjectError, normalize_origin

TOKEN_VERSION = "v1"
MAX_TOKEN_CHARS = 200
MIN_KEY_CHARS = 32
# A used session's end date is pushed forward at most this often, so reading a conversation is not a database write.
TOUCH_EVERY = timedelta(hours=1)


class SessionError(Exception):
    """A session rule was broken. `code` is stable; `message` is safe to show to a customer; `status` is the HTTP status."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


NOT_ALLOWED = SessionError("not_allowed", "This website is not allowed to use this assistant.", 403)
SESSION_ENDED = SessionError("session_ended", "Your session has ended. Please refresh the page and try again.", 401)
UNAVAILABLE = SessionError("unavailable", "This assistant is temporarily unavailable. Please try again later.", 403)
NOT_CONFIGURED = SessionError("not_configured", "The assistant is not available right now.", 503)


@dataclass(frozen=True)
class ResolvedSession:
    """What the backend knows about a request after the token is checked. Built here, never from the request."""

    project_id: uuid.UUID
    session_id: uuid.UUID


def _signing_key() -> bytes:
    secret = settings.session_signing_key
    key = secret.get_secret_value() if secret is not None else ""
    if len(key) < MIN_KEY_CHARS:
        # Fail closed: without a proper key no session can be made or checked.
        raise NOT_CONFIGURED
    return key.encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(key: bytes, payload: bytes) -> bytes:
    return hmac.new(key, TOKEN_VERSION.encode("ascii") + b"." + payload, hashlib.sha256).digest()


def make_token(session_id: uuid.UUID, project_id: uuid.UUID) -> str:
    payload = session_id.bytes + project_id.bytes
    return f"{TOKEN_VERSION}.{_b64(payload)}.{_b64(_signature(_signing_key(), payload))}"


def read_token(token: str) -> tuple[uuid.UUID, uuid.UUID]:
    """(session id, project id) from a token whose signature is right. Anything else raises SESSION_ENDED."""
    key = _signing_key()
    if not isinstance(token, str) or len(token) > MAX_TOKEN_CHARS:
        raise SESSION_ENDED
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise SESSION_ENDED
    try:
        payload, signature = _unb64(parts[1]), _unb64(parts[2])
    except (ValueError, UnicodeEncodeError):
        raise SESSION_ENDED from None
    if len(payload) != 32 or not hmac.compare_digest(signature, _signature(key, payload)):
        raise SESSION_ENDED
    return uuid.UUID(bytes=payload[:16]), uuid.UUID(bytes=payload[16:])


def keyed_digest(purpose: str, text: str) -> str:
    """HMAC of `text` with the session key for another purpose. The purpose is part of what is signed, so a value made
    for one use can never pass as another (or as a session token)."""
    return hmac.new(_signing_key(), f"{purpose}:{text}".encode("utf-8"), hashlib.sha256).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_session(db: Session, project_id: uuid.UUID, origin: str | None, client_hash: str | None = None) -> tuple[VisitorSession, str]:
    """A new session for the project, and its token. Does not check origins: `open_session` does that."""
    now = _now()
    row = VisitorSession(
        project_id=project_id,
        origin=origin,
        client_hash=client_hash,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_lifetime_days),
    )
    db.add(row)
    db.flush()
    return row, make_token(row.id, project_id)


def open_session(db: Session, widget_id: str | None, origin_header: str | None, client_hash: str | None = None) -> tuple[VisitorSession, str]:
    """Start a session for the widget's project, if the widget id is known and the website is allowed.

    An unknown widget id and a website that is not allowed get the SAME answer, so neither can be probed.
    """
    _signing_key()  # refuse early, before anything is written, when sessions cannot be signed
    project, origin = find_widget_project(db, widget_id, origin_header)
    check_session_allowed(db, project.id, client_hash)  # 429 when this project, or this address, opens sessions too fast (D-084)
    return create_session(db, project.id, origin, client_hash)


def find_widget_project(db: Session, widget_id: str | None, origin_header: str | None) -> tuple[Project, str]:
    """The active project behind a widget id, only when the request comes from one of its allowed websites."""
    if not widget_id or len(widget_id) > 64 or not origin_header:
        raise NOT_ALLOWED
    rls.use(db, widget_id=widget_id)  # lets the database show the ONE project this widget id names
    project = db.scalar(select(Project).where(Project.public_widget_id == widget_id))
    if project is not None:
        rls.use(db, project_id=project.id, widget_id=None)
    try:
        origin = normalize_origin(origin_header)
    except ProjectError:
        raise NOT_ALLOWED from None
    if project is None:
        raise NOT_ALLOWED
    allowed = db.scalar(
        select(ProjectOrigin.id).where(ProjectOrigin.project_id == project.id, ProjectOrigin.origin == origin)
    )
    if allowed is None:
        raise NOT_ALLOWED
    if project.status != "active":
        raise UNAVAILABLE
    return project, origin


def resolve_session(db: Session, token: str | None) -> ResolvedSession:
    """The project and session behind a token. Raises SESSION_ENDED (bad, unknown or expired) or UNAVAILABLE (suspended)."""
    if not token:
        _signing_key()
        raise SESSION_ENDED
    session_id, project_id = read_token(token)  # signature checked: the project id inside is ours, not the caller's
    rls.use(db, project_id=project_id)
    # Both ids must match ONE row: a token cannot be re-pointed at another project.
    row = db.scalar(
        select(VisitorSession).where(VisitorSession.id == session_id, VisitorSession.project_id == project_id)
    )
    now = _now()
    if row is None or row.expires_at <= now:
        raise SESSION_ENDED
    status = db.scalar(select(Project.status).where(Project.id == project_id))
    if status != "active":
        raise UNAVAILABLE
    if now - row.last_seen_at > TOUCH_EVERY:
        row.last_seen_at = now
        row.expires_at = now + timedelta(days=settings.session_lifetime_days)
        db.commit()  # keep the extension: the chat endpoint later rolls back its read-only work
    bind_project(project_id)
    return ResolvedSession(project_id=project_id, session_id=session_id)
