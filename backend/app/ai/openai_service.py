"""The real AI service, backed by the OpenAI API.

This is the ONLY file that imports the `openai` library. The API key stays inside
the client created here: it is never logged, returned or put in error messages.
"""

import logging
from collections.abc import Mapping, Sequence
from typing import Any

import openai

from app.ai.prompts import BASIC_SYSTEM_PROMPT
from app.ai.types import (
    AIConfigError,
    AIServiceError,
    AITimeoutError,
    AIUnavailableError,
    ChatMessage,
    ModelResponse,
    TokenUsage,
    ToolCallRequest,
)

logger = logging.getLogger(__name__)


def _to_openai_message(message: ChatMessage) -> dict[str, Any]:
    """Convert our message into the shape OpenAI expects."""
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    if message.role == "assistant" and message.tool_calls:
        return {
            "role": "assistant",
            "content": message.content or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in message.tool_calls
            ],
        }
    return {"role": message.role, "content": message.content}


class OpenAIService:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_output_tokens: int,
        client: openai.OpenAI | None = None,
    ) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens
        # `client` can be injected in tests (with a fake network). max_retries=1 keeps
        # worst-case waiting time and cost low.
        self.client = client or openai.OpenAI(
            api_key=api_key, timeout=timeout_seconds, max_retries=1
        )

    def generate_reply(self, messages: Sequence[ChatMessage]) -> str:
        response = self.generate(messages)
        # With no tools offered the AI can only answer in text; a tool request here would
        # be a provider anomaly, so treat it as a failed request rather than guessing.
        if response.text is None:
            raise AIUnavailableError("The AI returned an unexpected reply.")
        return response.text

    def generate(
        self, messages: Sequence[ChatMessage], tools: Sequence[Mapping[str, Any]] = ()
    ) -> ModelResponse:
        payload = [_to_openai_message(m) for m in messages]
        if not any(m.role == "system" for m in messages):
            payload.insert(0, {"role": "system", "content": BASIC_SYSTEM_PROMPT})

        request: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "max_completion_tokens": self.max_output_tokens,
            "store": False,  # ask OpenAI not to keep these conversations for its own use
        }
        if tools:
            request["tools"] = [dict(tool) for tool in tools]

        return self._parse(self._send(request))

    def _send(self, request: dict[str, Any]) -> Any:
        """Call OpenAI and turn every kind of failure into one of our own errors."""
        try:
            return self.client.chat.completions.create(**request)
        except openai.APITimeoutError as exc:  # must come before APIConnectionError
            logger.warning("OpenAI request timed out")
            raise AITimeoutError("The AI took too long to answer.") from exc
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            logger.error("OpenAI rejected our credentials (status %s)", exc.status_code)
            raise AIConfigError("The AI credentials were rejected.") from exc
        except openai.RateLimitError as exc:
            logger.warning("OpenAI rate limit or quota reached")
            raise AIUnavailableError("The AI is busy or out of quota.") from exc
        except openai.APIConnectionError as exc:
            logger.warning("Could not connect to OpenAI")
            raise AIUnavailableError("Could not reach the AI.") from exc
        except openai.APIStatusError as exc:
            logger.error("OpenAI returned an error (status %s)", exc.status_code)
            raise AIUnavailableError("The AI returned an error.") from exc
        except openai.OpenAIError as exc:
            # Log only the error type: messages from some errors can echo parts of the key.
            logger.error("Unexpected OpenAI library error: %s", type(exc).__name__)
            raise AIServiceError("The AI request failed.") from exc

    @staticmethod
    def _parse(response: Any) -> ModelResponse:
        if not response.choices:
            logger.warning("OpenAI returned no choices")
            raise AIUnavailableError("The AI returned an empty reply.")
        choice = response.choices[0]
        message = choice.message

        calls: list[ToolCallRequest] = []
        for call in message.tool_calls or []:
            function = getattr(call, "function", None)  # other kinds of tool call are ignored
            if function is not None and call.id and function.name:
                calls.append(
                    ToolCallRequest(id=call.id, name=function.name, arguments=function.arguments or "{}")
                )

        text = (message.content or "").strip() or None
        if not calls and text is None:
            logger.warning("OpenAI returned an empty reply")
            raise AIUnavailableError("The AI returned an empty reply.")

        usage = None
        if getattr(response, "usage", None) is not None:
            usage = TokenUsage(
                input_tokens=response.usage.prompt_tokens, output_tokens=response.usage.completion_tokens
            )
        return ModelResponse(
            text=text,
            tool_calls=tuple(calls),
            usage=usage,
            truncated=choice.finish_reason == "length",
        )
