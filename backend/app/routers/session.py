"""Starting a visitor session (Phase 6, task 6.13; decision D-073).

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
from sqlalchemy.orm import Session

from app.client_address import client_hash
from app.db import get_db
from app.sessions import SessionError, open_session

router = APIRouter(prefix="/api")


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
