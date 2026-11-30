"""Shared types for the AI service."""

from dataclasses import dataclass
from typing import Literal

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ChatMessage:
    """One message in a conversation, in the form the AI service understands."""

    role: Role
    content: str


class AIServiceError(Exception):
    """Base class for AI failures. Messages must be safe to log (never include keys)."""


class AIConfigError(AIServiceError):
    """The AI is not configured correctly (for example, a missing API key)."""


class AITimeoutError(AIServiceError):
    """The AI provider took too long to answer."""


class AIUnavailableError(AIServiceError):
    """The AI provider could not be reached or returned an error."""
