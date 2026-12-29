"""Who am I (Phase 7, task 7.1): the dashboard asks this right after sign-in.

    GET /api/me      headers: Authorization: Bearer <Neon Auth access token>
                     answer: {"id": "<our user id>", "email": "..." or null}

The first successful call for a new Neon Auth user creates their `users` row. Staying signed in is Neon Auth's job; this endpoint
only proves the backend accepts the token and tells the dashboard which id the roles are checked against.
"""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user_id
from app.models import User
from app.release import ReleasingRoute

router = APIRouter(prefix="/api", route_class=ReleasingRoute)


class MeOut(BaseModel):
    id: uuid.UUID
    email: str | None


@router.get("/me", response_model=MeOut)
def me(user_id: uuid.UUID = Depends(get_current_user_id), db: Session = Depends(get_db)) -> MeOut:
    user = db.get(User, user_id)  # a development-header user has no row: only the id is known
    return MeOut(id=user_id, email=user.email if user else None)
