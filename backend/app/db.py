"""Database connection setup (SQLAlchemy)."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# The engine manages a pool of connections to PostgreSQL.
# pool_pre_ping checks a connection is alive before using it.
# connect_timeout makes a request fail after 5 seconds instead of hanging
# forever when the database is unreachable.
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 5},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class for all database table models."""


def get_db() -> Iterator[Session]:
    """FastAPI dependency: gives each request its own session, closed afterwards."""
    with SessionLocal() as session:
        yield session
