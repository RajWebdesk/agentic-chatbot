"""The real AI service, backed by the OpenAI API.

This is the ONLY file that imports the `openai` library. The API key stays inside
the client created here: it is never logged, returned or put in error messages.
"""

import logging
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import openai

from app.ai.model_settings import GenerationParams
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


# A tool call the BACKEND made (app/agent/presearch.py) has no signature from the model. Gemini 3 refuses a tool call
# without one unless it carries this documented placeholder.
_GEMINI_UNSIGNED = {"google": {"thought_signature": "skip_thought_signature_validator"}}


def _to_openai_tool_call(call: ToolCallRequest, unsigned: dict[str, Any] | None = None) -> dict[str, Any]:
    sent: dict[str, Any] = {
        "id": call.id,
        "type": "function",
        "function": {"name": call.name, "arguments": call.arguments},
    }
    if call.provider_data:
        sent["extra_content"] = call.provider_data  # handed back unchanged (see ToolCallRequest)
    elif unsigned and call.id.startswith("backend_"):
        sent["extra_content"] = unsigned
    return sent


def _to_openai_message(message: ChatMessage, unsigned: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert our message into the shape OpenAI expects."""
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    if message.role == "assistant" and message.tool_calls:
        return {
            "role": "assistant",
            "content": message.content or None,
            "tool_calls": [_to_openai_tool_call(call, unsigned) for call in message.tool_calls],
        }
    if message.image:
        pictures = [{"type": "image_url", "image_url": {"url": url}} for url in (message.image, *message.more_images)]
        return {"role": message.role, "content": [{"type": "text", "text": message.content}, *pictures]}
    return {"role": message.role, "content": message.content}


class OpenAIService:
    """Talks to OpenAI, or to any provider that copies OpenAI's API (such as Gemini's
    OpenAI-compatible endpoint), by choosing `base_url` and a few options."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_output_tokens: int,
        client: openai.OpenAI | None = None,
        *,
        base_url: str | None = None,
        send_store_flag: bool = True,
        reasoning_effort: str | None = None,
        generation: GenerationParams | None = None,
        unsigned_call_data: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.send_store_flag = send_store_flag
        self.unsigned_call_data = unsigned_call_data
        self.reasoning_effort = reasoning_effort
        # Sampling settings that are set and supported by the model (see app/ai/model_settings.py).
        self.generation = generation or GenerationParams()
        # `client` can be injected in tests (with a fake network). max_retries=1 keeps
        # worst-case waiting time and cost low.
        self.client = client or openai.OpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout_seconds, max_retries=1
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
        payload = [_to_openai_message(m, self.unsigned_call_data) for m in messages]
        if not any(m.role == "system" for m in messages):
            payload.insert(0, {"role": "system", "content": BASIC_SYSTEM_PROMPT})

        request: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "max_completion_tokens": self.max_output_tokens,
        }
        if self.send_store_flag:
            request["store"] = False  # ask OpenAI not to keep these conversations for its own use
        if self.reasoning_effort:
            request["reasoning_effort"] = self.reasoning_effort
        request.update(self.generation.for_request())
        if tools:
            request["tools"] = [dict(tool) for tool in tools]

        return self._parse(self._send(request))

    def _send(self, request: dict[str, Any]) -> Any:
        """Call OpenAI and turn every kind of failure into one of our own errors."""
        try:
            return self.client.chat.completions.create(**request)
        except openai.APITimeoutError as exc:  # must come before APIConnectionError
            logger.warning("AI request timed out")
            raise AITimeoutError("The AI took too long to answer.") from exc
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            logger.error("AI provider rejected our credentials (status %s)", exc.status_code)
            raise AIConfigError("The AI credentials were rejected.") from exc
        except openai.RateLimitError as exc:
            logger.warning("AI provider rate limit or quota reached")
            raise AIUnavailableError("The AI is busy or out of quota.") from exc
        except openai.APIConnectionError as exc:
            logger.warning("Could not connect to the AI provider")
            raise AIUnavailableError("Could not reach the AI.") from exc
        except openai.APIStatusError as exc:
            # Status, error code and the NAME of the offending parameter (for example an
            # option a provider does not support) are logged. The error message is not:
            # it could echo customer text or credentials.
            logger.error(
                "AI provider returned an error (status %s, code %s, param %s)",
                exc.status_code,
                getattr(exc, "code", None),
                getattr(exc, "param", None),
            )
            raise AIUnavailableError("The AI returned an error.") from exc
        except openai.OpenAIError as exc:
            # Log only the error type: messages from some errors can echo parts of the key.
            logger.error("Unexpected AI library error: %s", type(exc).__name__)
            raise AIServiceError("The AI request failed.") from exc

    @staticmethod
    def _parse(response: Any) -> ModelResponse:
        if not response.choices:
            logger.warning("AI provider returned no choices")
            raise AIUnavailableError("The AI returned an empty reply.")
        choice = response.choices[0]
        message = choice.message

        calls: list[ToolCallRequest] = []
        used_ids: set[str] = set()
        for call in message.tool_calls or []:
            function = getattr(call, "function", None)  # other kinds of tool call are ignored
            if function is None or not function.name:
                continue
            # Some compatible providers send no id, or the same id twice. Every request
            # needs its own id, because each tool answer is matched to it.
            call_id = call.id if call.id and call.id not in used_ids else f"call_{uuid.uuid4().hex[:12]}"
            used_ids.add(call_id)
            extra = (getattr(call, "model_extra", None) or {}).get("extra_content")
            calls.append(
                ToolCallRequest(
                    id=call_id,
                    name=function.name,
                    arguments=function.arguments or "{}",
                    provider_data=extra if isinstance(extra, dict) else None,
                )
            )

        text = (message.content or "").strip() or None
        if not calls and text is None:
            logger.warning("AI provider returned an empty reply")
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
