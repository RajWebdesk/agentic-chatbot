"""Rate limits for the public chat (Phase 8, task 8.11; decision D-084).

Four limits, all counted from the database (no memory kept between requests):

  * messages per visitor session per minute and per day: stops one visitor, or a script holding one token, from flooding;
  * messages per project per day: caps what one website can spend on the AI, however many sessions it uses;
  * new sessions per project per hour: stops a script from creating endless sessions to get around the per-session limits.

Honest limits of this design: it is per session and per project, plus per network address from a keyed hash (Phase 10, step 3;
app/client_address.py; the address itself is never stored). A message is counted as a `chat_attempts` row written BEFORE the AI is
asked, one project at a time, so a burst sent at the same moment and messages whose AI call fails both count. A limit of 0 turns
that limit off.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ChatAttempt, Conversation, Message, UsageRecord, VisitorSession

logger = logging.getLogger(__name__)

SLOW_DOWN = "You are sending messages too quickly. Please wait a moment and try again."
BUSY_TODAY = "This assistant has reached its limit for now. Please try again later."
# A hidden word: **** not followed by digits, so a half-hidden card or phone number ("****1234") is not a strike.
_STRIKE = r"\*\*\*\*(?!\s*[0-9])"


def _too_many(message: str, wait_seconds: int) -> HTTPException:
    return HTTPException(status_code=429, detail=message, headers={"Retry-After": str(wait_seconds)})


def _since(**delta) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**delta)


def _attempts(db: Session, project_id: uuid.UUID, since: datetime, session_id: uuid.UUID | None = None) -> int:
    query = select(func.count()).select_from(ChatAttempt).where(ChatAttempt.project_id == project_id, ChatAttempt.created_at >= since)
    if session_id is not None:
        query = query.where(ChatAttempt.session_id == session_id)
    return db.scalar(query) or 0


def _address_attempts(db: Session, project_id: uuid.UUID, address: str, since: datetime) -> int:
    return db.scalar(
        select(func.count()).select_from(ChatAttempt)
        .join(VisitorSession, VisitorSession.id == ChatAttempt.session_id)
        .where(ChatAttempt.project_id == project_id, ChatAttempt.created_at >= since, VisitorSession.client_hash == address)
    ) or 0


def lock_until_commit(db: Session, name: str) -> None:
    """Make requests that count and then write under the same name go one at a time. Freed by commit or rollback."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"), {"name": name})


def check_abuse_pause(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Raise 429 while a visitor is paused for abusive language (D-091). Counted from the saved (already masked) messages."""
    if not (strikes := settings.abuse_strikes):
        return
    window, pause = timedelta(minutes=settings.abuse_window_minutes), timedelta(minutes=settings.abuse_timeout_minutes)
    times = db.scalars(
        select(Message.created_at)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.project_id == project_id, Message.role == "user", Conversation.session_id == session_id,
            Message.content.op("~")(_STRIKE), Message.created_at >= datetime.now(timezone.utc) - window - pause,
        )
        .order_by(Message.created_at.desc())
        .limit(strikes)
    ).all()
    if len(times) < strikes or times[0] - times[-1] > window:
        return
    left = times[0] + pause - datetime.now(timezone.utc)
    if left.total_seconds() > 0:
        minutes = max(1, -(-int(left.total_seconds()) // 60))
        raise _too_many(
            f"The chat is paused because of abusive language. Please try again in about {minutes} minute{'s' if minutes > 1 else ''}.",
            max(1, int(left.total_seconds())),
        )


def check_ai_budget(db: Session, project_id: uuid.UUID) -> None:
    """Raise 429 if this project, or the whole platform, has used its AI budget for the last 24 hours (Phase 10, step 4; D-088).

    The total comes from a database function that adds up every project without exposing any row (migration 0019), because the
    application role sees one project at a time. Reaching a ceiling is logged by name so monitoring can alert on it.
    """
    since = _since(days=1)
    if limit := settings.limit_ai_tokens_per_project_day:
        used = db.scalar(
            select(func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0)).where(
                UsageRecord.project_id == project_id, UsageRecord.created_at >= since
            )
        )
        if (used or 0) >= limit:
            logger.warning("ai ceiling reached (scope=project, project=%s)", project_id)
            raise _too_many(BUSY_TODAY, 3600)
    if limit := settings.limit_ai_tokens_per_account_day:
        used = db.scalar(text("SELECT app_account_ai_tokens(:project, :since)"), {"project": project_id, "since": since})
        if (used or 0) >= limit:
            logger.warning("ai ceiling reached (scope=account, project=%s)", project_id)
            raise _too_many(BUSY_TODAY, 3600)
    token_limit, cost_limit = settings.limit_ai_tokens_total_day, settings.limit_ai_cost_micros_total_day
    if token_limit or cost_limit:
        tokens, cost = db.execute(text("SELECT tokens, cost_micros FROM app_ai_usage_since(:since)"), {"since": since}).one()
        if (token_limit and tokens >= token_limit) or (cost_limit and cost >= cost_limit):
            logger.warning("ai ceiling reached (scope=total)")
            raise _too_many(BUSY_TODAY, 3600)


def check_message_allowed(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Raise 429 if this visitor or this project has sent too many messages, otherwise COUNT this one and commit.
    Call BEFORE the AI is asked."""
    check_abuse_pause(db, project_id, session_id)
    lock_until_commit(db, f"chat:{project_id}")  # held for the counting only, so two messages cannot both take the last place
    try:
        if (limit := settings.limit_messages_per_session_minute) and _attempts(db, project_id, _since(minutes=1), session_id) >= limit:
            raise _too_many(SLOW_DOWN, 30)
        if (limit := settings.limit_messages_per_session_day) and _attempts(db, project_id, _since(days=1), session_id) >= limit:
            raise _too_many(BUSY_TODAY, 3600)
        if (limit := settings.limit_messages_per_project_day) and _attempts(db, project_id, _since(days=1)) >= limit:
            raise _too_many(BUSY_TODAY, 3600)
        check_ai_budget(db, project_id)
        per_day, per_minute = settings.limit_messages_per_address_day, settings.limit_messages_per_address_minute
        if per_day or per_minute:
            address = db.scalar(select(VisitorSession.client_hash).where(VisitorSession.id == session_id, VisitorSession.project_id == project_id))
            if address and per_minute and _address_attempts(db, project_id, address, _since(minutes=1)) >= per_minute:
                raise _too_many(SLOW_DOWN, 30)
            if address and per_day and _address_attempts(db, project_id, address, _since(days=1)) >= per_day:
                raise _too_many(BUSY_TODAY, 3600)
    except HTTPException:
        db.rollback()  # frees the lock at once, not when the request is torn down
        raise
    db.add(ChatAttempt(project_id=project_id, session_id=session_id))
    db.commit()


def check_session_allowed(db: Session, project_id: uuid.UUID, client_hash: str | None = None) -> None:
    """Raise 429 if this project, or this network address within it, has opened too many new sessions in the last hour."""
    if client_hash and (limit := settings.limit_new_sessions_per_address_hour):
        count = db.scalar(
            select(func.count()).select_from(VisitorSession).where(
                VisitorSession.project_id == project_id, VisitorSession.client_hash == client_hash, VisitorSession.created_at >= _since(hours=1)
            )
        )
        if (count or 0) >= limit:
            raise _too_many(BUSY_TODAY, 600)
    limit = settings.limit_new_sessions_per_project_hour
    if not limit:
        return
    made = db.scalar(
        select(func.count()).select_from(VisitorSession).where(
            VisitorSession.project_id == project_id, VisitorSession.created_at >= _since(hours=1)
        )
    )
    if (made or 0) >= limit:
        raise _too_many(BUSY_TODAY, 600)
