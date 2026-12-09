"""Which generation settings go to which model (Scope V2 5.4, plan task 2.11).

The application manages the model settings: provider, model, token limit, reasoning effort and, here,
the optional sampling settings `temperature` and `top_p`. They come from `config.py` (so from the
`.env` file) and are sent ONLY when they are set and the model accepts them.

Why the "accepts them" check: some models answer a request that sets `temperature` or `top_p` with an
error instead of ignoring it (OpenAI's reasoning models, such as the o-series and the gpt-5 family, take
only their default). Sending anyway would turn a harmless setting into a failed chat, so such settings
are skipped, and the skip is logged and shown by `scripts/check_ai.py` and the evaluation report.

Leaving both unset means "use the provider's own default", which is what the project did until now.
"""

import copy
import logging
import re
from dataclasses import dataclass
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

# OpenAI reasoning models: "o1", "o3", "o4-mini", "gpt-5", "gpt-5-mini", ... accept only the default
# temperature and top_p. (Other providers and the older chat models accept both.)
_OPENAI_FIXED_SAMPLING = re.compile(r"^(o\d|gpt-5)", re.IGNORECASE)


@dataclass(frozen=True)
class GenerationParams:
    """Sampling settings for one request. `None` means "not set": nothing is sent."""

    temperature: float | None = None
    top_p: float | None = None

    def for_request(self) -> dict[str, float]:
        """Only the settings that are set, named the way the chat API expects them."""
        values = {"temperature": self.temperature, "top_p": self.top_p}
        return {name: value for name, value in values.items() if value is not None}

    def describe(self) -> str:
        sent = self.for_request()
        return ", ".join(f"{name}={value}" for name, value in sent.items()) or "(provider defaults)"


def supported_generation_params(
    provider: str, model: str | None, wanted: GenerationParams
) -> tuple[GenerationParams, list[str]]:
    """The settings that can really be sent to this model, and the names of the ones that were skipped."""
    if provider == "openai" and model and _OPENAI_FIXED_SAMPLING.match(model):
        skipped = list(wanted.for_request())
        return GenerationParams(), skipped
    return wanted, []


def describe_sampling(provider: str, model: str | None, temperature: float | None, top_p: float | None) -> str:
    """One line for `check_ai` and the evaluation reports: what is sent, and what was skipped."""
    params, skipped = supported_generation_params(provider, model, GenerationParams(temperature, top_p))
    text = params.describe()
    if skipped:
        text += f"; NOT sent, the model does not accept: {' and '.join(skipped)}"
    return text


def resolve_generation_params(
    provider: str, model: str | None, temperature: float | None, top_p: float | None
) -> GenerationParams:
    """Apply `supported_generation_params` and warn (once per call) about anything skipped."""
    params, skipped = supported_generation_params(provider, model, GenerationParams(temperature, top_p))
    if skipped:
        logger.warning(
            "model %s does not accept %s: the setting(s) will not be sent (using the model's default)",
            model,
            " and ".join(skipped),
        )
    return params


def with_project_sampling(ai: Any, temperature: float | None, top_p: float | None) -> Any:
    """The AI service to use for ONE request of a project that has its own sampling settings (Phase 6, task 6.3).

    A project's `temperature` / `top_p` replace the platform's value for that setting; a setting the project leaves
    empty keeps the platform's. The same "only when the model accepts it" rule applies. The shared service is NEVER
    changed (other customers' requests run at the same time): a copy is returned. Services without sampling
    settings (the fakes used in tests and development) are returned as they are.
    """
    if temperature is None and top_p is None:
        return ai
    if not isinstance(getattr(ai, "generation", None), GenerationParams):
        return ai
    wanted_temperature = settings.ai_temperature if temperature is None else temperature
    wanted_top_p = settings.ai_top_p if top_p is None else top_p
    updated = copy.copy(ai)
    updated.generation = resolve_generation_params(
        settings.ai_provider, getattr(ai, "model", None), wanted_temperature, wanted_top_p
    )
    return updated
