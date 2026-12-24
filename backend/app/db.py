"""Database connection setup (SQLAlchemy)."""

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# The engine manages a pool of connections to PostgreSQL.
# pool_pre_ping checks a connection is alive before using it.
# connect_timeout makes a request fail after 5 seconds instead of hanging
# forever when the database is unreachable.
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    hide_parameters=True,  # a database error must not write customer messages or contact details into the logs
    connect_args={"connect_timeout": 5},
)

if settings.database_set_role:

    @event.listens_for(engine, "connect")
    def _switch_to_limited_role(dbapi_connection, _record) -> None:
        """Every new connection works as the limited role, so Row-Level Security applies to it (development and tests)."""
        with dbapi_connection.cursor() as cursor:
            cursor.execute(f'SET ROLE "{settings.database_set_role}"')  # name checked by the settings validator
        dbapi_connection.commit()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class for all database table models."""


def get_db() -> Iterator[Session]:
    """FastAPI dependency: gives each request its own session, closed afterwards."""
    with SessionLocal() as session:
        yield session
