"""A fake AI for development and tests: no network, no cost, predictable output."""

from collections.abc import Mapping, Sequence
from typing import Any

from app.ai.types import AIServiceError, ChatMessage, ModelResponse


class FakeAIService:
    def __init__(self, error: AIServiceError | None = None) -> None:
        # If `error` is given, every call fails with it (to test error handling).
        self.error = error
        # Every conversation received, so tests can check exactly what the AI was sent.
        self.calls: list[list[ChatMessage]] = []

    def generate_reply(self, messages: Sequence[ChatMessage]) -> str:
        self.calls.append(list(messages))
        if self.error is not None:
            raise self.error

        user_messages = [m for m in messages if m.role == "user"]
        if not user_messages:
            return "[fake AI] I did not receive a question."
        return (
            f"[fake AI] You said: {user_messages[-1].content} "
            f"(I have seen {len(user_messages)} message(s) from you.)"
        )

    def generate(
        self, messages: Sequence[ChatMessage], tools: Sequence[Mapping[str, Any]] = ()
    ) -> ModelResponse:
        """This simple fake never asks for tools: it just echoes (see ScriptedAIService
        for a fake that does)."""
        return ModelResponse(text=self.generate_reply(messages))
