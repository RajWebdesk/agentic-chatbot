"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.client_address import is_direct_local_request
from app.config import settings
from app.db import engine, get_db
from app.errors import CatchAllErrorsMiddleware, register_error_handlers
from app.logging_setup import RequestContextMiddleware
from app.logging_setup import configure as configure_logging
from app.models import ConnectionTest
from app.pictures.scan import start_automatic_scan
from app.release import ReleasingRoute
from app.routers import actions, attachments, chat, insights, knowledge, me, projects, requests, session, store
from app.security.headers import SecurityHeadersMiddleware
from app.security.limits_http import RequestLimitsMiddleware
from app.startup_checks import enforce as enforce_safe_settings
from app.startup_checks import is_development
from app.widget_cors import WidgetCORSMiddleware

logger = logging.getLogger(__name__)


# Our own log lines (tool runs, saved replies, failures) go to the console: plain text in development, one JSON line per
# event with the request id elsewhere. Only the "app" loggers are set up, so uvicorn's and libraries' output is unchanged.
# Our logs hold event names, ids, counts and timings, never customer messages (app/logging_setup.py).
configure_logging(settings.log_format)

# Outside development the backend refuses to start with unsafe settings (app/startup_checks.py). Checked here, before the
# application object exists, so a bad deployment fails at once and loudly instead of on the first customer.
enforce_safe_settings(settings)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """The checks that need the database run once at start-up (a no-op in development). Then the automatic reading of
    product pictures starts, when it is switched on."""
    if not is_development(settings):
        with engine.connect() as connection:
            enforce_safe_settings(settings, connection)
    stop_scan = start_automatic_scan() if settings.picture_search_enabled else None
    try:
        yield
    finally:
        if stop_scan is not None:
            stop_scan()


# The interactive API pages and the schema are a development aid; they are not served to the internet.
_docs = {} if is_development(settings) else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title=settings.app_name, lifespan=lifespan, **_docs)
app.router.route_class = ReleasingRoute  # for the routes defined here, such as /health/db (app/release.py)

# Order matters: the middleware added LAST is the outermost. The catch-all must be added first
# so it sits INSIDE the CORS layer: its safe 500 answers then carry CORS headers and the browser
# shows the message instead of "could not reach the server".
app.add_middleware(CatchAllErrorsMiddleware)
# Refuses oversized bodies before they are read; inside the CORS layers so the widget can show the message.
app.add_middleware(RequestLimitsMiddleware)

# Allow the frontend (a different port) to call this API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Widget-Id", "X-Session-Token"],
    expose_headers=["X-Request-Id"],  # so the dashboard can show the id of a failed request
)

# Outermost: the three public chat paths may be called from any website (the widget); see app/widget_cors.py.
app.add_middleware(WidgetCORSMiddleware)

# Security headers on every answer, including a refused preflight (inside the request-id layer, outside everything else).
app.add_middleware(SecurityHeadersMiddleware, hsts=not is_development(settings))

# Outermost of all: every answer, including a refused preflight and a safe 500, carries a request id and gets one log line.
app.add_middleware(RequestContextMiddleware)

register_error_handlers(app)
app.include_router(actions.router)
app.include_router(attachments.router)
app.include_router(chat.router)
app.include_router(insights.router)
app.include_router(knowledge.router)
app.include_router(me.router)
app.include_router(projects.router)
app.include_router(requests.router)
app.include_router(session.router)
app.include_router(store.router)


@app.get("/health")
async def health() -> dict[str, str]:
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
def db_test(request: Request, db: Session = Depends(get_db)) -> DbTestResult:
    """Development only: writes a test record, reads it back, and counts all test records.

    Proves the backend can read and write the database (Phase 1 completion criteria).
    """
    if settings.environment != "development" or not is_direct_local_request(request):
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
