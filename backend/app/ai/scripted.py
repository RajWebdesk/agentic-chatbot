"""A fake AI that follows a script, for testing the agent loop without a real model.

A test writes down exactly what the "AI" should do at each step (ask for this tool, then
give this answer) and checks that the agent loop behaves correctly. This tests OUR code
deterministically and for free. It says nothing about how well a real model chooses tools:
that is checked later against the real model (Phase 3, Step F).
"""

from collections.abc import Mapping, Sequence
from typing import Any

from app.ai.types import (
    AIServiceError,
    ChatMessage,
    ModelResponse,
    ToolCallRequest,
)

ScriptStep = ModelResponse | AIServiceError


class ScriptExhaustedError(AssertionError):
    """The code asked the fake AI for more steps than the test scripted. That is a bug in
    the code under test (an unexpected extra AI call), so it must fail loudly."""


def text(answer: str) -> ModelResponse:
    """A script step where the AI gives its final answer."""
    return ModelResponse(text=answer)


def call_tool(name: str, arguments: str = "{}", *, call_id: str | None = None) -> ModelResponse:
    """A script step where the AI asks for one tool. `arguments` is JSON text."""
    return ModelResponse(tool_calls=(ToolCallRequest(id=call_id or f"call_{name}", name=name, arguments=arguments),))


def call_tools(*requests: ToolCallRequest) -> ModelResponse:
    """A script step where the AI asks for several tools at once."""
    return ModelResponse(tool_calls=tuple(requests))


class ScriptedAIService:
    def __init__(self, steps: Sequence[ScriptStep]) -> None:
        self._steps = list(steps)
        self.messages_seen: list[list[ChatMessage]] = []  # what the AI was sent at each step
        self.tools_offered: list[list[str]] = []  # which tool names it could see at each step

    @property
    def steps_used(self) -> int:
        return len(self.messages_seen)

    @property
    def steps_left(self) -> int:
        return len(self._steps) - len(self.messages_seen)

    def generate(
        self, messages: Sequence[ChatMessage], tools: Sequence[Mapping[str, Any]] = ()
    ) -> ModelResponse:
        index = len(self.messages_seen)
        self.messages_seen.append(list(messages))
        self.tools_offered.append([t["function"]["name"] for t in tools])
        if index >= len(self._steps):
            raise ScriptExhaustedError(
                f"The AI was called {index + 1} times but only {len(self._steps)} steps were scripted."
            )
        step = self._steps[index]
        if isinstance(step, AIServiceError):
            raise step
        return step

    def generate_reply(self, messages: Sequence[ChatMessage]) -> str:
        response = self.generate(messages)
        if response.text is None:
            raise ScriptExhaustedError("generate_reply() was used but the script step asked for a tool.")
        return response.text
