"""Request and response shapes for the API (validated automatically by FastAPI)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.config import settings

def _reject_nul(value: str) -> str:
    # PostgreSQL cannot store the NUL character. Refuse it here (a clean 422) instead
    # of failing later with a 500 error after the AI has already been paid for.
    if "\x00" in value:
        raise ValueError("Message contains an unsupported character")
    return value


# Leading/trailing spaces are removed, and the message must contain something.
UserMessageText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=settings.max_message_chars),
    AfterValidator(_reject_nul),
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown fields (like a project_id) are rejected

    message: UserMessageText
    # Omit to start a new conversation; send an earlier id to continue one.
    conversation_id: uuid.UUID | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    user_message: MessageOut
    assistant_message: MessageOut


class ConversationMessages(BaseModel):
    conversation_id: uuid.UUID
    messages: list[MessageOut]
