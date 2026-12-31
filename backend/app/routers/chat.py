"""Chat endpoints: send a message, and read a conversation's history."""

import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.agent.file_reading import FILE_RULES, PHOTO_SEARCH_RULE, FileReading
from app.agent.history import fit_history
from app.agent.loop import FALLBACK_TEXT, GROUNDING_FALLBACK_TEXT, run_agent
from app.agent.reply_info import ReplyInfo, ToolRecord, build_reply_info
from app.agent.prompts import LEAK_ANSWER, PICTURE_RULE, build_system_prompt, leaks_instructions
from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.types import ChatMessage
from app.config import settings
from app.db import get_db
from app.knowledge.service import document_titles
from app.limits import check_message_allowed
from app.moderation import FLAG, MASK, mask_abuse
from app.privacy import mask_card_numbers
from app.ai.model_settings import with_project_sampling
from app.deps import get_chat_session, get_project_context
from app.models import Conversation, Message, ToolCall
from app.project_context import ProjectContext
from app.release import ReleasingRoute
from app.sessions import ResolvedSession
from app.stores.connections import project_allows_order_lookup
from app.commerce.factory import project_store_has_carts, project_store_is_shopify
from app.tools.permissions import ALL_TOOL_NAMES, CART_TOOL_NAMES, ORDER_TOOL_NAMES, PICTURE_TOOL_NAMES
from app.pictures.search import has_pictures
from app.actions import ActionService
from app.support import SupportService
from app.schemas import ActionOut, ChatRequest, ChatResponse, ConversationMessages, MessageOut, ProductCardOut, ReplyOut
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import clean_for_storage
from app.usage import build_usage_record

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", route_class=ReleasingRoute)

MAX_HISTORY_MESSAGES = 200  # the most a reopened chat shows (D-101)

# Same answer for "does not exist" and "belongs to another project", so nobody can
# discover which conversation ids exist elsewhere.
CONVERSATION_NOT_FOUND = HTTPException(status_code=404, detail="Conversation not found")


_NOTICE_TEXTS = frozenset({FALLBACK_TEXT, GROUNDING_FALLBACK_TEXT})


def _proposed_action_ids(records: list[ToolRecord]) -> list[uuid.UUID]:
    """The actions a reply's tool runs PROPOSED (request_return). Only used to look the rows up: what is shown comes from them."""
    found: list[uuid.UUID] = []
    for record in records:
        if record.ok and record.name == "request_return" and isinstance(record.data, dict):
            try:
                found.append(uuid.UUID(str(record.data.get("action_id"))))
            except ValueError:
                continue
    return found


def _support_request_ids(records: list[ToolRecord]) -> list[uuid.UUID]:
    found: list[uuid.UUID] = []
    for record in records:
        if record.ok and record.name == "request_human_help" and isinstance(record.data, dict):
            try:
                found.append(uuid.UUID(str(record.data.get("request_id"))))
            except ValueError:
                continue
    return found


def _open_actions(visitor, ids: list[uuid.UUID]) -> dict[uuid.UUID, ActionOut]:
    return {
        p.action_id: ActionOut(id=p.action_id, kind=p.kind, summary=p.summary, expires_at=p.expires_at)
        for p in ActionService().open_actions(visitor.project_id, visitor.session_id, ids)
    }


def _reply_out(info: ReplyInfo, actions: list[ActionOut] | None = None) -> ReplyOut:
    return ReplyOut(
        actions=actions or [],
        kind=info.kind.value,
        products=[ProductCardOut(**vars(card)) for card in info.products],
        error_code=info.error_code,
    )


def _conversation_exists(db: Session, visitor: ResolvedSession | ProjectContext, conversation_id: uuid.UUID) -> bool:
    """Is this conversation in the visitor's project AND the visitor's own session? (Same answer for both failures.)"""
    found = db.scalar(
        select(Conversation.id).where(
            Conversation.id == conversation_id,
            Conversation.project_id == visitor.project_id,
            Conversation.session_id == visitor.session_id,
        )
    )
    return found is not None


# A checkout link of the separate cart the backend used to make (".../cart/c/..."), bare or inside a Markdown link.
_CHAT_CART_LINK = re.compile(r"\[[^\]\n]*\]\(https?://[^\s)]*/cart/c/[^\s)]*\)|https?://[^\s)\]]*/cart/c/[^\s)\]]*")


def _drop_chat_cart_links(text: str) -> str:
    """Replace links to the old chat cart: with the shopper's own cart in use they would open a different, wrong cart."""
    return _CHAT_CART_LINK.sub("the Checkout button in the chat", text)


@dataclass(frozen=True)
class SentFile:
    """An uploaded file the assistant is answering about (routers/attachments.py)."""

    reading: FileReading
    on_save: Callable[[Session, Message, uuid.UUID], None]  # records the file, in the same transaction as the messages
    photo: str | None = None  # the picture itself, when it is one (a data URL), for searching products that look like it


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    db: Session = Depends(get_db),
    visitor: ProjectContext = Depends(get_project_context),
    ai: AIService = Depends(get_ai_service),
) -> ChatResponse:
    """Send one user message and get the assistant's reply."""
    check_message_allowed(db, visitor.project_id, visitor.session_id)  # 429 before any AI cost (D-084)
    # Card numbers are removed and abusive words hidden before the AI, the database or the response check see them (D-091).
    message = mask_abuse(mask_card_numbers(body.message))
    return take_turn(db, visitor, ai, message, body.conversation_id, sent_cart=body.browser_cart)


def take_turn(
    db: Session,
    visitor: ProjectContext,
    ai: AIService,
    message: str,
    conversation_id: uuid.UUID | None,
    *,
    sent_cart=None,
    sent_file: SentFile | None = None,
) -> ChatResponse:
    """Answer one (already counted and cleaned) customer message and save both.

    Order of work (it matters):
      1. Read recent history (only from this project).
      2. Release the database connection, then run the agent: it calls the AI, which may
         ask for tools (product search, policies...), run for THIS project only.
      3. Only if the agent produced an answer, save the user message, the reply and the
         record of every tool used, together.
    A failed AI call therefore saves nothing of the conversation, so the user can safely retry. (The message still counts
    towards the rate limits: a row with ids and a time, no text.)
    """
    # The project and the visitor come from the signed session (get_chat_session), never from the request.
    project_id = visitor.project_id
    history: list[ChatMessage] = []

    if conversation_id is not None:
        if not _conversation_exists(db, visitor, conversation_id):
            raise CONVERSATION_NOT_FOUND
        recent = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.project_id == project_id)
            .order_by(Message.id.desc())
            .limit(settings.chat_history_limit)
        ).all()
        history = fit_history(
            [ChatMessage(role=m.role, content=m.content) for m in reversed(recent)],
            settings.chat_history_max_chars,
        )

    # The store checks below open a short session of their own. Give this one back first: a request that holds one
    # connection while it waits for a second can drain the pool when many customers write at once.
    db.commit()
    # Both need the merchant's switch AND the real ability (a cart-capable store; the order-reading token).
    carts_allowed = visitor.enable_cart_tools and project_store_has_carts(project_id)
    # The shopper's own cart (sent by the widget on a Shopify storefront) replaces the separate chat cart, but only for a Shopify store.
    browser_cart = sent_cart if carts_allowed and sent_cart is not None and project_store_is_shopify(project_id) else None
    if browser_cart is not None:
        history = [ChatMessage(role=m.role, content=_drop_chat_cart_links(m.content)) for m in history]
    orders_allowed = visitor.enable_order_tools and project_allows_order_lookup(db, project_id)  # a merchant opts in by adding the order-reading token
    titles = document_titles(db, project_id=project_id) if settings.knowledge_use_uploaded_documents else []
    pictures_read = settings.picture_search_enabled and has_pictures(db, project_id)
    db.rollback()  # ends the read-only transaction so no connection is held during the AI call
    pictures_allowed = pictures_read and project_store_is_shopify(project_id)

    # The tool context and the prompt are built here, by the backend, from the resolved project and ITS settings. The
    # AI can neither see nor change them, so its tools can only reach this project's data. Every active project may
    # use all tools for now (they are read-only); choosing tools per project comes with the dashboard (Phase 7).
    tool_context = ToolContext.for_project(
        project_id,
        allowed_tools=ALL_TOOL_NAMES
        | (ORDER_TOOL_NAMES if orders_allowed else frozenset())
        | (CART_TOOL_NAMES if carts_allowed else frozenset())
        | (PICTURE_TOOL_NAMES if pictures_allowed else frozenset()),
        ai_resolver=lambda: ai,
        customer_photo=sent_file.photo if sent_file and pictures_allowed else None,
        customer_photo_text=sent_file.reading.text if sent_file and pictures_allowed else "",
        session_id=visitor.session_id,
        browser_cart=browser_cart,
        support_email=visitor.support_email,
        knowledge_limit=visitor.knowledge_top_k,
        knowledge_min_similarity=visitor.knowledge_similarity_cutoff,
    )
    started = time.perf_counter()
    agent = run_agent(
        with_project_sampling(ai, visitor.ai_temperature, visitor.ai_top_p),
        default_registry,
        tool_context,
        history,
        sent_file.reading.message_for_ai(message) if sent_file else message,
        system_prompt=build_system_prompt(
            visitor.business_name,
            assistant_name=visitor.assistant_name,
            project_instructions=visitor.project_instructions,
            carts=carts_allowed,
            orders=orders_allowed,
            website=visitor.website,
            support_email=visitor.support_email,
            greeting=visitor.greeting,
            document_titles=titles,
        )
        + (PICTURE_RULE if pictures_allowed else "")
        + (FILE_RULES if sent_file else "")
        + (PHOTO_SEARCH_RULE if tool_context.customer_photo else ""),
        file_facts=sent_file.reading.text if sent_file else "",
        store_facts="\n".join(filter(None, (visitor.website, visitor.greeting, visitor.project_instructions))),
    )
    latency_ms = round((time.perf_counter() - started) * 1000)  # the whole answer: AI and tools together
    reply_text = agent.text.replace("\x00", "")  # PostgreSQL cannot store NUL characters
    if FLAG in reply_text:  # the AI judged the message abusive: hide it all (unless the word list already hid the words) (D-092)
        reply_text = reply_text.replace(FLAG, "").strip() or "Please keep it respectful. How can I help you with the store?"
        if MASK not in message:
            message = MASK
    if browser_cart is not None:
        reply_text = _drop_chat_cart_links(reply_text)
    if leaks_instructions(reply_text):
        logger.warning("reply quoted the instructions; replaced")
        reply_text = LEAK_ANSWER
    # A reply we could not stand behind must not change the shopper's cart behind their back.
    cart_ops = [] if agent.guard == "replaced" or agent.text in _NOTICE_TEXTS else list(tool_context.cart_ops)

    if conversation_id is None:
        conversation = Conversation(project_id=project_id, session_id=visitor.session_id)
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id
    else:
        # Also marks the conversation as recently active. Zero rows means it was
        # deleted while we waited for the AI.
        touched = db.execute(
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.project_id == project_id,
                Conversation.session_id == visitor.session_id,
            )
            .values(updated_at=func.now())
        )
        if touched.rowcount == 0:
            db.rollback()
            raise CONVERSATION_NOT_FOUND

    user_row = Message(
        conversation_id=conversation_id, project_id=project_id, role="user", content=message
    )
    db.add(user_row)
    db.flush()  # the user message gets the lower id, so it sorts before the reply
    assistant_row = Message(
        conversation_id=conversation_id,
        project_id=project_id,
        role="assistant",
        content=reply_text,
    )
    db.add(assistant_row)
    db.flush()  # gives the reply its id, which the tool records point at
    if sent_file:
        sent_file.on_save(db, user_row, conversation_id)
    proposed = _proposed_action_ids(
        [ToolRecord(name=e.tool_name, ok=e.result.ok, data=e.result.data) for e in agent.executions]
    )
    ActionService().attach_conversation(project_id, visitor.session_id, proposed, conversation_id, db)
    SupportService().attach_conversation(
        project_id, visitor.session_id,
        _support_request_ids([ToolRecord(name=e.tool_name, ok=e.result.ok, data=e.result.data) for e in agent.executions]),
        conversation_id, db,
    )

    for position, execution in enumerate(agent.executions):
        db.add(
            ToolCall(
                conversation_id=conversation_id,
                project_id=project_id,
                message_id=assistant_row.id,
                sequence=position,
                tool_name=execution.tool_name,
                arguments=clean_for_storage(execution.arguments),
                ok=execution.result.ok,
                error_code=execution.result.error.code.value if execution.result.error else None,
                result=clean_for_storage(execution.result.model_dump(mode="json")),
                duration_ms=execution.duration_ms,
            )
        )
    # What this reply used (AI requests, tokens, tools, time, response-check outcome), saved with the reply (plan 3.15).
    search_usage = [u for u in tool_context.ai_usage if u is not None]  # AI calls a tool made itself (picture search)
    db.add(
        build_usage_record(
            project_id=project_id,
            conversation_id=conversation_id,
            message_id=assistant_row.id,
            model_calls=agent.model_calls + len(tool_context.ai_usage) + (sent_file.reading.model_calls if sent_file else 0),
            input_tokens=(agent.usage.input_tokens if agent.usage else 0) + sum(u.input_tokens for u in search_usage)
            + (sent_file.reading.input_tokens if sent_file else 0),
            output_tokens=(agent.usage.output_tokens if agent.usage else 0) + sum(u.output_tokens for u in search_usage)
            + (sent_file.reading.output_tokens if sent_file else 0),
            tool_calls=len(agent.executions),
            latency_ms=latency_ms,
            guard=agent.guard,
        )
    )
    db.commit()

    logger.info(
        "chat reply saved (conversation=%s, history_messages=%d, model_calls=%d, tool_calls=%d)",
        conversation_id,
        len(history),
        agent.model_calls,
        len(agent.executions),
    )
    records = [
        ToolRecord(
            name=e.tool_name,
            ok=e.result.ok,
            error_code=e.result.error.code.value if e.result.error else None,
            data=e.result.data,
        )
        for e in agent.executions
    ]
    notice = agent.guard == "replaced" or agent.text in _NOTICE_TEXTS
    assistant_out = MessageOut.model_validate(assistant_row)
    open_now = _open_actions(visitor, proposed)
    assistant_out.reply = _reply_out(build_reply_info(reply_text, records, notice=notice), list(open_now.values()))
    return ChatResponse(
        conversation_id=conversation_id,
        user_message=MessageOut.model_validate(user_row),
        assistant_message=assistant_out,
        cart_ops=cart_ops,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=ConversationMessages)
def get_messages(
    conversation_id: uuid.UUID,
    db: Session = Depends(get_db),
    visitor: ResolvedSession = Depends(get_chat_session),
) -> ConversationMessages:
    """Return the whole conversation, oldest message first. Only the session that owns it can read it."""
    project_id = visitor.project_id
    if not _conversation_exists(db, visitor, conversation_id):
        raise CONVERSATION_NOT_FOUND

    newest = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.project_id == project_id)
        .order_by(Message.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
    ).all()
    rows = list(reversed(newest))  # shown oldest first
    # Rebuild each reply's kind and product cards from the tool calls that were saved with it.
    saved_calls = db.scalars(
        select(ToolCall)
        .where(
            ToolCall.conversation_id == conversation_id, ToolCall.project_id == project_id,
            ToolCall.message_id >= (rows[0].id if rows else 0),
        )
        .order_by(ToolCall.message_id, ToolCall.sequence)
    ).all()
    records_by_message: dict[int, list[ToolRecord]] = {}
    for call in saved_calls:
        result = call.result if isinstance(call.result, dict) else {}
        data = result.get("data") if call.ok else None
        records_by_message.setdefault(call.message_id, []).append(
            ToolRecord(name=call.tool_name, ok=call.ok, error_code=call.error_code, data=data if isinstance(data, dict) else None)
        )
    db.commit()  # give the connection back first: looking up open actions uses its own (the loaded rows stay usable)
    still_open = _open_actions(
        visitor, [i for records in records_by_message.values() for i in _proposed_action_ids(records)]
    )
    messages = []
    for row in rows:
        out = MessageOut.model_validate(row)
        if row.role == "assistant":
            info = build_reply_info(
                row.content, records_by_message.get(row.id, []), notice=row.content in _NOTICE_TEXTS
            )
            out.reply = _reply_out(info, [still_open[i] for i in _proposed_action_ids(records_by_message.get(row.id, [])) if i in still_open])
        messages.append(out)
    return ConversationMessages(conversation_id=conversation_id, messages=messages)
