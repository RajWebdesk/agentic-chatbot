"""The real AI service, backed by the OpenAI API.

This is the ONLY file that imports the `openai` library. The API key stays inside
the client created here: it is never logged, returned or put in error messages.
"""

import logging
from collections.abc import Sequence

import openai

from app.ai.prompts import BASIC_SYSTEM_PROMPT
from app.ai.types import (
    AIConfigError,
    AIServiceError,
    AITimeoutError,
    AIUnavailableError,
    ChatMessage,
)

logger = logging.getLogger(__name__)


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
        payload = [{"role": m.role, "content": m.content} for m in messages]
        if not any(m.role == "system" for m in messages):
            payload.insert(0, {"role": "system", "content": BASIC_SYSTEM_PROMPT})

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=payload,
                max_completion_tokens=self.max_output_tokens,
                store=False,  # ask OpenAI not to keep these conversations for its own use
            )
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

        choices = response.choices
        text = choices[0].message.content if choices else None
        if not text or not text.strip():
            logger.warning("OpenAI returned an empty reply")
            raise AIUnavailableError("The AI returned an empty reply.")
        return text.strip()
