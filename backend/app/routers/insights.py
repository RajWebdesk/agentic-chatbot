"""Read-only views for the dashboard: conversations, usage and the AI settings in force (Phase 7, tasks 7.8, 7.9, 7.11, 7.12).

    GET /api/projects/{id}/conversations                  newest first, 20 at a time (`limit`, and `before` = a time to page back from)
    GET /api/projects/{id}/conversations/{conversation_id}   the messages, with which tools ran
    GET /api/projects/{id}/usage?days=30                  totals and a per-day series
    GET /api/projects/{id}/ai-config                      provider, model and the settings actually used (no secrets)

Every member may read all four (owner, admin and staff: decision of 2026-12-11). They contain customers' words, so they are
never exported or logged, and every query filters by the project in the address after the caller's role is checked. A
conversation of another project is "not found". Tool ARGUMENTS and RESULTS are not shown, only which tool ran, whether it worked
and how long it took.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.access import Permission
from app.ai.model_settings import GenerationParams
from app.config import settings
from app.db import get_db
from app.deps import allowed_in_project
from app.models import ChatAttachment, Conversation, Message, ProjectSettings, SessionCustomer, ToolCall, UsageRecord, VerifiedOrder
from app.release import ReleasingRoute

router = APIRouter(prefix="/api/projects/{project_id}", route_class=ReleasingRoute)

PREVIEW_CHARS = 140


# ---------------------------------------------------------------- shapes


class Customer(BaseModel):
    """A shopper who was signed in to the Shopify store (app/shopify_identity.py)."""

    id: str
    name: str | None  # None when the store's token may not read customers
    email: str | None


class Visitor(BaseModel):
    """Who a chat belongs to: a short code per browser session, any order they proved is theirs (order number plus email or
    phone, app/order_verification.py) and, for a shopper signed in to a Shopify store, who the store says they are."""

    visitor_code: str | None = None  # empty for old development conversations made before sessions existed
    verified_orders: list[str] = []
    customer: Customer | None = None


class ConversationItem(Visitor):
    id: uuid.UUID
    status: str
    created_at: datetime
    updated_at: datetime
    message_count: int
    preview: str  # the first thing the customer wrote


class ConversationPage(BaseModel):
    conversations: list[ConversationItem]
    next_before: datetime | None  # pass as `before` for the next page; null at the end


class ToolRun(BaseModel):
    tool_name: str
    ok: bool
    error_code: str | None
    duration_ms: int


class MessageItem(BaseModel):
    id: int
    role: str
    content: str
    created_at: datetime
    tools: list[ToolRun]


class AttachmentItem(BaseModel):
    id: uuid.UUID
    message_id: int
    filename: str
    content_type: str
    size_bytes: int


class ConversationDetail(Visitor):
    id: uuid.UUID
    status: str
    created_at: datetime
    updated_at: datetime
    messages: list[MessageItem]
    attachments: list[AttachmentItem] = []


class UsageDay(BaseModel):
    day: str
    replies: int
    input_tokens: int
    output_tokens: int


class UsageSummary(BaseModel):
    days: int
    replies: int
    conversations: int
    model_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    average_latency_ms: int | None
    estimated_cost_usd: float | None  # only when the owner has set the model prices
    guard: dict[str, int]  # what the answer check did: ok, corrected, replaced, logged
    per_day: list[UsageDay]


class AIConfig(BaseModel):
    provider: str
    model: str | None
    temperature: float | None
    temperature_source: str  # "project", "platform" or "provider default"
    top_p: float | None
    top_p_source: str
    knowledge_snippets: int
    knowledge_snippets_source: str
    knowledge_cutoff: float
    knowledge_cutoff_source: str
    max_output_tokens: int
    history_messages: int
    free_key_notice: bool  # true while a free-tier key is in use: test data only


# ---------------------------------------------------------------- conversations


def _visitors(db: Session, project_id: uuid.UUID, conversations: list[Conversation]) -> dict[uuid.UUID, dict]:
    """The `Visitor` fields of each conversation. The orders are the visitor's, so each of their chats shows them."""
    sessions = {c.session_id for c in conversations if c.session_id is not None}
    orders: dict[uuid.UUID, list[str]] = {}
    for session_id, number in db.execute(
        select(VerifiedOrder.session_id, VerifiedOrder.order_number)
        .where(VerifiedOrder.project_id == project_id, VerifiedOrder.session_id.in_(sessions))
        .order_by(VerifiedOrder.verified_at, VerifiedOrder.order_number)
    ):
        orders.setdefault(session_id, []).append(number)
    customers: dict[uuid.UUID, Customer] = {}
    if settings.shopify_identity_enabled:
        for row in db.scalars(
            select(SessionCustomer).where(SessionCustomer.project_id == project_id, SessionCustomer.session_id.in_(sessions))
        ):
            customers[row.session_id] = Customer(id=row.customer_id, name=row.name, email=row.email)
    return {
        c.id: {
            # The start of the session's id. Seeing it gives no access: a session token also needs the backend's signature.
            "visitor_code": c.session_id.hex[:6].upper() if c.session_id else None,
            "verified_orders": orders.get(c.session_id, []),
            "customer": customers.get(c.session_id),
        }
        for c in conversations
    }


@router.get("/conversations", response_model=ConversationPage)
def list_conversations(
    limit: int = Query(default=20, ge=1, le=50),
    before: datetime | None = None,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> ConversationPage:
    query = select(Conversation).where(Conversation.project_id == project_id)
    if before is not None:
        query = query.where(Conversation.updated_at < before)
    rows = db.scalars(query.order_by(Conversation.updated_at.desc(), Conversation.id).limit(limit + 1)).all()
    page = rows[:limit]
    ids = [c.id for c in page]
    counts = dict(
        db.execute(
            select(Message.conversation_id, func.count()).where(Message.project_id == project_id, Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
        ).all()
    )
    first_ids = (
        select(func.min(Message.id))
        .where(Message.project_id == project_id, Message.conversation_id.in_(ids), Message.role == "user")
        .group_by(Message.conversation_id)
    )
    previews = dict(db.execute(select(Message.conversation_id, Message.content).where(Message.id.in_(first_ids))).all())
    visitors = _visitors(db, project_id, page)
    items = [
        ConversationItem(
            **visitors[c.id],
            id=c.id,
            status=c.status,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=counts.get(c.id, 0),
            preview=" ".join(previews.get(c.id, "").split())[:PREVIEW_CHARS],
        )
        for c in page
    ]
    return ConversationPage(conversations=items, next_before=page[-1].updated_at if len(rows) > limit else None)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def read_conversation(
    conversation_id: uuid.UUID,
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> ConversationDetail:
    conversation = db.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.project_id == project_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id, Message.project_id == project_id).order_by(Message.id)
    ).all()
    runs: dict[int, list[ToolRun]] = {}
    for call in db.scalars(
        select(ToolCall).where(ToolCall.conversation_id == conversation.id, ToolCall.project_id == project_id).order_by(ToolCall.message_id, ToolCall.sequence)
    ):
        runs.setdefault(call.message_id, []).append(
            ToolRun(tool_name=call.tool_name, ok=call.ok, error_code=call.error_code, duration_ms=call.duration_ms)
        )
    files = []
    if settings.attachments_enabled:
        files = db.scalars(
            select(ChatAttachment)
            .where(ChatAttachment.conversation_id == conversation.id, ChatAttachment.project_id == project_id)
            .order_by(ChatAttachment.message_id)
        ).all()
    return ConversationDetail(
        **_visitors(db, project_id, [conversation])[conversation.id],
        attachments=[
            AttachmentItem(id=f.id, message_id=f.message_id, filename=f.filename, content_type=f.content_type, size_bytes=f.size_bytes)
            for f in files
        ],
        id=conversation.id,
        status=conversation.status,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[
            MessageItem(id=m.id, role=m.role, content=m.content, created_at=m.created_at, tools=runs.get(m.id, []))
            for m in messages
        ],
    )


# ---------------------------------------------------------------- usage


@router.get("/usage", response_model=UsageSummary)
def usage(
    days: int = Query(default=30, ge=1, le=90),
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> UsageSummary:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    scope = (UsageRecord.project_id == project_id, UsageRecord.created_at >= since)
    total = db.execute(
        select(
            func.count(),
            func.count(func.distinct(UsageRecord.conversation_id)),
            func.coalesce(func.sum(UsageRecord.model_calls), 0),
            func.coalesce(func.sum(UsageRecord.tool_calls), 0),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
            func.avg(UsageRecord.latency_ms),
            func.sum(UsageRecord.estimated_cost_micros),
        ).where(*scope)
    ).one()
    guard = dict(db.execute(select(UsageRecord.guard, func.count()).where(*scope).group_by(UsageRecord.guard)).all())
    day = cast(UsageRecord.created_at, Date)
    per_day = db.execute(
        select(day, func.count(), func.sum(UsageRecord.input_tokens), func.sum(UsageRecord.output_tokens))
        .where(*scope)
        .group_by(day)
        .order_by(day)
    ).all()
    replies, conversations, model_calls, tool_calls, tokens_in, tokens_out, latency, micros = total
    return UsageSummary(
        days=days,
        replies=replies,
        conversations=conversations,
        model_calls=int(model_calls),
        tool_calls=int(tool_calls),
        input_tokens=int(tokens_in),
        output_tokens=int(tokens_out),
        average_latency_ms=None if latency is None else round(float(latency)),
        estimated_cost_usd=None if micros is None else int(micros) / 1_000_000,
        guard={"ok": 0, "corrected": 0, "replaced": 0, "logged": 0, "off": 0} | guard,
        per_day=[UsageDay(day=d.isoformat(), replies=n, input_tokens=int(i or 0), output_tokens=int(o or 0)) for d, n, i, o in per_day],
    )


# ---------------------------------------------------------------- AI settings in force


def _pick(project_value, platform_value):
    if project_value is not None:
        return project_value, "project"
    if platform_value is not None:
        return platform_value, "platform"
    return None, "provider default"


@router.get("/ai-config", response_model=AIConfig)
def ai_config(
    project_id: uuid.UUID = Depends(allowed_in_project(Permission.VIEW_PROJECT)),
    db: Session = Depends(get_db),
) -> AIConfig:
    """What the assistant uses for THIS project. Provider, model and limits belong to the whole platform and are changed in
    the server's settings file, not here; nothing secret (no key, no price) is shown."""
    own = db.get(ProjectSettings, project_id)
    platform = GenerationParams(temperature=settings.ai_temperature, top_p=settings.ai_top_p)
    temperature, temperature_source = _pick(own.ai_temperature if own else None, platform.temperature)
    top_p, top_p_source = _pick(own.ai_top_p if own else None, platform.top_p)
    snippets, snippets_source = _pick(own.knowledge_top_k if own else None, settings.knowledge_search_limit)
    cutoff, cutoff_source = _pick(own.knowledge_similarity_cutoff if own else None, settings.knowledge_min_similarity)
    provider = settings.ai_provider
    model = {"gemini": settings.gemini_model, "openai": settings.openai_model}.get(provider)
    return AIConfig(
        provider=provider,
        model=model,
        temperature=temperature,
        temperature_source=temperature_source,
        top_p=top_p,
        top_p_source=top_p_source,
        knowledge_snippets=snippets,
        knowledge_snippets_source=snippets_source,
        knowledge_cutoff=cutoff,
        knowledge_cutoff_source=cutoff_source,
        max_output_tokens=settings.ai_max_output_tokens,
        history_messages=settings.chat_history_limit,
        free_key_notice=provider == "gemini" and not settings.gemini_key_is_paid,
    )
