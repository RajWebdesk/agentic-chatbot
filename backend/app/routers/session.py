"""Starting a visitor session (Phase 6, task 6.13; decision D-073).

    GET /api/widget-config same headers; answer: {"chatbot_name": ..., "greeting": ...} (no session is created)
    POST /api/session      headers: X-Widget-Id (the project's public widget id); the browser adds Origin itself
                           answer: {"session_token": "...", "expires_at": "..."}

The widget calls this once (and again whenever the backend says the session has ended). The chat endpoints never create
sessions: they only accept a valid token. A website that is not on the project's allowed list, an unknown widget id and
a missing Origin all get the same 403, so nothing can be probed. The body of this request is ignored: the project comes
only from the widget id and the allowed websites.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.client_address import client_hash
from app.config import settings
from app.db import get_db
from app.models import ProjectSettings, ShopifyIdentity, StoreConnection
from app.release import ReleasingRoute
from app.sessions import SessionError, find_widget_project, open_session

router = APIRouter(prefix="/api", route_class=ReleasingRoute)


class SessionOut(BaseModel):
    session_token: str
    expires_at: datetime


@router.post("/session", response_model=SessionOut, status_code=201)
def start_session(
    request: Request,
    x_widget_id: str | None = Header(default=None),
    origin: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> SessionOut:
    try:
        row, token = open_session(db, x_widget_id, origin, client_hash(request))
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    db.commit()
    return SessionOut(session_token=token, expires_at=row.expires_at)


class WidgetConfigOut(BaseModel):
    """What the chat bubble shows before the first message. Only texts the merchant wrote for visitors to read."""

    chatbot_name: str | None
    greeting: str | None
    attachment_max_bytes: int | None = None  # present only when the chat may send files
    shopify_identity: bool | None = None  # present only when a signed-in Shopify shopper can be recognised


@router.get("/widget-config", response_model=WidgetConfigOut, response_model_exclude_unset=True)
def widget_config(
    x_widget_id: str | None = Header(default=None),
    origin: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> WidgetConfigOut:
    """The assistant's name and greeting (D-093). Same rule as starting a session: a known widget id on an allowed website."""
    try:
        project, _ = find_widget_project(db, x_widget_id, origin)
    except SessionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    row = db.execute(
        select(ProjectSettings.chatbot_name, ProjectSettings.greeting).where(ProjectSettings.project_id == project.id)
    ).first()
    files = {"attachment_max_bytes": settings.attachment_max_bytes} if settings.attachments_enabled else {}
    shopper = {}
    if settings.shopify_identity_enabled and db.scalar(
        select(ShopifyIdentity.project_id)
        .join(StoreConnection, StoreConnection.project_id == ShopifyIdentity.project_id)
        .where(ShopifyIdentity.project_id == project.id, StoreConnection.status == "active", StoreConnection.platform == "shopify")
    ):
        shopper = {"shopify_identity": True}
    return WidgetConfigOut(chatbot_name=row.chatbot_name if row else None, greeting=row.greeting if row else None, **files, **shopper)
