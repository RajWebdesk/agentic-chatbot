"""Telling the database WHO is asking, so Row-Level Security can say what they may see (Phase 10, step 2; D-081).

The database holds a policy on every table that carries a project (migration 0017). A policy reads four settings that exist only
inside the current transaction:

    app.project_id   the project this request is about (resolved by the BACKEND: a signed session token, or a dashboard
                     permission check that already passed; never a value typed by the caller)
    app.user_id      the signed-in dashboard user (for "my projects" and "my membership")
    app.user_email   that user's VERIFIED email (to see invitations addressed to them)
    app.widget_id    a widget id, only while a visitor session is being opened (to find the project it names)

A setting that is missing means "nobody": the policies then show no rows and accept no writes (fail closed).

How it works: `use(db, ...)` records the values on the session and applies them to the current transaction with
`set_config(name, value, true)`. The `true` makes the setting TRANSACTION-LOCAL: it vanishes at commit or rollback, so a pooled
connection can never carry one request's project into the next (a session-level setting would; the spike proved it, D-074). A
listener re-applies the recorded values at the start of every later transaction of the SAME session, so a request that commits
and continues keeps its context.

What this does NOT cover: a bug that sets the WRONG project, and anything run with the owner role (which ignores policies). The
composite foreign keys, per-project filters and isolation tests stay; this is the second lock.
"""

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

_KEY = "rls_context"
SETTING_NAMES = {
    "project_id": "app.project_id",
    "user_id": "app.user_id",
    "user_email": "app.user_email",
    "widget_id": "app.widget_id",
}
ROLE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def _clean(name: str, value: object) -> str:
    if value is None:
        return ""
    text_value = str(value).strip()
    return text_value.lower() if name == "user_email" else text_value


def _apply(connection: Connection, context: dict[str, str]) -> None:
    for name, value in context.items():
        connection.execute(text("SELECT set_config(:name, :value, true)"), {"name": SETTING_NAMES[name], "value": value})


def use(db: Session, **values: uuid.UUID | str | None) -> None:
    """Set (or, with None, clear) part of this session's database context, now and for its later transactions."""
    unknown = set(values) - set(SETTING_NAMES)
    if unknown:
        raise ValueError(f"Unknown context value: {sorted(unknown)[0]}")
    changes = {name: _clean(name, value) for name, value in values.items()}
    db.info.setdefault(_KEY, {}).update(changes)
    _apply(db.connection(), changes)


def current(db: Session) -> dict[str, str]:
    return dict(db.info.get(_KEY, {}))


@contextmanager
def project(db: Session, project_id: uuid.UUID | str) -> Iterator[None]:
    """Work inside one project for a moment (for example accepting an invitation), then go back to the previous one."""
    before = current(db).get("project_id")
    use(db, project_id=project_id)
    try:
        yield
    finally:
        use(db, project_id=before or None)


@contextmanager
def project_session(project_id: uuid.UUID | str, session_factory=None) -> Iterator[Session]:
    """A short session of its own, already inside one project (for services that run outside the request's session)."""
    from app.db import SessionLocal

    with (session_factory or SessionLocal)() as db:
        use(db, project_id=project_id)
        yield db


@event.listens_for(Session, "after_begin")
def _reapply_at_begin(session: Session, transaction, connection: Connection) -> None:
    context = session.info.get(_KEY)
    if context:
        _apply(connection, context)
