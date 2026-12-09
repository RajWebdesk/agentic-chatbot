"""Chat endpoints: send a message, and read a conversation's history."""

import logging
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.agent.history import fit_history
from app.agent.loop import FALLBACK_TEXT, GROUNDING_FALLBACK_TEXT, run_agent
from app.agent.reply_info import ReplyInfo, ToolRecord, build_reply_info
from app.agent.prompts import build_system_prompt
from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.types import ChatMessage
from app.config import settings
from app.db import get_db
from app.ai.model_settings import with_project_sampling
from app.deps import get_chat_session, get_project_context
from app.models import Conversation, Message, ToolCall
from app.project_context import ProjectContext
from app.sessions import ResolvedSession
from app.tools.permissions import ALL_TOOL_NAMES
from app.schemas import ChatRequest, ChatResponse, ConversationMessages, MessageOut, ProductCardOut, ReplyOut
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import clean_for_storage
from app.usage import build_usage_record

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# Same answer for "does not exist" and "belongs to another project", so nobody can
# discover which conversation ids exist elsewhere.
CONVERSATION_NOT_FOUND = HTTPException(status_code=404, detail="Conversation not found")


_NOTICE_TEXTS = frozenset({FALLBACK_TEXT, GROUNDING_FALLBACK_TEXT})


def _reply_out(info: ReplyInfo) -> ReplyOut:
    return ReplyOut(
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


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    db: Session = Depends(get_db),
    visitor: ProjectContext = Depends(get_project_context),
    ai: AIService = Depends(get_ai_service),
) -> ChatResponse:
    """Send one user message and get the assistant's reply.

    Order of work (it matters):
      1. Read recent history (only from this project).
      2. Release the database connection, then run the agent: it calls the AI, which may
         ask for tools (product search, policies...), run for THIS project only.
      3. Only if the agent produced an answer, save the user message, the reply and the
         record of every tool used, together.
    A failed AI call therefore saves nothing, so the user can safely retry.
    """
    # The project and the visitor come from the signed session (get_chat_session), never from the request.
    project_id = visitor.project_id
    conversation_id = body.conversation_id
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

    db.rollback()  # ends the read-only transaction so no connection is held during the AI call

    # The tool context and the prompt are built here, by the backend, from the resolved project and ITS settings. The
    # AI can neither see nor change them, so its tools can only reach this project's data. Every active project may
    # use all tools for now (they are read-only); choosing tools per project comes with the dashboard (Phase 7).
    tool_context = ToolContext.for_project(
        project_id,
        allowed_tools=ALL_TOOL_NAMES,
        knowledge_limit=visitor.knowledge_top_k,
        knowledge_min_similarity=visitor.knowledge_similarity_cutoff,
    )
    started = time.perf_counter()
    agent = run_agent(
        with_project_sampling(ai, visitor.ai_temperature, visitor.ai_top_p),
        default_registry,
        tool_context,
        history,
        body.message,
        system_prompt=build_system_prompt(
            visitor.business_name,
            assistant_name=visitor.assistant_name,
            project_instructions=visitor.project_instructions,
        ),
    )
    latency_ms = round((time.perf_counter() - started) * 1000)  # the whole answer: AI and tools together
    reply_text = agent.text.replace("\x00", "")  # PostgreSQL cannot store NUL characters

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
        conversation_id=conversation_id, project_id=project_id, role="user", content=body.message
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
    db.add(
        build_usage_record(
            project_id=project_id,
            conversation_id=conversation_id,
            message_id=assistant_row.id,
            model_calls=agent.model_calls,
            input_tokens=agent.usage.input_tokens if agent.usage else 0,
            output_tokens=agent.usage.output_tokens if agent.usage else 0,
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
    assistant_out.reply = _reply_out(build_reply_info(reply_text, records, notice=notice))
    return ChatResponse(
        conversation_id=conversation_id,
        user_message=MessageOut.model_validate(user_row),
        assistant_message=assistant_out,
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

    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.project_id == project_id)
        .order_by(Message.id)
    ).all()
    # Rebuild each reply's kind and product cards from the tool calls that were saved with it.
    saved_calls = db.scalars(
        select(ToolCall)
        .where(ToolCall.conversation_id == conversation_id, ToolCall.project_id == project_id)
        .order_by(ToolCall.message_id, ToolCall.sequence)
    ).all()
    records_by_message: dict[int, list[ToolRecord]] = {}
    for call in saved_calls:
        result = call.result if isinstance(call.result, dict) else {}
        data = result.get("data") if call.ok else None
        records_by_message.setdefault(call.message_id, []).append(
            ToolRecord(name=call.tool_name, ok=call.ok, error_code=call.error_code, data=data if isinstance(data, dict) else None)
        )
    messages = []
    for row in rows:
        out = MessageOut.model_validate(row)
        if row.role == "assistant":
            info = build_reply_info(
                row.content, records_by_message.get(row.id, []), notice=row.content in _NOTICE_TEXTS
            )
            out.reply = _reply_out(info)
        messages.append(out)
    return ConversationMessages(conversation_id=conversation_id, messages=messages)
