"""Database table models.

Only a temporary test table exists for now. Real tables (projects, conversations,
messages, ...) arrive in later phases. Every project-owned table will carry a
`project_id` column from the start (see docs/DECISIONS.md, D-011).
"""

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ConnectionTest(Base):
    """Temporary table used only to prove the backend can read and write the database."""

    __tablename__ = "connection_test"

    id: Mapped[int] = mapped_column(primary_key=True)
    message: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
