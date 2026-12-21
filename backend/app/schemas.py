"""Request and response shapes for the API (validated automatically by FastAPI)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.browser_cart import BrowserCart, CartOp
from app.config import settings
from app.validators import reject_nul

# Leading/trailing spaces are removed, and the message must contain something.
UserMessageText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=settings.max_message_chars),
    AfterValidator(reject_nul),
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown fields (like a project_id) are rejected

    message: UserMessageText
    # Omit to start a new conversation; send an earlier id to continue one.
    conversation_id: uuid.UUID | None = None
    # The shopper's own cart as the store's page shows it (Shopify storefronts only; docs/BROWSER_CART_DESIGN.md). Untrusted.
    browser_cart: BrowserCart | None = None


class ProductCardOut(BaseModel):
    """A product the assistant named, with facts from the store (never from the AI): price, stock and link."""

    id: str
    title: str
    price_display: str
    in_stock: bool
    url: str
    image_url: str | None = None


class ActionOut(BaseModel):
    """A proposed action waiting for the customer's button. Built from the stored pending action, never from the AI's words."""

    id: uuid.UUID
    kind: str
    summary: str
    expires_at: datetime


class ActionResultOut(BaseModel):
    status: Literal["executed", "cancelled", "expired", "refused", "failed", "executing", "closed"]
    message: str
    already: bool = False


class ReplyOut(BaseModel):
    """What kind of reply this is and the data that goes with it (plan task 3.12, app/agent/reply_info.py)."""

    kind: Literal["answer", "clarification", "product_results", "tool_failure", "notice", "action_outcome"]
    products: list[ProductCardOut] = []
    error_code: str | None = None  # for tool_failure
    actions: list[ActionOut] = []  # proposed actions waiting for the customer to press Confirm or Cancel


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    reply: ReplyOut | None = None  # only on assistant messages


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    user_message: MessageOut
    assistant_message: MessageOut
    # Cart operations for the widget to run on the shopper's own cart now. Never saved: reloading a chat does not repeat them.
    cart_ops: list[CartOp] = []


class ConversationMessages(BaseModel):
    conversation_id: uuid.UUID
    messages: list[MessageOut]


class KnowledgeDocumentOut(BaseModel):
    """A knowledge document as shown to the business. No file paths, hashes or storage keys."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    title: str
    kind: Literal["txt", "pdf", "docx"]
    size_bytes: int
    status: Literal["processing", "ready", "failed"]
    chunk_count: int
    created_at: datetime


class KnowledgeDocumentList(BaseModel):
    documents: list[KnowledgeDocumentOut]
