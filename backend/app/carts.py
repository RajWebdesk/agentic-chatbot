"""Which store cart belongs to which visitor session (Phase 9, task 9.8; docs/PHASE9_DESIGN.md section 4).

The cart id comes from the store and is remembered here, against the visitor session the BACKEND resolved. The AI never
supplies or sees a cart id, so it can only ever reach the cart of the visitor it is talking to. A session of project A can
not hold a cart row for project B (composite foreign key), and the lookup always filters by both.
"""

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import rls
from app.models import VisitorCart


@contextmanager
def _default_scope() -> Iterator[Session]:
    from app.db import SessionLocal

    with SessionLocal() as db:
        yield db
        db.commit()


class CartStore:
    def __init__(self, scope: Callable[[], AbstractContextManager[Session]] = _default_scope) -> None:
        self._scope = scope

    def get(self, project_id: uuid.UUID, session_id: uuid.UUID) -> str | None:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            return db.scalar(
                select(VisitorCart.cart_id).where(VisitorCart.project_id == project_id, VisitorCart.session_id == session_id)
            )

    def set(self, project_id: uuid.UUID, session_id: uuid.UUID, cart_id: str) -> None:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            statement = insert(VisitorCart).values(session_id=session_id, project_id=project_id, cart_id=cart_id)
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[VisitorCart.session_id],
                    set_={"cart_id": cart_id, "updated_at": func.now()},
                    where=VisitorCart.project_id == project_id,
                )
            )

    def clear(self, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            db.execute(delete(VisitorCart).where(VisitorCart.project_id == project_id, VisitorCart.session_id == session_id))
