"""Sensitive actions: the assistant PROPOSES, only the customer's Confirm button EXECUTES (Phase 9, tasks 9.12 to 9.16).

Docs: docs/PHASE9_DESIGN.md section 6. The steps, in code:

  propose()   the assistant's tool. Checks the order is proven (this session), checks eligibility from the store's own data,
              and stores a pending action (exact parameters, order facts, a hash of both, an expiry). Nothing happens yet.
  confirm()   called by the widget's button endpoint, over the visitor's session token. The assistant has NO tool for this.
              Moves pending -> executing in ONE atomic statement (so a double click or a replay acts at most once), re-reads
              the order and re-checks eligibility and the stored facts (stale means refuse), executes, then reads the result
              back before saying it worked.
  cancel()    the customer's Cancel button.

Every step is appended to the row's history (the audit trail). Messages shown to the customer are fixed texts written here,
never the AI's words. The first action kind, "return_request", only RECORDS a request for the store's team to review: it
moves no money and changes nothing in the store (D-085 question 4).
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.orm import Session

from app.commerce.adapter import CommerceAdapter, CommerceError, order_adapter
from app.commerce.contact import normalize_order_number
from app.config import settings
from app import rls
from app.models import PendingAction
from app.returns import check_return_eligibility, order_snapshot

logger = logging.getLogger(__name__)

RETURN_REQUEST = "return_request"
STUCK_AFTER_MINUTES = 5  # an "executing" row this old was abandoned by a failure or a restart
MAX_REASON_CHARS = 300

MESSAGES = {
    "executed": "Your return request for order {order} has been sent to the store's team. It is not approved yet: they will review it and contact you.",
    "cancelled": "Okay, I cancelled that. Nothing was sent.",
    "expired": "That request timed out, so nothing was sent. Ask me again if you still want to go ahead.",
    "refused": "Something about this order has changed, so I did not send the request. Please ask me again.",
    "failed": "I could not confirm that the request was recorded, so please contact the store directly.",
    "executing": "That request is already being handled. Please wait a moment.",
    "closed": "That request is no longer open.",
}
_UNREADABLE = "the store could not be read"
_ALREADY_SENT = "a request for this order was already sent"
_REFUSALS = {
    _UNREADABLE: "I could not reach the store to check this order, so I did not send the request. Please ask me again in a moment.",
    _ALREADY_SENT: "A return request for this order has already been sent to the store's team. They will review it.",
}


class ActionError(Exception):
    """A proposal that cannot be made. The message is safe for the AI and the customer."""


class ActionNotFoundError(Exception):
    """No such action for this visitor (also for another visitor's or another project's: the same answer)."""


@dataclass(frozen=True)
class Outcome:
    status: str  # executed | cancelled | expired | refused | failed | executing | closed
    message: str
    already: bool = False  # True when this was a repeat of something already settled


@dataclass(frozen=True)
class Proposal:
    action_id: uuid.UUID
    kind: str
    order_number: str
    summary: str
    expires_at: datetime


@contextmanager
def _default_scope() -> Iterator[Session]:
    from app.db import SessionLocal

    with SessionLocal() as db:
        yield db
        db.commit()


def params_hash(project_id: uuid.UUID, session_id: uuid.UUID, kind: str, order_number: str, parameters: dict[str, Any]) -> str:
    """What the customer is shown and agrees to, fixed in one fingerprint (the order facts are part of `parameters`)."""
    canonical = json.dumps(
        {"p": str(project_id), "s": str(session_id), "k": kind, "o": order_number, "x": parameters}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _event(event: str, detail: str | None = None) -> dict[str, str]:
    entry = {"at": datetime.now(timezone.utc).isoformat(), "event": event}
    if detail:
        entry["detail"] = detail
    return entry


def describe(kind: str, order_number: str, parameters: dict[str, Any]) -> str:
    if kind == RETURN_REQUEST:
        return f"Request a return for order {order_number}. Reason: {parameters.get('reason', '')}"
    return f"{kind} for order {order_number}"


class ActionService:
    def __init__(self, scope: Callable[[], AbstractContextManager[Session]] = _default_scope) -> None:
        self._scope = scope

    # ---------------------------------------------------------------- propose (the assistant's tool)

    def propose_return(self, project_id: uuid.UUID, session_id: uuid.UUID, order: Any, reason: str) -> Proposal:
        eligibility = check_return_eligibility(order)
        if not eligibility.eligible:
            raise ActionError(eligibility.message)
        number = normalize_order_number(order.number)
        parameters = {"reason": reason.strip()[:MAX_REASON_CHARS], "order": order_snapshot(order)}
        expires = datetime.now(timezone.utc) + timedelta(minutes=settings.action_confirm_minutes)
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            sent = db.scalar(
                select(PendingAction.id).where(
                    PendingAction.project_id == project_id, PendingAction.kind == RETURN_REQUEST,
                    PendingAction.order_number == number,
                    or_(
                        PendingAction.status == "executed",
                        and_(
                            PendingAction.status == "executing",
                            PendingAction.updated_at > datetime.now(timezone.utc) - timedelta(minutes=STUCK_AFTER_MINUTES),
                        ),
                    ),
                ).limit(1)
            )
            if sent is not None:  # otherwise one order could fill the team's list with the same request
                raise ActionError("A return request for this order has already been sent to the store team. They will review it.")
            # One open request per order and session: a repeat replaces nothing, it just returns the open one.
            existing = db.scalar(
                select(PendingAction).where(
                    PendingAction.project_id == project_id, PendingAction.session_id == session_id,
                    PendingAction.kind == RETURN_REQUEST, PendingAction.order_number == number,
                    PendingAction.status == "pending", PendingAction.expires_at > datetime.now(timezone.utc),
                )
            )
            if existing is not None:
                existing.status, existing.history = "cancelled", [*existing.history, _event("replaced", "a newer proposal was made")]
            row = PendingAction(
                project_id=project_id, session_id=session_id, kind=RETURN_REQUEST, order_number=number, parameters=parameters,
                params_hash=params_hash(project_id, session_id, RETURN_REQUEST, number, parameters), status="pending",
                history=[_event("proposed")], expires_at=expires,
            )
            db.add(row)
            db.flush()
            return Proposal(row.id, RETURN_REQUEST, number, describe(RETURN_REQUEST, number, parameters), expires)

    # ---------------------------------------------------------------- read (for the reply and the widget)

    def open_actions(self, project_id: uuid.UUID, session_id: uuid.UUID, ids: list[uuid.UUID]) -> list[Proposal]:
        """Of these ids, the ones that are still waiting for this visitor's button (and not expired)."""
        if not ids:
            return []
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            rows = db.scalars(
                select(PendingAction).where(
                    PendingAction.id.in_(ids), PendingAction.project_id == project_id, PendingAction.session_id == session_id,
                    PendingAction.status == "pending", PendingAction.expires_at > datetime.now(timezone.utc),
                )
            ).all()
            return [Proposal(r.id, r.kind, r.order_number, describe(r.kind, r.order_number, r.parameters), r.expires_at) for r in rows]

    def attach_conversation(self, project_id: uuid.UUID, session_id: uuid.UUID, ids: list[uuid.UUID], conversation_id: uuid.UUID, db: Session) -> None:
        """Link actions proposed during a turn to the conversation, in the caller's own transaction (the reply is saved with it)."""
        if ids:
            db.execute(
                update(PendingAction)
                .where(PendingAction.id.in_(ids), PendingAction.project_id == project_id, PendingAction.session_id == session_id)
                .values(conversation_id=conversation_id)
            )

    # ---------------------------------------------------------------- cancel

    def cancel(self, project_id: uuid.UUID, session_id: uuid.UUID, action_id: uuid.UUID) -> Outcome:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            row = self._owned(db, project_id, session_id, action_id, lock=True)
            if row.status == "pending":
                row.status, row.history = "cancelled", [*row.history, _event("cancelled", "by the customer")]
                return Outcome("cancelled", MESSAGES["cancelled"])
            return self._settled(row)

    # ---------------------------------------------------------------- confirm (the Confirm button)

    def confirm(
        self, project_id: uuid.UUID, session_id: uuid.UUID, action_id: uuid.UUID, commerce_resolver: Callable[[uuid.UUID], CommerceAdapter]
    ) -> Outcome:
        now = datetime.now(timezone.utc)
        # Step 1, atomic: only ONE caller can move pending -> executing. A double click, a replay or a second tab gets zero rows.
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            moved = db.execute(
                update(PendingAction)
                .where(
                    PendingAction.id == action_id, PendingAction.project_id == project_id, PendingAction.session_id == session_id,
                    PendingAction.status == "pending", PendingAction.expires_at > now,
                )
                .values(status="executing", updated_at=now)
                .returning(PendingAction.id)
            ).first()
            if moved is None:
                row = self._owned(db, project_id, session_id, action_id, lock=True)
                if row.status == "pending":  # still pending but past its time
                    row.status, row.history = "expired", [*row.history, _event("expired")]
                    return Outcome("expired", MESSAGES["expired"])
                return self._settled(row, repeat=True)
            row = self._owned(db, project_id, session_id, action_id, lock=False)
            row.history = [*row.history, _event("confirmed", "customer pressed Confirm")]
            kind, number, parameters, stored_hash = row.kind, row.order_number, dict(row.parameters), row.params_hash
        # (committed here: a concurrent confirm now sees "executing")
        try:
            return self._carry_out(project_id, session_id, action_id, kind, number, parameters, stored_hash, commerce_resolver)
        except Exception as exc:  # whatever went wrong, never leave the request "executing" for ever
            logger.error("a confirmed action failed (action=%s): %s", action_id, type(exc).__name__)
            with self._scope() as db:
                rls.use(db, project_id=project_id)
                row = self._owned(db, project_id, session_id, action_id, lock=True)
                if row.status != "executing":
                    return self._settled(row)
                row.status, row.history = "failed", [*row.history, _event("failed", type(exc).__name__)]
            return Outcome("failed", MESSAGES["failed"])

    def _carry_out(
        self, project_id, session_id, action_id, kind, number, parameters, stored_hash, commerce_resolver
    ) -> Outcome:
        # Step 2: revalidate against the store's CURRENT data.
        refusal = self._revalidate(project_id, session_id, kind, number, parameters, stored_hash, commerce_resolver)
        if refusal is not None:
            return self._refuse(project_id, session_id, action_id, refusal)

        # Step 3: execute. A return request only records itself for the store's team (nothing external, no money).
        result = {"recorded": True, "awaiting": "store team review"}
        # Step 4: read the result back before claiming anything.
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            # Two chats can each hold a proposal for one order: one at a time here, and only the first is recorded.
            db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"return:{project_id}:{number}"})
            duplicate = db.scalar(
                select(PendingAction.id).where(
                    PendingAction.project_id == project_id, PendingAction.kind == kind, PendingAction.order_number == number,
                    PendingAction.status == "executed", PendingAction.id != action_id,
                ).limit(1)
            )
            if duplicate is None:
                row = self._owned(db, project_id, session_id, action_id, lock=True)
                row.status, row.result = "executed", result
                row.history = [*row.history, _event("executed", "recorded for the store team")]
        if duplicate is not None:
            return self._refuse(project_id, session_id, action_id, _ALREADY_SENT)
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            check = self._owned(db, project_id, session_id, action_id, lock=False)
            confirmed = check.status == "executed" and check.result == result
            if not confirmed:
                check.status, check.history = "failed", [*check.history, _event("failed", "could not read the result back")]
        return Outcome("executed", MESSAGES["executed"].format(order=number)) if confirmed else Outcome("failed", MESSAGES["failed"])

    # ---------------------------------------------------------------- helpers

    def _revalidate(self, project_id, session_id, kind, number, parameters, stored_hash, commerce_resolver) -> str | None:
        """None if the action may go ahead; otherwise why it was stopped (for the audit trail)."""
        if kind != RETURN_REQUEST:
            return "unknown action kind"
        if params_hash(project_id, session_id, kind, number, parameters) != stored_hash:
            return "the stored parameters do not match their fingerprint"
        try:
            order = order_adapter(commerce_resolver(project_id)).get_order(number)
        except CommerceError:
            return _UNREADABLE
        if order is None:
            return "the order no longer exists"
        if order_snapshot(order) != parameters.get("order"):
            return "the order changed after it was proposed"
        if not check_return_eligibility(order).eligible:
            return "the order is no longer eligible"
        return None

    def _refuse(self, project_id, session_id, action_id, detail: str) -> Outcome:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            row = self._owned(db, project_id, session_id, action_id, lock=True)
            row.status = "refused"
            row.history = [*row.history, _event("refused", detail)]
        return Outcome("refused", _REFUSALS.get(detail, MESSAGES["refused"]))

    def _owned(self, db: Session, project_id, session_id, action_id, *, lock: bool) -> PendingAction:
        query = select(PendingAction).where(
            PendingAction.id == action_id, PendingAction.project_id == project_id, PendingAction.session_id == session_id
        )
        row = db.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise ActionNotFoundError
        return row

    @staticmethod
    def _settled(row: PendingAction, repeat: bool = False) -> Outcome:
        """The answer for an action that is not pending any more (a repeat never acts again)."""
        text = MESSAGES["executed"].format(order=row.order_number) if row.status == "executed" else MESSAGES.get(row.status, MESSAGES["closed"])
        return Outcome(row.status if row.status in MESSAGES else "closed", text, already=True)
