"""Database table models.

Every project-owned table carries a `project_id` column (docs/DECISIONS.md, D-011),
so data from different businesses can never be mixed up.
"""

import secrets
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.db_types import Vector

# TEMPORARY (until Phase 6): every chat belongs to this single built-in project.
# The migration that creates the `projects` table inserts it. Phase 6 replaces this
# with real project resolution from the widget/session.
DEFAULT_PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

def new_widget_id() -> str:
    """A fresh public widget id: 'wid_' plus 22 random URL-safe characters (128 bits)."""
    return "wid_" + secrets.token_urlsafe(16)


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
    # Public, unguessable identifier that the website widget will send (Phase 6, task 6.4).
    # Safe to show in a browser: it names a project but grants nothing by itself.
    public_widget_id: Mapped[str] = mapped_column(String(64), unique=True, default=new_widget_id)
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # The `users.id` of whoever created it (empty for projects made by an operator script), for the limits per account.
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended')", name="ck_projects_status"),
        Index("ix_projects_created_by", "created_by"),
    )


class ProjectSettings(Base):
    """One row per project: business details and per-project choices (Phase 6, task 6.3).

    An empty (NULL) value means "use the platform default" (the value from the .env file).
    `project_instructions` is added to the assistant's prompt BELOW the platform's security
    rules, never instead of them.
    """

    __tablename__ = "project_settings"
    __table_args__ = (
        CheckConstraint("ai_temperature IS NULL OR (ai_temperature >= 0 AND ai_temperature <= 2)", name="ck_project_settings_temperature"),
        CheckConstraint("ai_top_p IS NULL OR (ai_top_p > 0 AND ai_top_p <= 1)", name="ck_project_settings_top_p"),
        CheckConstraint(
            "knowledge_similarity_cutoff IS NULL OR (knowledge_similarity_cutoff >= 0 AND knowledge_similarity_cutoff <= 1)",
            name="ck_project_settings_cutoff",
        ),
        CheckConstraint("knowledge_top_k IS NULL OR (knowledge_top_k >= 1 AND knowledge_top_k <= 20)", name="ck_project_settings_top_k"),
        CheckConstraint("project_instructions IS NULL OR char_length(project_instructions) <= 2000", name="ck_project_settings_instructions"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    business_name: Mapped[str | None] = mapped_column(String(200))
    support_email: Mapped[str | None] = mapped_column(String(254))
    chatbot_name: Mapped[str | None] = mapped_column(String(80))
    greeting: Mapped[str | None] = mapped_column(String(500))
    project_instructions: Mapped[str | None] = mapped_column(Text)
    ai_temperature: Mapped[float | None] = mapped_column(Float)
    ai_top_p: Mapped[float | None] = mapped_column(Float)
    knowledge_similarity_cutoff: Mapped[float | None] = mapped_column(Float)
    knowledge_top_k: Mapped[int | None] = mapped_column(Integer)
    # The merchant opts in to the assistant using these tools (Phase 9, D-085). Off by default for every project.
    enable_order_tools: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    enable_cart_tools: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectOrigin(Base):
    """A website allowed to use a project's widget (Phase 6, task 6.5).

    Unique inside one project only: a widget is found by its widget id AND the website, so two projects may list the
    same website and nobody can reserve someone else's.
    Stored in normal form: lower-case scheme, host and optional port, no path.
    """

    __tablename__ = "project_origins"
    __table_args__ = (
        CheckConstraint(r"origin ~ '^https?://[^/\s]+$'", name="ck_project_origins_form"),
        CheckConstraint("origin = lower(origin)", name="ck_project_origins_lowercase"),
        UniqueConstraint("project_id", "origin", name="uq_project_origins_project_origin"),
        Index("ix_project_origins_project", "project_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Roles for project members (Phase 6, task 6.10). The permissions of each role are in
# docs/PHASE6_DESIGN.md and are enforced by backend code, not by the AI.
MEMBER_ROLES = ("owner", "admin", "staff")


class User(Base):
    """A dashboard user (Phase 7, D-082). Login itself is Neon Auth's job; this row only maps the Neon Auth user to OUR id.

    `project_members.user_id` holds this `id`. It has no foreign key on purpose: development and test users made with the
    development-only header have no row here. The email is the one Neon Auth reports; nothing else about the person is kept.
    """

    __tablename__ = "users"
    __table_args__ = (Index("ix_users_email_lower", func.lower(text("email"))),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    # The sign-in provider's id for this person. The column keeps its first name (from Clerk) so no data has to move.
    auth_user_id: Mapped[str] = mapped_column("clerk_user_id", String(100), unique=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectMember(Base):
    """A person who may manage a project. `user_id` is a `users.id` (no foreign key; see `User`)."""

    __tablename__ = "project_members"
    __table_args__ = (CheckConstraint("role IN ('owner', 'admin', 'staff')", name="ck_project_members_role"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectInvite(Base):
    """An open invitation to join a project (Phase 7, task 7.10). Deleted when accepted or cancelled; unusable after `expires_at`.

    It is matched at sign-in by the person's VERIFIED email (`app/invites.py`). `invited_by` is a `users.id` (or a development
    id), with no foreign key, like `project_members.user_id`.
    """

    __tablename__ = "project_invites"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'admin', 'staff')", name="ck_project_invites_role"),
        CheckConstraint("expires_at > created_at", name="ck_project_invites_expiry"),
        Index("uq_project_invites_project_email", "project_id", func.lower(text("email")), unique=True),
        Index("ix_project_invites_email", func.lower(text("email"))),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(20))
    invited_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class VisitorSession(Base):
    """One anonymous visitor of one project's widget (Phase 6, task 6.13, D-073).

    The visitor holds a signed token naming this row (`app/sessions.py`). The row says which project the visitor
    belongs to, so the project always comes from here and never from the request. Conversations belong to a
    session, so one visitor cannot read another's conversation by guessing its id.
    """

    __tablename__ = "visitor_sessions"
    __table_args__ = (
        # Lets `conversations` point at (id, project_id) together: a conversation cannot be attached to a
        # session of another project.
        UniqueConstraint("id", "project_id", name="uq_visitor_sessions_id_project"),
        CheckConstraint("expires_at > created_at", name="ck_visitor_sessions_expiry"),
        Index("ix_visitor_sessions_project", "project_id"),
        Index("ix_visitor_sessions_client", "project_id", "client_hash", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    # The website that created the session (empty only for sessions made without a browser, in development/tests).
    origin: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A keyed one-way label of the visitor's network address (never the address; app/client_address.py), for per-address limits.
    client_hash: Mapped[str | None] = mapped_column(String(64))


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        # Lets `messages` point at (id, project_id) together, so a message can never
        # belong to a different project than its conversation.
        UniqueConstraint("id", "project_id", name="uq_conversations_id_project"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_conversations_status"),
        # A conversation belongs to a visitor session OF THE SAME PROJECT (the database refuses anything else).
        # Empty for the old development conversations made before sessions existed.
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_conversations_session_project",
        ),
        Index("ix_conversations_project_updated", "project_id", "updated_at"),
        Index("ix_conversations_session", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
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
# A Magento store's public host name (Phase 9, step 7): dot-separated labels, last one starts with a letter. Never an IP address.
# The full rules, including names that only exist inside a network, are in app/commerce/magento/network.py.
MAGENTO_HOST_PATTERN = r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,23}$"


class StoreConnection(Base):
    """How one project reaches its online store. The access token is stored ENCRYPTED
    (see app/security/crypto.py); the plain token never touches the database."""

    __tablename__ = "store_connections"
    __table_args__ = (
        # One store per project, and one project per store: the same shop can never feed two
        # businesses, so one business can never read another's catalogue.
        UniqueConstraint("project_id", name="uq_store_connections_project"),
        UniqueConstraint("platform", "shop_domain", name="uq_store_connections_platform_shop"),
        CheckConstraint("platform IN ('shopify', 'bigcommerce', 'magento')", name="ck_store_connections_platform"),
        CheckConstraint(
            f"platform <> 'magento' OR (shop_domain ~ '{MAGENTO_HOST_PATTERN}' AND length(shop_domain) <= 253)",
            name="ck_store_connections_magento_host",
        ),
        CheckConstraint(
            "platform <> 'bigcommerce' OR shop_domain ~ '^[a-z0-9]{3,20}$'", name="ck_store_connections_bigcommerce_hash"
        ),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_store_connections_status"),
        CheckConstraint(
            f"platform <> 'shopify' OR shop_domain ~ '{SHOPIFY_DOMAIN_PATTERN}'",
            name="ck_store_connections_shopify_domain",
        ),
        CheckConstraint("key_version >= 1", name="ck_store_connections_key_version"),
        CheckConstraint(
            "(admin_encrypted_token IS NULL) = (admin_key_version IS NULL)",
            name="ck_store_connections_admin_token_pair",
        ),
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
    # A SECOND credential (Phase 9, D-085): the Admin API token allowed to read orders. Optional; without it the project's
    # store cannot look up orders. Sealed like the first token but under its own label.
    admin_encrypted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_key_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    admin_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OrderLookupAttempt(Base):
    """One try at proving ownership of an order (Phase 9, D-085). Holds NO order number, email or phone: only a one-way
    hash of the number, so the backend can count tries and different orders tried without keeping what was typed."""

    __tablename__ = "order_lookup_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_order_lookup_attempts_session_project",
            ondelete="CASCADE",
        ),
        Index("ix_order_lookup_attempts_session_time", "project_id", "session_id", "created_at"),
        Index("ix_order_lookup_attempts_project_time", "project_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    order_hash: Mapped[str] = mapped_column(String(64))
    ok: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatAttempt(Base):
    """One chat message that was let through to the AI: ids and a time, never text. The rate limits count these
    (app/limits.py), and they are written before the AI is asked."""

    __tablename__ = "chat_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_chat_attempts_session_project",
            ondelete="CASCADE",
        ),
        Index("ix_chat_attempts_project", "project_id", "created_at"),
        Index("ix_chat_attempts_session", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VisitorCart(Base):
    """Which store cart belongs to which visitor session (Phase 9, D-085). The cart id can be a bearer secret on the
    platform, so it lives only here: never given to the AI or the browser. The store holds the contents."""

    __tablename__ = "visitor_carts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_visitor_carts_session_project",
            ondelete="CASCADE",
        ),
        Index("ix_visitor_carts_project", "project_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    cart_id: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShopifyIdentity(Base):
    """The client secret of the store's Shopify app, ENCRYPTED: it checks Shopify's signature on "who is signed in" (D-106)."""

    __tablename__ = "shopify_identity"
    __table_args__ = (CheckConstraint("key_version >= 1", name="ck_shopify_identity_key_version"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    encrypted_secret: Mapped[str] = mapped_column(Text)
    key_version: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last correctly signed request


class SessionCustomer(Base):
    """The signed-in store customer behind a visitor session (D-106). For the owner's dashboard only: never given to the AI."""

    __tablename__ = "session_customers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_session_customers_session_project",
            ondelete="CASCADE",
        ),
        Index("ix_session_customers_project", "project_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    customer_id: Mapped[str] = mapped_column(String(20))
    name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VerifiedOrder(Base):
    """This visitor session proved it owns this order (Phase 9, D-085). The proof (order number plus email or phone) is
    checked by the backend and never stored; this row only says that it passed, and when."""

    __tablename__ = "verified_orders"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_verified_orders_session_project",
            ondelete="CASCADE",
        ),
        Index("ix_verified_orders_project", "project_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    order_number: Mapped[str] = mapped_column(String(40), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


PENDING_ACTION_STATUSES = ("pending", "executing", "executed", "failed", "refused", "cancelled", "expired")


class PendingAction(Base):
    """A sensitive action the assistant PROPOSED (Phase 9, D-085). Only the customer's Confirm button moves it on."""

    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'executing', 'executed', 'failed', 'refused', 'cancelled', 'expired')",
            name="ck_pending_actions_status",
        ),
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_pending_actions_session_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "project_id"],
            ["conversations.id", "conversations.project_id"],
            name="fk_pending_actions_conversation_project",
            ondelete="CASCADE",
        ),
        Index("ix_pending_actions_project_status", "project_id", "status", "created_at"),
        Index("ix_pending_actions_session", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    kind: Mapped[str] = mapped_column(String(40))
    order_number: Mapped[str] = mapped_column(String(40))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    params_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    history: Mapped[list[Any]] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Staff mark an executed request as reviewed (dashboard). reviewed_by is a user id, with no foreign key on purpose.
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class SupportRequest(Base):
    """A customer asked for a human (Phase 9, task 9.10). Shown in the dashboard; nothing is sent by email yet."""

    __tablename__ = "support_requests"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'handled')", name="ck_support_requests_status"),
        CheckConstraint("(status = 'handled') = (handled_at IS NOT NULL)", name="ck_support_requests_handled_pair"),
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_support_requests_session_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "project_id"],
            ["conversations.id", "conversations.project_id"],
            name="fk_support_requests_conversation_project",
            ondelete="CASCADE",
        ),
        Index("ix_support_requests_project_status", "project_id", "status", "created_at"),
        Index("ix_support_requests_session", "session_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handled_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class ChatAttachment(Base):
    """A file a customer sent in the chat for the team to check (app/attachments.py). The AI never reads it."""

    __tablename__ = "chat_attachments"
    __table_args__ = (
        CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp', 'application/pdf', "
            "'application/vnd.openxmlformats-officedocument.wordprocessingml.document')",
            name="ck_chat_attachments_content_type",
        ),
        CheckConstraint("size_bytes > 0", name="ck_chat_attachments_size"),
        CheckConstraint("stored_in IN ('local', 's3')", name="ck_chat_attachments_stored_in"),
        ForeignKeyConstraint(
            ["session_id", "project_id"],
            ["visitor_sessions.id", "visitor_sessions.project_id"],
            name="fk_chat_attachments_session_project",
            ondelete="CASCADE",
        ),
        # The message that announces the file, with its conversation and project: all three must match.
        ForeignKeyConstraint(
            ["message_id", "conversation_id", "project_id"],
            ["messages.id", "messages.conversation_id", "messages.project_id"],
            name="fk_chat_attachments_message_conversation_project",
            ondelete="CASCADE",
        ),
        Index("ix_chat_attachments_project_created", "project_id", "created_at"),
        Index("ix_chat_attachments_conversation", "conversation_id"),
        Index("ix_chat_attachments_session", "session_id", "created_at"),
        Index("ix_chat_attachments_message", "message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    message_id: Mapped[int] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(String(200))  # cleaned; the extension matches what the bytes really are
    content_type: Mapped[str] = mapped_column(String(100))  # decided from the bytes, never from what the browser claimed
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(200))
    stored_in: Mapped[str] = mapped_column(String(10))  # which file store holds it, so clean-up never "deletes" from the wrong one
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# The number of values in one embedding. The column size is fixed in the database, so it must
# match what the embedding model returns (we ask Gemini for exactly this many, D-057).
EMBEDDING_DIMENSIONS = 768

KNOWLEDGE_DOCUMENT_KINDS = ("txt", "pdf", "docx")
KNOWLEDGE_DOCUMENT_STATUSES = ("processing", "ready", "failed")


class KnowledgeDocument(Base):
    """A file a business uploaded to teach the assistant (policies, FAQs, guides)."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        # Lets `knowledge_chunks` point at (id, project_id) together, so a piece of text can
        # never belong to a different project than its document.
        UniqueConstraint("id", "project_id", name="uq_knowledge_documents_id_project"),
        # The same file content cannot be uploaded twice into one project.
        UniqueConstraint("project_id", "content_sha256", name="uq_knowledge_documents_project_content"),
        CheckConstraint("kind IN ('txt', 'pdf', 'docx')", name="ck_knowledge_documents_kind"),
        CheckConstraint(
            "status IN ('processing', 'ready', 'failed')", name="ck_knowledge_documents_status"
        ),
        CheckConstraint("size_bytes >= 0", name="ck_knowledge_documents_size"),
        CheckConstraint("chunk_count >= 0", name="ck_knowledge_documents_chunk_count"),
        Index("ix_knowledge_documents_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    filename: Mapped[str] = mapped_column(String(120))  # cleaned name, never a path
    title: Mapped[str] = mapped_column(String(200))  # shown in source references
    kind: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), server_default="processing")
    # Set when status is 'failed': a stable code and a message that is safe to show.
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(300))
    chunk_count: Mapped[int] = mapped_column(Integer, server_default="0")
    # Which model made the embeddings, so documents can be re-processed after a model change.
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    # Where the original file is kept (a key inside the storage folder, never a full path).
    storage_key: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class KnowledgeChunk(Base):
    """One searchable piece of a document, with its embedding."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        # Composite foreign key: the chunk's project must be its document's project.
        # Deleting a document deletes its chunks.
        ForeignKeyConstraint(
            ["document_id", "project_id"],
            ["knowledge_documents.id", "knowledge_documents.project_id"],
            ondelete="CASCADE",
            name="fk_knowledge_chunks_document_project",
        ),
        UniqueConstraint("document_id", "chunk_index", name="uq_knowledge_chunks_document_index"),
        CheckConstraint("chunk_index >= 0", name="ck_knowledge_chunks_index"),
        # Every search filters by project first. No vector index yet: exact search inside one
        # project is fast at this size and always correct (an approximate index can return too
        # few rows when combined with a project filter).
        Index("ix_knowledge_chunks_project_document", "project_id", "document_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    chunk_index: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str | None] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


USAGE_GUARD_STATES = ("off", "ok", "corrected", "replaced", "logged")


class UsageRecord(Base):
    """What one assistant reply used: AI calls, tokens, tools and time (Scope V2 section 11, plan 3.15).

    One row per assistant reply. It hangs off the reply with the same composite foreign key as `tool_calls`,
    so a usage record can never be filed under another project than its message.
    """

    __tablename__ = "usage_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["message_id", "conversation_id", "project_id"],
            ["messages.id", "messages.conversation_id", "messages.project_id"],
            ondelete="CASCADE",
            name="fk_usage_records_message_conversation_project",
        ),
        UniqueConstraint("message_id", name="uq_usage_records_message"),
        CheckConstraint(
            "model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0 AND tool_calls >= 0 AND latency_ms >= 0",
            name="ck_usage_records_counts",
        ),
        CheckConstraint(
            "guard IN ('off', 'ok', 'corrected', 'replaced', 'logged')", name="ck_usage_records_guard"
        ),
        CheckConstraint(
            "estimated_cost_micros IS NULL OR estimated_cost_micros >= 0", name="ck_usage_records_cost"
        ),
        # Usage is always read per project and period.
        Index("ix_usage_records_project_created", "project_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    message_id: Mapped[int] = mapped_column(BigInteger)  # the assistant reply this belongs to
    provider: Mapped[str] = mapped_column(String(20))  # "gemini", "openai" or "fake"
    model: Mapped[str] = mapped_column(String(100))
    model_calls: Mapped[int] = mapped_column(Integer)  # AI requests made for this reply (tool rounds, corrections)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    tool_calls: Mapped[int] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)  # the whole answer, AI and tools together
    guard: Mapped[str] = mapped_column(String(10))  # what the response check did (D-067's sibling: plan 3.13)
    # Millionths of a US dollar, only when AI_INPUT_PRICE_PER_MILLION_TOKENS and AI_OUTPUT_PRICE_PER_MILLION_TOKENS
    # are set: prices are the owner's input, never guessed.
    estimated_cost_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
