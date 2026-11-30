"""Database table models.

Every project-owned table carries a `project_id` column (docs/DECISIONS.md, D-011),
so data from different businesses can never be mixed up.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# TEMPORARY (until Phase 6): every chat belongs to this single built-in project.
# The migration that creates the `projects` table inserts it. Phase 6 replaces this
# with real project resolution from the widget/session.
DEFAULT_PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

# Allowed values for messages.role. Phase 3 will add "tool" for tool results.
MESSAGE_ROLES = ("user", "assistant")


class ConnectionTest(Base):
    """Temporary table used only to prove the backend can read and write the database."""

    __tablename__ = "connection_test"

    id: Mapped[int] = mapped_column(primary_key=True)
    message: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Project(Base):
    """A business using the platform. Everything else belongs to one project."""

    __tablename__ = "projects"

    # Random UUIDs cannot be guessed or counted, unlike 1, 2, 3...
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        # Lets `messages` point at (id, project_id) together, so a message can never
        # belong to a different project than its conversation.
        UniqueConstraint("id", "project_id", name="uq_conversations_id_project"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_conversations_status"),
        Index("ix_conversations_project_updated", "project_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    status: Mapped[str] = mapped_column(String(20), server_default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Updated whenever a message is added; used to sort conversations.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # Composite foreign key: (conversation_id, project_id) must match one
        # conversation exactly. The database itself enforces project isolation here.
        ForeignKeyConstraint(
            ["conversation_id", "project_id"],
            ["conversations.id", "conversations.project_id"],
            ondelete="CASCADE",
            name="fk_messages_conversation_project",
        ),
        CheckConstraint(
            "role IN ('user', 'assistant')", name="ck_messages_role"
        ),
        Index("ix_messages_conversation_id_id", "conversation_id", "id"),
    )

    # Increasing numbers keep messages in the order they were written.
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
