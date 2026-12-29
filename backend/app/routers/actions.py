"""The widget's Confirm and Cancel buttons (Phase 9, D-085; app/actions.py).

These are the ONLY way a proposed action moves on. They need the visitor's signed session token, and the action must belong to
that session of that project: anything else answers 404, the same as an id that does not exist. The assistant has no tool that
reaches these endpoints, and typing "yes" in the chat does nothing.
"""

import uuid
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.actions import ActionNotFoundError, ActionService, Outcome
from app.commerce.adapter import CommerceAdapter
from app.commerce.factory import get_commerce_adapter
from app.db import get_db
from app.deps import get_chat_session
from app.models import Message, PendingAction
from app.release import ReleasingRoute
from app.schemas import ActionResultOut
from app.sessions import ResolvedSession

router = APIRouter(prefix="/api/actions", route_class=ReleasingRoute)
NOT_FOUND = HTTPException(status_code=404, detail="Action not found")


def get_action_service() -> ActionService:
    return ActionService()


def get_commerce_resolver() -> Callable[[uuid.UUID], CommerceAdapter]:
    return get_commerce_adapter


def _remember(db: Session, visitor: ResolvedSession, action_id: uuid.UUID, outcome: Outcome) -> None:
    """Put the outcome in the conversation, as the BACKEND's own sentence, so a reload shows what happened."""
    if outcome.already:
        return
    conversation_id = db.scalar(
        select(PendingAction.conversation_id).where(
            PendingAction.id == action_id, PendingAction.project_id == visitor.project_id, PendingAction.session_id == visitor.session_id
        )
    )
    if conversation_id is not None:
        db.add(Message(conversation_id=conversation_id, project_id=visitor.project_id, role="assistant", content=outcome.message))
        db.commit()


@router.post("/{action_id}/confirm", response_model=ActionResultOut)
def confirm(
    action_id: uuid.UUID,
    visitor: ResolvedSession = Depends(get_chat_session),
    db: Session = Depends(get_db),
    service: ActionService = Depends(get_action_service),
    resolver: Callable[[uuid.UUID], CommerceAdapter] = Depends(get_commerce_resolver),
) -> ActionResultOut:
    try:
        outcome = service.confirm(visitor.project_id, visitor.session_id, action_id, resolver)
    except ActionNotFoundError:
        raise NOT_FOUND from None
    _remember(db, visitor, action_id, outcome)
    return ActionResultOut(status=outcome.status, message=outcome.message, already=outcome.already)


@router.post("/{action_id}/cancel", response_model=ActionResultOut)
def cancel(
    action_id: uuid.UUID,
    visitor: ResolvedSession = Depends(get_chat_session),
    db: Session = Depends(get_db),
    service: ActionService = Depends(get_action_service),
) -> ActionResultOut:
    try:
        outcome = service.cancel(visitor.project_id, visitor.session_id, action_id)
    except ActionNotFoundError:
        raise NOT_FOUND from None
    _remember(db, visitor, action_id, outcome)
    return ActionResultOut(status=outcome.status, message=outcome.message, already=outcome.already)
