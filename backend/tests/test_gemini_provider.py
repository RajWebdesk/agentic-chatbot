"""Gemini through its OpenAI-compatible endpoint (fake network: no key, no cost, no internet)."""

import json
import logging

import httpx2
import openai
import pytest
from pydantic import SecretStr

from app.ai.factory import GEMINI_BASE_URL, get_ai_service
from app.ai.openai_service import OpenAIService
from app.ai.types import AIConfigError, AIUnavailableError, ChatMessage
from app.config import settings
from app.knowledge.embeddings import get_embedding_service
from app.tools.default_registry import default_registry
from app.tools.permissions import ALL_TOOL_NAMES

FAKE_KEY = "AIza-test-not-a-real-gemini-key-123456"
TOOLS = default_registry.definitions(ALL_TOOL_NAMES)


def make_service(handler, **options) -> OpenAIService:
    client = openai.OpenAI(
        api_key=FAKE_KEY,
        base_url=GEMINI_BASE_URL,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    return OpenAIService(
        api_key=FAKE_KEY,
        model="gemini-test",
        timeout_seconds=5,
        max_output_tokens=777,
        client=client,
        send_store_flag=options.pop("send_store_flag", False),
        **options,
    )


def completion(message: dict, finish_reason: str = "stop") -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "gemini-test",
            "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish_reason}],
        },
    )


# --- what is sent ---


def test_requests_go_to_googles_address_with_the_key_in_the_header():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return completion({"content": "hi"})

    make_service(handler).generate([ChatMessage("user", "hello")])
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["auth"] == f"Bearer {FAKE_KEY}"


def test_the_openai_only_store_option_is_not_sent_to_gemini():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return completion({"content": "hi"})

    make_service(handler).generate([ChatMessage("user", "hello")])
    assert "store" not in seen["body"]
    assert seen["body"]["model"] == "gemini-test"
    assert seen["body"]["max_completion_tokens"] == 777


def test_the_store_option_is_still_sent_to_openai():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return completion({"content": "hi"})

    make_service(handler, send_store_flag=True).generate([ChatMessage("user", "hello")])
    assert seen["body"]["store"] is False


@pytest.mark.parametrize("effort", ["minimal", "low", "high"])
def test_reasoning_effort_is_sent_only_when_configured(effort):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return completion({"content": "hi"})

    make_service(handler, reasoning_effort=effort).generate([ChatMessage("user", "x")])
    make_service(handler).generate([ChatMessage("user", "x")])
    assert bodies[0]["reasoning_effort"] == effort
    assert "reasoning_effort" not in bodies[1]


# --- providers that send odd tool-call ids ---


def tool_call(call_id, name="search_products", arguments="{}"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def test_tool_requests_without_an_id_get_one():
    def handler(request):
        return completion({"content": None, "tool_calls": [tool_call("")]}, finish_reason="tool_calls")

    response = make_service(handler).generate([ChatMessage("user", "x")], TOOLS)
    assert len(response.tool_calls) == 1  # not silently dropped
    assert response.tool_calls[0].id.startswith("call_") and len(response.tool_calls[0].id) > 8
    assert response.tool_calls[0].name == "search_products"


def test_several_tool_requests_sharing_one_id_each_get_their_own():
    def handler(request):
        return completion(
            {"content": None, "tool_calls": [tool_call("same", "search_products"), tool_call("same", "search_knowledge")]},
            finish_reason="tool_calls",
        )

    calls = make_service(handler).generate([ChatMessage("user", "x")], TOOLS).tool_calls
    assert [c.name for c in calls] == ["search_products", "search_knowledge"]
    assert len({c.id for c in calls}) == 2
    assert calls[0].id == "same"  # the first keeps the provider's id


def test_good_ids_are_kept_as_they_are():
    def handler(request):
        return completion({"content": None, "tool_calls": [tool_call("abc"), tool_call("def")]}, finish_reason="tool_calls")

    assert [c.id for c in make_service(handler).generate([ChatMessage("user", "x")], TOOLS).tool_calls] == ["abc", "def"]


# --- errors ---


def test_an_unsupported_option_is_logged_by_name_without_the_message(caplog):
    def handler(request):
        return httpx2.Response(
            400,
            json={
                "error": {
                    "message": f"Unknown parameter. Customer said: very-private-words key={FAKE_KEY}",
                    "type": "invalid_request_error",
                    "param": "store",
                    "code": "unknown_parameter",
                }
            },
        )

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AIUnavailableError):
            make_service(handler).generate([ChatMessage("user", "very-private-words")])

    assert "status 400" in caplog.text and "param store" in caplog.text  # enough to debug
    assert "very-private-words" not in caplog.text and FAKE_KEY not in caplog.text


# --- the factory ---


@pytest.fixture
def gemini_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(FAKE_KEY))
    monkeypatch.setattr(settings, "gemini_model", "gemini-test")
    monkeypatch.setattr(settings, "gemini_key_is_paid", False)
    monkeypatch.setattr(settings, "allow_free_ai_key_for_customers", False)
    monkeypatch.setattr(settings, "environment", "development")


def test_gemini_needs_a_key(gemini_settings, monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", None)
    with pytest.raises(AIConfigError, match="GEMINI_API_KEY"):
        get_ai_service()


def test_gemini_needs_a_model(gemini_settings, monkeypatch):
    monkeypatch.setattr(settings, "gemini_model", None)
    with pytest.raises(AIConfigError, match="GEMINI_MODEL"):
        get_ai_service()


def test_gemini_service_is_built_with_googles_fixed_address(gemini_settings):
    service = get_ai_service()
    assert isinstance(service, OpenAIService)
    assert service.model == "gemini-test"
    assert service.send_store_flag is False
    assert str(service.client.base_url) == GEMINI_BASE_URL


def test_gemini_reasoning_effort_comes_from_settings(gemini_settings, monkeypatch):
    monkeypatch.setattr(settings, "ai_reasoning_effort", "low")
    assert get_ai_service().reasoning_effort == "low"


def test_a_free_key_is_refused_outside_development(gemini_settings, monkeypatch):
    """Free-tier keys let Google read and reuse prompts, so they must never serve real customers."""
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(AIConfigError, match="free-tier"):
        get_ai_service()


def test_the_owner_can_choose_to_serve_customers_on_the_free_key(gemini_settings, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "allow_free_ai_key_for_customers", True)
    assert get_ai_service().model == "gemini-test"
    assert get_embedding_service().model


def test_a_key_declared_paid_is_allowed_outside_development(gemini_settings, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "gemini_key_is_paid", True)
    assert isinstance(get_ai_service(), OpenAIService)


def test_the_gemini_key_is_never_shown_when_settings_are_printed(gemini_settings):
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings)


def test_openai_still_uses_the_default_address(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test-not-real-123456"))
    monkeypatch.setattr(settings, "openai_model", "some-model")
    service = get_ai_service()
    assert "api.openai.com" in str(service.client.base_url)
    assert service.send_store_flag is True


# --- Gemini 3 "thought signatures": data attached to a tool request that must be sent back ---

SIGNATURE = {"google": {"thought_signature": "c2lnbmF0dXJlLXRlc3Q="}}


def test_a_thought_signature_on_a_tool_request_is_kept():
    def handler(request):
        call = tool_call("call_1", "search_products", '{"query": "shoes"}')
        call["extra_content"] = SIGNATURE
        return completion({"content": None, "tool_calls": [call]}, finish_reason="tool_calls")

    calls = make_service(handler).generate([ChatMessage("user", "x")], TOOLS).tool_calls
    assert calls[0].provider_data == SIGNATURE


def test_tool_requests_without_extra_data_have_none():
    def handler(request):
        return completion({"content": None, "tool_calls": [tool_call("a")]}, finish_reason="tool_calls")

    assert make_service(handler).generate([ChatMessage("user", "x")], TOOLS).tool_calls[0].provider_data is None


def test_the_thought_signature_is_sent_back_unchanged_when_the_conversation_continues():
    """Gemini 3 answers HTTP 400 to the next step if the signature is missing."""
    from app.ai.types import ToolCallRequest

    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return completion({"content": "Two pairs found."})

    asked = ToolCallRequest("call_1", "search_products", '{"query": "shoes"}', provider_data=SIGNATURE)
    plain = ToolCallRequest("call_2", "search_knowledge", '{"question": "returns"}')
    messages = [
        ChatMessage("user", "shoes?"),
        ChatMessage("assistant", "", tool_calls=(asked, plain)),
        ChatMessage("tool", "{}", tool_call_id="call_1"),
        ChatMessage("tool", "{}", tool_call_id="call_2"),
    ]
    make_service(handler).generate(messages, TOOLS)

    sent_calls = seen["body"]["messages"][2]["tool_calls"]
    assert sent_calls[0]["extra_content"] == SIGNATURE
    assert "extra_content" not in sent_calls[1]  # only sent when the provider gave us some


def test_a_generated_id_keeps_the_providers_extra_data():
    def handler(request):
        call = tool_call("")
        call["extra_content"] = SIGNATURE
        return completion({"content": None, "tool_calls": [call]}, finish_reason="tool_calls")

    call = make_service(handler).generate([ChatMessage("user", "x")], TOOLS).tool_calls[0]
    assert call.id.startswith("call_") and call.provider_data == SIGNATURE
