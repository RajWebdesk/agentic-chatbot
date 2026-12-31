"""Shared types for the AI service."""

from dataclasses import dataclass
from typing import Any, Literal

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True)
class ToolCallRequest:
    """The AI asking the backend to run one tool. It is only a REQUEST: the backend
    decides whether and how to run it (see app/tools/executor.py)."""

    id: str  # lets the answer be matched to this request
    name: str
    arguments: str  # JSON text exactly as the AI wrote it; NOT yet validated
    # Opaque extra data some providers attach to a tool request and require back, unchanged,
    # when the conversation continues (Gemini 3 sends a "thought signature" here and rejects
    # the next step without it). We never read it; we only hand it back.
    provider_data: dict[str, Any] | None = None


@dataclass(frozen=True)
class ChatMessage:
    """One message in a conversation, in the form the AI service understands.

    Ordinary chat uses role "user" or "assistant" with `content`. Tool use adds two kinds:
      * an "assistant" message that carries `tool_calls` (its content may be empty), and
      * a "tool" message holding one tool's result, with the `tool_call_id` it answers.
    """

    role: Role
    content: str
    tool_calls: tuple[ToolCallRequest, ...] = ()
    tool_call_id: str | None = None
    # A picture sent with a "user" message, as a data URL (app/agent/file_reading.py).
    image: str | None = None
    # Further pictures in the same message, after `image` (comparing a customer's photo with products).
    more_images: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.role == "tool" and not self.tool_call_id:
            raise ValueError("A tool message needs the tool_call_id it answers.")
        if self.role != "tool" and self.tool_call_id is not None:
            raise ValueError("Only a tool message may have a tool_call_id.")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("Only an assistant message may carry tool calls.")
        if (self.image or self.more_images) and self.role != "user":
            raise ValueError("Only a user message may carry a picture.")
        if self.more_images and not self.image:
            raise ValueError("more_images only follows a first picture.")


@dataclass(frozen=True)
class TokenUsage:
    """How much the AI read and wrote. Tokens are what the provider charges for."""

    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    """What the AI answered: final text, tool requests, or both."""

    text: str | None = None
    tool_calls: tuple[ToolCallRequest, ...] = ()
    usage: TokenUsage | None = None
    # True if the AI hit the reply-length limit, so text (or tool arguments) may be cut off.
    truncated: bool = False

    def __post_init__(self) -> None:
        if not self.tool_calls and not (self.text and self.text.strip()):
            raise ValueError("A model response needs text or at least one tool call.")


class AIServiceError(Exception):
    """Base class for AI failures. Messages must be safe to log (never include keys)."""


class AIConfigError(AIServiceError):
    """The AI is not configured correctly (for example, a missing API key)."""


class AITimeoutError(AIServiceError):
    """The AI provider took too long to answer."""


class AIUnavailableError(AIServiceError):
    """The AI provider could not be reached or returned an error."""
