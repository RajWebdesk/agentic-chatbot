"""Chooses which AI service to use, based on settings."""

from app.ai.base import AIService
from app.ai.fake import FakeAIService
from app.ai.types import AIConfigError
from app.config import settings


def get_ai_service() -> AIService:
    """FastAPI dependency (and plain function) that returns the configured AI service."""
    if settings.ai_provider == "fake":
        return FakeAIService()

    if settings.ai_provider == "openai":
        if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
            raise AIConfigError("AI_PROVIDER is 'openai' but OPENAI_API_KEY is not set.")
        if not settings.openai_model:
            raise AIConfigError("AI_PROVIDER is 'openai' but OPENAI_MODEL is not set.")

        # Imported here so the fake provider never needs the openai library to load.
        from app.ai.openai_service import OpenAIService

        return OpenAIService(
            api_key=settings.openai_api_key.get_secret_value(),
            model=settings.openai_model,
            timeout_seconds=settings.ai_timeout_seconds,
            max_output_tokens=settings.ai_max_output_tokens,
        )

    raise AIConfigError(f"Unknown AI provider: {settings.ai_provider!r}")
