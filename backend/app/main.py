"""FastAPI application entry point."""

import logging
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.errors import CatchAllErrorsMiddleware, register_error_handlers
from app.models import ConnectionTest
from app.routers import actions, chat, insights, knowledge, me, projects, requests, session, store
from app.widget_cors import WidgetCORSMiddleware

logger = logging.getLogger(__name__)


def _configure_app_logging() -> None:
    """Show our own log lines (tool runs, saved replies, failures) in the server console.

    Only the "app" loggers are set up, so uvicorn's and libraries' output is unchanged.
    Our logs hold event names, ids, counts and timings, never customer messages.
    """
    app_logger = logging.getLogger("app")
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)


_configure_app_logging()

app = FastAPI(title=settings.app_name)

# Order matters: the middleware added LAST is the outermost. The catch-all must be added first
# so it sits INSIDE the CORS layer: its safe 500 answers then carry CORS headers and the browser
# shows the message instead of "could not reach the server".
app.add_middleware(CatchAllErrorsMiddleware)

# Allow the frontend (a different port) to call this API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Widget-Id", "X-Session-Token"],
)

# Outermost: the three public chat paths may be called from any website (the widget); see app/widget_cors.py.
app.add_middleware(WidgetCORSMiddleware)

register_error_handlers(app)
app.include_router(actions.router)
app.include_router(chat.router)
app.include_router(insights.router)
app.include_router(knowledge.router)
app.include_router(me.router)
app.include_router(projects.router)
app.include_router(requests.router)
app.include_router(session.router)
app.include_router(store.router)


@app.get("/health")
def health() -> dict[str, str]:
    """Basic health check: confirms the backend is running."""
    return {"status": "ok", "environment": settings.environment}


@app.get("/health/db")
def health_db(db: Session = Depends(get_db)) -> dict[str, str]:
    """Database health check: confirms the backend can talk to PostgreSQL and pgvector is on."""
    try:
        db.execute(text("SELECT 1"))
        has_vector = db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        ).scalar()
    except Exception as exc:
        # Do not leak connection details to the caller; log the real error server-side.
        logger.exception("Database health check failed")
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok", "pgvector": "enabled" if has_vector else "missing"}


class TestRecord(BaseModel):
    id: int
    message: str
    created_at: datetime


class DbTestResult(BaseModel):
    written: TestRecord
    read_back: TestRecord
    total_records: int


@app.post("/dev/db-test", response_model=DbTestResult)
def db_test(db: Session = Depends(get_db)) -> DbTestResult:
    """Development only: writes a test record, reads it back, and counts all test records.

    Proves the backend can read and write the database (Phase 1 completion criteria).
    """
    if settings.environment != "development":
        raise HTTPException(status_code=404, detail="Not found")

    record = ConnectionTest(message="Hello from the backend")
    db.add(record)
    db.commit()

    read_back = db.get(ConnectionTest, record.id)
    total = db.scalar(select(func.count()).select_from(ConnectionTest))
    return DbTestResult(
        written=TestRecord.model_validate(record, from_attributes=True),
        read_back=TestRecord.model_validate(read_back, from_attributes=True),
        total_records=total or 0,
    )
