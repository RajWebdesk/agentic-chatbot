"""Database table models.

Every project-owned table carries a `project_id` column (docs/DECISIONS.md, D-011),
so data from different businesses can never be mixed up.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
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
        # Lets `tool_calls` point at a message together with its conversation and project.
        UniqueConstraint("id", "conversation_id", "project_id", name="uq_messages_id_conversation_project"),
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


class ToolCall(Base):
    """One tool the AI asked to run while answering a customer (the Scope's audit trail).

    Rows are written together with the user message and the assistant reply they belong
    to, and only if the whole turn succeeded.
    """

    __tablename__ = "tool_calls"
    __table_args__ = (
        # Isolation rule: a tool call must match ONE message exactly, including that
        # message's conversation and project, so it can never be attached to another
        # project's conversation. (The message in turn must match its conversation.)
        ForeignKeyConstraint(
            ["message_id", "conversation_id", "project_id"],
            ["messages.id", "messages.conversation_id", "messages.project_id"],
            ondelete="CASCADE",
            name="fk_tool_calls_message_conversation_project",
        ),
        CheckConstraint("duration_ms >= 0", name="ck_tool_calls_duration"),
        CheckConstraint("sequence >= 0", name="ck_tool_calls_sequence"),
        Index("ix_tool_calls_conversation_id_id", "conversation_id", "id"),
        Index("ix_tool_calls_message_id", "message_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # The assistant reply that these tool results helped to produce.
    message_id: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(Integer)  # order within that reply, from 0
    tool_name: Mapped[str] = mapped_column(String(100))
    # What the AI sent: a JSON object when it was valid JSON, otherwise a shortened string.
    arguments: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    ok: Mapped[bool] = mapped_column()
    error_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    result: Mapped[Any] = mapped_column(JSONB)  # the full result the AI received
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# A Shopify store address: lower-case letters, digits and hyphens, then ".myshopify.com".
# It is used to build request URLs, so it is checked here, in the application, AND by the
# database. Custom domains, paths, ports and look-alikes (x.myshopify.com.evil.com) fail.
SHOPIFY_DOMAIN_PATTERN = r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$"


class StoreConnection(Base):
    """How one project reaches its online store. The access token is stored ENCRYPTED
    (see app/security/crypto.py); the plain token never touches the database."""

    __tablename__ = "store_connections"
    __table_args__ = (
        # One store per project, and one project per store: the same shop can never feed two
        # businesses, so one business can never read another's catalogue.
        UniqueConstraint("project_id", name="uq_store_connections_project"),
        UniqueConstraint("platform", "shop_domain", name="uq_store_connections_platform_shop"),
        CheckConstraint("platform IN ('shopify')", name="ck_store_connections_platform"),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_store_connections_status"),
        CheckConstraint(
            f"platform <> 'shopify' OR shop_domain ~ '{SHOPIFY_DOMAIN_PATTERN}'",
            name="ck_store_connections_shopify_domain",
        ),
        CheckConstraint("key_version >= 1", name="ck_store_connections_key_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    platform: Mapped[str] = mapped_column(String(20))
    shop_domain: Mapped[str] = mapped_column(String(255))
    # What kind of credential this is, for example "storefront_private" (D-049).
    token_kind: Mapped[str] = mapped_column(String(30))
    encrypted_token: Mapped[str] = mapped_column(Text)
    # Which encryption key sealed the token, so keys can be rotated later.
    key_version: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
