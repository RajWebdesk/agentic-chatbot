"""Chooses which AI service to use, based on settings."""

from app.ai.base import AIService
from app.ai.fake import FakeAIService
from app.ai.model_settings import resolve_generation_params
from app.ai.types import AIConfigError
from app.config import settings

# Google's OpenAI-compatible endpoint. It is fixed here, not a setting, so a typo or a
# tampered configuration cannot send the API key to some other address.
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def _secret(value) -> str:
    return value.get_secret_value() if value is not None else ""


def get_ai_service() -> AIService:
    """FastAPI dependency (and plain function) that returns the configured AI service."""
    if settings.ai_provider == "fake":
        return FakeAIService()

    if settings.ai_provider == "openai":
        if not _secret(settings.openai_api_key):
            raise AIConfigError("AI_PROVIDER is 'openai' but OPENAI_API_KEY is not set.")
        if not settings.openai_model:
            raise AIConfigError("AI_PROVIDER is 'openai' but OPENAI_MODEL is not set.")

        # Imported here so the fake provider never needs the openai library to load.
        from app.ai.openai_service import OpenAIService

        return OpenAIService(
            api_key=_secret(settings.openai_api_key),
            model=settings.openai_model,
            timeout_seconds=settings.ai_timeout_seconds,
            max_output_tokens=settings.ai_max_output_tokens,
            reasoning_effort=settings.ai_reasoning_effort,
            generation=resolve_generation_params(
                settings.ai_provider, settings.openai_model, settings.ai_temperature, settings.ai_top_p
            ),
        )

    if settings.ai_provider == "gemini":
        if not _secret(settings.gemini_api_key):
            raise AIConfigError("AI_PROVIDER is 'gemini' but GEMINI_API_KEY is not set.")
        if not settings.gemini_model:
            raise AIConfigError("AI_PROVIDER is 'gemini' but GEMINI_MODEL is not set.")
        # Privacy guard: a free-tier key lets Google read and reuse what we send, so it must
        # never serve real customers. Outside development only a key declared paid is allowed.
        if not settings.gemini_key_may_be_used:
            raise AIConfigError(
                "A free-tier Gemini key may only be used in development. "
                "Use a paid key and set GEMINI_KEY_IS_PAID=true, or accept that Google may read customer messages "
                "by setting ALLOW_FREE_AI_KEY_FOR_CUSTOMERS=true."
            )

        from app.ai.openai_service import _GEMINI_UNSIGNED, OpenAIService

        return OpenAIService(
            api_key=_secret(settings.gemini_api_key),
            model=settings.gemini_model,
            timeout_seconds=settings.ai_timeout_seconds,
            max_output_tokens=settings.ai_max_output_tokens,
            base_url=GEMINI_BASE_URL,
            send_store_flag=False,  # OpenAI-only option; not part of Gemini's compatibility layer
            unsigned_call_data=_GEMINI_UNSIGNED,
            reasoning_effort=settings.ai_reasoning_effort,
            generation=resolve_generation_params(
                settings.ai_provider, settings.gemini_model, settings.ai_temperature, settings.ai_top_p
            ),
        )

    raise AIConfigError(f"Unknown AI provider: {settings.ai_provider!r}")
