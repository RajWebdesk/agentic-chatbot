"""The AI service contract.

The rest of the backend talks only to this interface. That keeps the AI provider
swappable (real OpenAI, or a fake for tests) and keeps secrets inside the service.
"""

from collections.abc import Sequence
from typing import Protocol

from app.ai.types import ChatMessage


class AIService(Protocol):
    def generate_reply(self, messages: Sequence[ChatMessage]) -> str:
        """Return the assistant's reply to a conversation.

        `messages` is the conversation so far, oldest first, ending with the
        newest user message. Raises a subclass of AIServiceError on failure.
        """
        ...
