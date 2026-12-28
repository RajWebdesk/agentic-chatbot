"""Turning text into embeddings: lists of 768 numbers where similar meanings are close (Phase 5, 5.7).

Two kinds of text are embedded: document pieces (when a file is uploaded) and the customer's
question (when searching). Both must use the SAME model, or the numbers are not comparable;
every stored piece records its model name for that reason.

Privacy: embedding sends the text to the AI provider, exactly like a chat message does. So the
free-key rule applies here too: a free-tier Gemini key may only be used in development.

`FakeEmbeddingService` needs no key and no network. It hashes words into the 768 slots, so texts
that share words are close and texts that share none are not. Tests and the fake AI mode use it.
"""

import hashlib
import logging
import math
import re
import time
from collections.abc import Sequence
from typing import Protocol

from app.ai.factory import GEMINI_BASE_URL
from app.ai.types import AIConfigError, AIServiceError, AITimeoutError, AIUnavailableError
from app.config import settings
from app.models import EMBEDDING_DIMENSIONS

logger = logging.getLogger(__name__)

DEFAULT_MODELS = {"gemini": "gemini-embedding-001", "openai": "text-embedding-3-small"}


# A free key allows about 100 pieces a minute, so a long document has to wait for the next minute. The waits are bounded:
# the upload request is still open, and a daily limit that is used up will not come back by waiting.
_RATE_LIMIT_WAIT_SECONDS = 20
_MAX_RATE_LIMIT_WAITS = 9  # three minutes in all for one document


class EmbeddingService(Protocol):
    model: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One embedding per text, in the same order."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """The embedding of a customer's question."""
        ...


class OpenAICompatibleEmbeddingService:
    """OpenAI's embeddings API, or any provider that copies it (Gemini's compatible endpoint)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        base_url: str | None = None,
        batch_size: int = 50,
        client=None,
        sleep=time.sleep,
    ) -> None:
        import openai  # imported here so the fake service never needs the library

        self._openai = openai
        self.model = model
        self._sleep = sleep
        self._batch_size = max(1, batch_size)
        self._client = client or openai.OpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout_seconds, max_retries=1
        )

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        waits = 0
        for start in range(0, len(texts), self._batch_size):
            batch = list(texts[start : start + self._batch_size])
            while True:
                try:
                    vectors.extend(self._embed_batch(batch))
                    break
                except AIUnavailableError as error:
                    if not isinstance(error.__cause__, self._openai.RateLimitError) or waits >= _MAX_RATE_LIMIT_WAITS:
                        raise
                    waits += 1
                    self._sleep(_RATE_LIMIT_WAIT_SECONDS)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed_batch([text])[0]

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        openai = self._openai
        try:
            response = self._client.embeddings.create(
                model=self.model, input=batch, dimensions=EMBEDDING_DIMENSIONS
            )
        except openai.APITimeoutError as exc:  # must come before APIConnectionError
            logger.warning("embedding request timed out")
            raise AITimeoutError("The AI took too long to answer.") from exc
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            logger.error("AI provider rejected our credentials (status %s)", exc.status_code)
            raise AIConfigError("The AI credentials were rejected.") from exc
        except openai.RateLimitError as exc:
            logger.warning("embedding rate limit or quota reached")
            raise AIUnavailableError("The AI is busy or out of quota.") from exc
        except openai.APIConnectionError as exc:
            logger.warning("could not connect to the embedding provider")
            raise AIUnavailableError("Could not reach the AI.") from exc
        except openai.APIStatusError as exc:
            logger.error("embedding provider returned an error (status %s)", exc.status_code)
            raise AIUnavailableError("The AI returned an error.") from exc
        except openai.OpenAIError as exc:
            logger.error("unexpected embedding library error: %s", type(exc).__name__)
            raise AIServiceError("The AI request failed.") from exc

        try:
            items = list(response.data)
            # Providers return the vectors in the order of the inputs. Some also number them
            # (`index`); Gemini's compatible endpoint can leave that number empty. Use the numbers
            # only when they are all present and form 0..n-1, otherwise trust the order received.
            positions = [item.index for item in items]
            if all(isinstance(p, int) for p in positions) and sorted(positions) == list(range(len(items))):
                items.sort(key=lambda item: item.index)
            vectors = [[float(x) for x in item.embedding] for item in items]
        except (TypeError, AttributeError, ValueError):
            logger.error("embedding provider returned a response we could not read")
            raise AIServiceError("The AI returned embeddings of an unexpected shape.") from None
        if len(vectors) != len(batch) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            logger.error("embedding provider returned an unexpected number or size of vectors")
            raise AIServiceError("The AI returned embeddings of an unexpected shape.")
        return vectors


class FakeEmbeddingService:
    """Deterministic word-hash embeddings: no key, no network, same text gives the same numbers."""

    model = "fake-embedding"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSIONS
        for word in re.findall(r"\w+", text.lower()):
            digest = hashlib.sha256(word.encode("utf-8")).digest()
            slot = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
            vector[slot] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:  # no words at all: an arbitrary fixed direction avoids dividing by zero
            vector[0] = 1.0
            return vector
        return [v / norm for v in vector]


def _secret(value) -> str:
    return value.get_secret_value() if value is not None else ""


def get_embedding_service() -> EmbeddingService:
    """The embedding service for the configured AI provider (same rules as the chat AI)."""
    provider = settings.ai_provider
    if provider == "fake":
        return FakeEmbeddingService()

    if provider == "gemini":
        if not _secret(settings.gemini_api_key):
            raise AIConfigError("AI_PROVIDER is 'gemini' but GEMINI_API_KEY is not set.")
        # Privacy guard, same as the chat AI: a free-tier key lets Google read what we send.
        if not settings.gemini_key_may_be_used:
            raise AIConfigError(
                "A free-tier Gemini key may only be used in development. "
                "Use a paid key and set GEMINI_KEY_IS_PAID=true, or accept that Google may read customer messages "
                "by setting ALLOW_FREE_AI_KEY_FOR_CUSTOMERS=true."
            )
        return OpenAICompatibleEmbeddingService(
            api_key=_secret(settings.gemini_api_key),
            model=settings.knowledge_embedding_model or DEFAULT_MODELS["gemini"],
            timeout_seconds=settings.ai_timeout_seconds,
            base_url=GEMINI_BASE_URL,
            batch_size=settings.knowledge_embedding_batch_size,
        )

    if provider == "openai":
        if not _secret(settings.openai_api_key):
            raise AIConfigError("AI_PROVIDER is 'openai' but OPENAI_API_KEY is not set.")
        return OpenAICompatibleEmbeddingService(
            api_key=_secret(settings.openai_api_key),
            model=settings.knowledge_embedding_model or DEFAULT_MODELS["openai"],
            timeout_seconds=settings.ai_timeout_seconds,
            batch_size=settings.knowledge_embedding_batch_size,
        )

    raise AIConfigError(f"Unknown AI provider: {provider!r}")
