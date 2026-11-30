"""Tests for the real OpenAI service, using a FAKE network (no key, no cost, no internet)."""

import json
import logging

import httpx2
import openai
import pytest
from pydantic import SecretStr

from app.ai.factory import get_ai_service
from app.ai.openai_service import OpenAIService
from app.ai.prompts import BASIC_SYSTEM_PROMPT
from app.ai.types import (
    AIConfigError,
    AIServiceError,
    AITimeoutError,
    AIUnavailableError,
    ChatMessage,
)
from app.config import settings

FAKE_KEY = "sk-test-not-a-real-key-123456"


def make_service(handler) -> OpenAIService:
    """Build the service with a client whose 'network' is our handler function."""
    client = openai.OpenAI(
        api_key=FAKE_KEY,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    return OpenAIService(
        api_key=FAKE_KEY, model="test-model", timeout_seconds=5, max_output_tokens=123, client=client
    )


def ok_response(content: str | None = "Hello from the AI") -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 0,
            "model": "test-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        },
    )


def test_success_returns_reply_and_sends_expected_request():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return ok_response("  Hello from the AI  ")

    reply = make_service(handler).generate_reply([ChatMessage("user", "Hi")])

    assert reply == "Hello from the AI"  # whitespace trimmed
    body = seen["body"]
    assert body["model"] == "test-model"
    assert body["max_completion_tokens"] == 123
    assert body["store"] is False
    assert body["messages"][0] == {"role": "system", "content": BASIC_SYSTEM_PROMPT}
    assert body["messages"][1] == {"role": "user", "content": "Hi"}
    assert seen["auth"] == f"Bearer {FAKE_KEY}"


def test_own_system_message_is_not_duplicated():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return ok_response()

    make_service(handler).generate_reply(
        [ChatMessage("system", "Custom rules"), ChatMessage("user", "Hi")]
    )
    roles = [m["role"] for m in seen["body"]["messages"]]
    assert roles == ["system", "user"]


def test_bad_credentials_become_config_error_without_leaking_key(
    caplog: pytest.LogCaptureFixture,
):
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            401, json={"error": {"message": f"Incorrect API key provided: {FAKE_KEY}"}}
        )

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AIConfigError) as excinfo:
            make_service(handler).generate_reply([ChatMessage("user", "Hi")])

    assert FAKE_KEY not in str(excinfo.value)
    assert FAKE_KEY not in caplog.text


@pytest.mark.parametrize("status", [429, 500, 503])
def test_rate_limit_and_server_errors_become_unavailable(status: int):
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json={"error": {"message": "nope"}})

    with pytest.raises(AIUnavailableError):
        make_service(handler).generate_reply([ChatMessage("user", "Hi")])


def test_timeout_becomes_timeout_error():
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("too slow", request=request)

    with pytest.raises(AITimeoutError):
        make_service(handler).generate_reply([ChatMessage("user", "Hi")])


def test_connection_failure_becomes_unavailable():
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no network", request=request)

    with pytest.raises(AIUnavailableError):
        make_service(handler).generate_reply([ChatMessage("user", "Hi")])


@pytest.mark.parametrize("content", [None, "", "   "])
def test_empty_reply_is_an_error_not_a_blank_answer(content):
    with pytest.raises(AIUnavailableError):
        make_service(lambda request: ok_response(content)).generate_reply(
            [ChatMessage("user", "Hi")]
        )


def test_all_failures_share_one_base_error():
    assert issubclass(AITimeoutError, AIServiceError)
    assert issubclass(AIUnavailableError, AIServiceError)
    assert issubclass(AIConfigError, AIServiceError)


# --- factory behaviour for the openai provider ---


def test_factory_needs_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_model", "test-model")
    with pytest.raises(AIConfigError, match="OPENAI_API_KEY"):
        get_ai_service()


def test_factory_needs_model(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(FAKE_KEY))
    monkeypatch.setattr(settings, "openai_model", None)
    with pytest.raises(AIConfigError, match="OPENAI_MODEL"):
        get_ai_service()


def test_factory_builds_openai_service_when_configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(FAKE_KEY))
    monkeypatch.setattr(settings, "openai_model", "test-model")
    service = get_ai_service()
    assert isinstance(service, OpenAIService)
    assert service.model == "test-model"
