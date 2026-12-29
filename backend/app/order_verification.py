"""Slowing down order-guessing (Phase 9, task 9.11; docs/PHASE9_DESIGN.md section 4).

Every try at proving "this order is mine" is written down, with a one-way hash of the order number and nothing else: not the
number, not the email or phone the customer typed. Before the next try the backend counts recent rows:

  * failed tries by this visitor session in the last hour,
  * all tries by this visitor session in the last hour (so a script cannot cycle through many order numbers),
  * failed tries from this visitor's network address in the last hour (kept only as a keyed hash),
  * failed tries by the whole project in the last hour.

Counted from the database, like the chat limits (D-084): the application keeps no memory between requests. A limit of 0 turns
that limit off. Tries that fail because the STORE is down are not counted: they say nothing about the customer.
"""

import hashlib
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.commerce.contact import normalize_order_number
from app.config import settings
from app import rls
from app.models import OrderLookupAttempt, VerifiedOrder, VisitorSession

TOO_MANY = (
    "Too many order lookups were tried just now. Ask the customer to wait a while or to contact the store directly. "
    "Do not try again in this conversation."
)


class OrderLookupLimitedError(Exception):
    """Too many tries. The message is safe to show."""


@contextmanager
def _default_scope() -> Iterator[Session]:
    """A short database session of its own: the chat request has released its connection while the tools run, and a
    recorded try must be saved even when the answer to the customer later fails."""
    from app.db import SessionLocal

    with SessionLocal() as db:
        yield db
        db.commit()


def order_hash(project_id: uuid.UUID, order_number: str) -> str:
    return hashlib.sha256(f"{project_id}:{normalize_order_number(order_number).casefold()}".encode()).hexdigest()


class AttemptLog:
    def __init__(self, scope: Callable[[], AbstractContextManager[Session]] = _default_scope) -> None:
        self._scope = scope

    def reserve(self, project_id: uuid.UUID, session_id: uuid.UUID, order_number: str) -> int:
        """Write this try down BEFORE the store is asked, or raise OrderLookupLimitedError. Returns the try's id.

        Counting and writing happen under one database lock, so tries sent at the same moment cannot all slip under the limit.
        A try counts as failed until `settle` says otherwise."""
        since = datetime.now(timezone.utc) - timedelta(hours=1)

        def count(db: Session, *, failed_only: bool, session_only: bool) -> int:
            query = select(func.count()).select_from(OrderLookupAttempt).where(
                OrderLookupAttempt.project_id == project_id, OrderLookupAttempt.created_at >= since
            )
            if failed_only:
                query = query.where(OrderLookupAttempt.ok.is_(False))
            if session_only:
                query = query.where(OrderLookupAttempt.session_id == session_id)
            return db.scalar(query) or 0

        with self._scope() as db:
            rls.use(db, project_id=project_id)
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext(str(project_id)))))
            if (limit := settings.limit_order_failures_per_session_hour) and count(db, failed_only=True, session_only=True) >= limit:
                raise OrderLookupLimitedError(TOO_MANY)
            if (limit := settings.limit_order_attempts_per_session_hour) and count(db, failed_only=False, session_only=True) >= limit:
                raise OrderLookupLimitedError(TOO_MANY)
            if limit := settings.limit_order_failures_per_address_hour:
                address = db.scalar(select(VisitorSession.client_hash).where(VisitorSession.id == session_id, VisitorSession.project_id == project_id))
                if address and (db.scalar(
                    select(func.count()).select_from(OrderLookupAttempt)
                    .join(VisitorSession, VisitorSession.id == OrderLookupAttempt.session_id)
                    .where(
                        OrderLookupAttempt.project_id == project_id, OrderLookupAttempt.created_at >= since,
                        OrderLookupAttempt.ok.is_(False), VisitorSession.client_hash == address,
                    )
                ) or 0) >= limit:
                    raise OrderLookupLimitedError(TOO_MANY)
            if (limit := settings.limit_order_failures_per_project_hour) and count(db, failed_only=True, session_only=False) >= limit:
                raise OrderLookupLimitedError(TOO_MANY)
            row = OrderLookupAttempt(project_id=project_id, session_id=session_id, order_hash=order_hash(project_id, order_number), ok=False)
            db.add(row)
            db.flush()
            return row.id

    def settle(self, project_id: uuid.UUID, attempt_id: int, ok: bool | None) -> None:
        """Record how the try ended. None (the store could not be asked) removes it: it says nothing about the customer."""
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            row = db.get(OrderLookupAttempt, attempt_id)
            if row is None:
                return
            if ok is None:
                db.delete(row)
            else:
                row.ok = ok
            db.flush()


class VerifiedOrders:
    """Orders this visitor session has proved it owns (Phase 9). Only the order NUMBER is kept, never the contact. A proof
    lasts `order_verified_minutes`, and only for that order in that session of that project."""

    def __init__(self, scope: Callable[[], AbstractContextManager[Session]] = _default_scope) -> None:
        self._scope = scope

    def mark(self, project_id: uuid.UUID, session_id: uuid.UUID, order_number: str) -> None:
        from sqlalchemy.dialects.postgresql import insert

        number = normalize_order_number(order_number)
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            statement = insert(VerifiedOrder).values(session_id=session_id, project_id=project_id, order_number=number)
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[VerifiedOrder.session_id, VerifiedOrder.order_number],
                    set_={"verified_at": func.now()},
                    where=VerifiedOrder.project_id == project_id,
                )
            )

    def is_verified(self, project_id: uuid.UUID, session_id: uuid.UUID, order_number: str) -> bool:
        since = datetime.now(timezone.utc) - timedelta(minutes=settings.order_verified_minutes)
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            found = db.scalar(
                select(VerifiedOrder.session_id).where(
                    VerifiedOrder.project_id == project_id,
                    VerifiedOrder.session_id == session_id,
                    VerifiedOrder.order_number == normalize_order_number(order_number),
                    VerifiedOrder.verified_at >= since,
                )
            )
        return found is not None
