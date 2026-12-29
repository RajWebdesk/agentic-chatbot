"""Customer requests for the team: support requests and return requests (Phase 9, tasks 9.10 and 9.13; D-085).

    GET   /api/projects/{id}/support-requests?status=open|handled|all     newest first (every member)
    PATCH /api/projects/{id}/support-requests/{request_id}                 {"status": "handled" | "open"}
    GET   /api/projects/{id}/return-requests?status=to_review|reviewed|all   customer-confirmed return requests (every member)
    PATCH /api/projects/{id}/return-requests/{action_id}                   {"reviewed": true | false}

Every member may read them and every role may mark them (permission HANDLE_REQUESTS): handling customers is what staff do.
They contain customers' words and order numbers, so they are never exported or logged. Every query filters by the project in
the address, after the caller's role is checked: a request of another project is "not found". Only return requests the CUSTOMER
confirmed (status executed) are listed; proposals nobody confirmed are not requests.
"""

import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import Permission
from app.db import get_db
from app.deps import allowed_in_project, get_current_user_id
from app.models import PendingAction, SupportRequest
from app.release import ReleasingRoute

router = APIRouter(prefix="/api/projects/{project_id}", route_class=ReleasingRoute)
NOT_FOUND = HTTPException(status_code=404, detail="Request not found")
RETURN_REQUEST = "return_request"


class SupportRequestItem(BaseModel):
    id: uuid.UUID
    reason: str
    status: str
    created_at: datetime
    handled_at: datetime | None
    conversation_id: uuid.UUID | None


class SupportRequestList(BaseModel):
    requests: list[SupportRequestItem]


class SupportRequestChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["open", "handled"]


class ReturnRequestItem(BaseModel):
    id: uuid.UUID
    order_number: str
    reason: str
    created_at: datetime
    reviewed_at: datetime | None
    conversation_id: uuid.UUID | None


class ReturnRequestList(BaseModel):
    requests: list[ReturnRequestItem]


class ReturnRequestChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewed: bool


@router.get("/support-requests", response_model=SupportRequestList)
def list_support_requests(
    status: Literal["open", "handled", "all"] = "open",
    limit: int = Query(default=50, ge=1, le=100),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> SupportRequestList:
    query = select(SupportRequest).where(SupportRequest.project_id == project_id)
    if status != "all":
        query = query.where(SupportRequest.status == status)
    rows = db.scalars(query.order_by(SupportRequest.created_at.desc(), SupportRequest.id).limit(limit)).all()
    return SupportRequestList(requests=[SupportRequestItem.model_validate(r, from_attributes=True) for r in rows])


@router.patch("/support-requests/{request_id}", response_model=SupportRequestItem)
def change_support_request(
    request_id: uuid.UUID,
    body: SupportRequestChange,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.HANDLE_REQUESTS)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> SupportRequestItem:
    row = db.scalar(select(SupportRequest).where(SupportRequest.id == request_id, SupportRequest.project_id == project_id))
    if row is None:
        raise NOT_FOUND
    if body.status == "handled" and row.status != "handled":
        row.status, row.handled_at, row.handled_by = "handled", datetime.now(timezone.utc), user_id
    elif body.status == "open":
        row.status, row.handled_at, row.handled_by = "open", None, None
    db.commit()
    return SupportRequestItem.model_validate(row, from_attributes=True)


def _return_item(row: PendingAction) -> ReturnRequestItem:
    return ReturnRequestItem(
        id=row.id, order_number=row.order_number, reason=str((row.parameters or {}).get("reason", ""))[:300],
        created_at=row.created_at, reviewed_at=row.reviewed_at, conversation_id=row.conversation_id,
    )


@router.get("/return-requests", response_model=ReturnRequestList)
def list_return_requests(
    status: Literal["to_review", "reviewed", "all"] = "to_review",
    limit: int = Query(default=50, ge=1, le=100),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> ReturnRequestList:
    query = select(PendingAction).where(
        PendingAction.project_id == project_id, PendingAction.kind == RETURN_REQUEST, PendingAction.status == "executed"
    )
    if status == "to_review":
        query = query.where(PendingAction.reviewed_at.is_(None))
    elif status == "reviewed":
        query = query.where(PendingAction.reviewed_at.is_not(None))
    rows = db.scalars(query.order_by(PendingAction.created_at.desc(), PendingAction.id).limit(limit)).all()
    return ReturnRequestList(requests=[_return_item(r) for r in rows])


@router.patch("/return-requests/{action_id}", response_model=ReturnRequestItem)
def change_return_request(
    action_id: uuid.UUID,
    body: ReturnRequestChange,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.HANDLE_REQUESTS)),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> ReturnRequestItem:
    row = db.scalar(
        select(PendingAction).where(
            PendingAction.id == action_id, PendingAction.project_id == project_id,
            PendingAction.kind == RETURN_REQUEST, PendingAction.status == "executed",
        )
    )
    if row is None:
        raise NOT_FOUND
    if body.reviewed:
        row.reviewed_at, row.reviewed_by = datetime.now(timezone.utc), user_id
    else:
        row.reviewed_at, row.reviewed_by = None, None
    row.history = [*row.history, {"at": datetime.now(timezone.utc).isoformat(), "event": "reviewed" if body.reviewed else "review_cleared"}]
    db.commit()
    return _return_item(row)
