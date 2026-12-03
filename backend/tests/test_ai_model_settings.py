"""Task 2.11 (Scope V2 5.4): model settings managed by the application, temperature included.

Fake network only: no key, no cost, no internet.
"""

import json
import logging

import httpx2
import openai
import pytest
from pydantic import SecretStr, ValidationError

from app.ai.factory import GEMINI_BASE_URL, get_ai_service
from app.ai.model_settings import (
    GenerationParams,
    describe_sampling,
    resolve_generation_params,
    supported_generation_params,
)
from app.ai.openai_service import OpenAIService
from app.ai.types import ChatMessage
from app.config import Settings, settings

KEY = "test-key-not-real-1234567890"


def service(handler, **options) -> OpenAIService:
    client = openai.OpenAI(
        api_key=KEY,
        base_url=GEMINI_BASE_URL,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    return OpenAIService(
        api_key=KEY, model="m", timeout_seconds=5, max_output_tokens=100, client=client, send_store_flag=False, **options
    )


def sent_body(**options) -> dict:
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "id": "x", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
            },
        )

    service(handler, **options).generate([ChatMessage("user", "hello")])
    return bodies[0]


# --- what is sent ---


def test_nothing_extra_is_sent_when_nothing_is_set():
    body = sent_body()
    assert "temperature" not in body and "top_p" not in body


def test_temperature_and_top_p_are_sent_when_set():
    body = sent_body(generation=GenerationParams(temperature=0.2, top_p=0.9))
    assert body["temperature"] == 0.2 and body["top_p"] == 0.9


def test_a_temperature_of_zero_is_sent_and_not_mistaken_for_unset():
    body = sent_body(generation=GenerationParams(temperature=0.0))
    assert body["temperature"] == 0.0 and "top_p" not in body


def test_describe_lists_only_what_is_sent():
    assert GenerationParams().describe() == "(provider defaults)"
    assert GenerationParams(temperature=0.3).describe() == "temperature=0.3"
    assert GenerationParams(temperature=0.3, top_p=0.5).describe() == "temperature=0.3, top_p=0.5"


# --- which models accept them ---


@pytest.mark.parametrize("model", ["o1", "o3-mini", "o4-mini", "gpt-5", "gpt-5-mini", "GPT-5.4"])
def test_openai_reasoning_models_get_no_sampling_settings(model):
    params, skipped = supported_generation_params("openai", model, GenerationParams(0.2, 0.9))
    assert params == GenerationParams() and skipped == ["temperature", "top_p"]


@pytest.mark.parametrize("model", ["gpt-4o", "gpt-4.1-mini", "gpt-4o-mini"])
def test_other_openai_models_accept_them(model):
    params, skipped = supported_generation_params("openai", model, GenerationParams(0.2, 0.9))
    assert params == GenerationParams(0.2, 0.9) and skipped == []


def test_gemini_models_accept_them():
    params, skipped = supported_generation_params("gemini", "gemini-3.5-flash-lite", GenerationParams(0.2, None))
    assert params == GenerationParams(0.2, None) and skipped == []


def test_nothing_is_skipped_when_nothing_was_asked():
    assert supported_generation_params("openai", "gpt-5", GenerationParams()) == (GenerationParams(), [])


def test_a_skipped_setting_is_logged_and_explained(caplog):
    with caplog.at_level(logging.WARNING, logger="app.ai.model_settings"):
        params = resolve_generation_params("openai", "gpt-5", 0.2, None)
    assert params == GenerationParams()
    assert any("gpt-5" in r.message and "temperature" in r.message for r in caplog.records)


def test_describe_sampling_says_what_was_skipped():
    assert describe_sampling("gemini", "g", None, None) == "(provider defaults)"
    assert describe_sampling("gemini", "g", 0.2, 0.8) == "temperature=0.2, top_p=0.8"
    text = describe_sampling("openai", "gpt-5", 0.2, None)
    assert "NOT sent" in text and "temperature" in text


# --- the settings file ---


@pytest.mark.parametrize("value", [-0.1, 2.1, 5])
def test_temperature_outside_zero_to_two_is_refused(value):
    with pytest.raises(ValidationError):
        Settings(ai_temperature=value, postgres_password="x")


@pytest.mark.parametrize("value", [0, -0.5, 1.5])
def test_top_p_must_be_above_zero_and_at_most_one(value):
    with pytest.raises(ValidationError):
        Settings(ai_top_p=value, postgres_password="x")


def test_a_blank_value_in_the_env_file_means_not_set():
    assert Settings(ai_temperature="", ai_top_p="  ", postgres_password="x").ai_temperature is None
    assert Settings(ai_temperature="", ai_top_p="  ", postgres_password="x").ai_top_p is None


def test_valid_values_are_read():
    parsed = Settings(ai_temperature="0.3", ai_top_p="0.9", postgres_password="x")
    assert (parsed.ai_temperature, parsed.ai_top_p) == (0.3, 0.9)


# --- the factory passes them on ---


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "gemini_model", "gemini-test")
    monkeypatch.setattr(settings, "environment", "development")


def test_the_gemini_service_gets_the_settings(gemini, monkeypatch):
    monkeypatch.setattr(settings, "ai_temperature", 0.4)
    monkeypatch.setattr(settings, "ai_top_p", None)
    assert get_ai_service().generation == GenerationParams(temperature=0.4)


def test_by_default_nothing_is_set(gemini):
    assert get_ai_service().generation == GenerationParams()


def test_an_openai_reasoning_model_is_built_without_the_settings(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "openai_model", "gpt-5-mini")
    monkeypatch.setattr(settings, "ai_temperature", 0.2)
    assert get_ai_service().generation == GenerationParams()


def test_an_openai_chat_model_keeps_the_settings(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "openai_model", "gpt-4o-mini")
    monkeypatch.setattr(settings, "ai_temperature", 0.2)
    assert get_ai_service().generation == GenerationParams(temperature=0.2)
