"""The AI service contract.

The rest of the backend talks only to this interface. That keeps the AI provider
swappable (real OpenAI, or a fake for tests) and keeps secrets inside the service.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from app.ai.types import ChatMessage, ModelResponse


class AIService(Protocol):
    def generate_reply(self, messages: Sequence[ChatMessage]) -> str:
        """Plain chat: return the assistant's text reply to a conversation.

        `messages` is the conversation so far, oldest first, ending with the newest user
        message. Raises a subclass of AIServiceError on failure.
        """
        ...

    def generate(
        self, messages: Sequence[ChatMessage], tools: Sequence[Mapping[str, Any]] = ()
    ) -> ModelResponse:
        """One AI step that may ask for tools.

        `tools` are tool definitions (see ToolRegistry.definitions). The answer is either
        final text or one or more ToolCallRequests; the caller (the agent loop) runs the
        tools, adds their results as "tool" messages, and calls this again. Raises a
        subclass of AIServiceError on failure.
        """
        ...
