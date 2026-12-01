"""Phase 3, Step C: letting the AI ask for tools (types, scripted fake, OpenAI mapping)."""

import json

import httpx2
import openai
import pytest

from app.ai.openai_service import OpenAIService
from app.ai.scripted import (
    ScriptedAIService,
    ScriptExhaustedError,
    call_tool,
    call_tools,
    text,
)
from app.ai.types import (
    AIUnavailableError,
    AITimeoutError,
    ChatMessage,
    ModelResponse,
    TokenUsage,
    ToolCallRequest,
)
from app.tools.default_registry import default_registry
from app.tools.permissions import ALL_TOOL_NAMES

FAKE_KEY = "sk-test-not-a-real-key-123456"
TOOLS = default_registry.definitions(ALL_TOOL_NAMES)


# --- message and response types ---


def test_tool_message_must_say_which_request_it_answers():
    with pytest.raises(ValueError):
        ChatMessage(role="tool", content="{}")
    assert ChatMessage(role="tool", content="{}", tool_call_id="call_1").tool_call_id == "call_1"


def test_only_tool_messages_have_a_tool_call_id():
    with pytest.raises(ValueError):
        ChatMessage(role="user", content="hi", tool_call_id="call_1")


def test_only_assistant_messages_carry_tool_calls():
    request = ToolCallRequest(id="c1", name="search_products", arguments="{}")
    with pytest.raises(ValueError):
        ChatMessage(role="user", content="hi", tool_calls=(request,))
    assert ChatMessage(role="assistant", content="", tool_calls=(request,)).tool_calls == (request,)


def test_ordinary_messages_still_work_as_before():
    message = ChatMessage("user", "Hello")
    assert (message.role, message.content, message.tool_calls, message.tool_call_id) == ("user", "Hello", (), None)


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_a_response_needs_text_or_a_tool_call(empty):
    with pytest.raises(ValueError):
        ModelResponse(text=empty)
    assert ModelResponse(text=empty, tool_calls=(ToolCallRequest("c", "t", "{}"),)).tool_calls


# --- the scripted fake AI ---


def test_script_plays_back_in_order_and_records_what_it_saw():
    ai = ScriptedAIService([call_tool("search_products", '{"query": "shoes"}'), text("Here you go")])
    first = ai.generate([ChatMessage("user", "shoes?")], TOOLS)
    second = ai.generate(
        [ChatMessage("user", "shoes?"), ChatMessage("tool", "{}", tool_call_id="call_search_products")], TOOLS
    )

    assert first.tool_calls[0].name == "search_products"
    assert first.tool_calls[0].arguments == '{"query": "shoes"}'
    assert second.text == "Here you go"
    assert ai.steps_used == 2 and ai.steps_left == 0
    assert [m.role for m in ai.messages_seen[1]] == ["user", "tool"]
    assert ai.tools_offered[0] == sorted(ALL_TOOL_NAMES)


def test_script_can_ask_for_several_tools_at_once():
    ai = ScriptedAIService(
        [call_tools(ToolCallRequest("a", "search_products", "{}"), ToolCallRequest("b", "search_knowledge", "{}"))]
    )
    assert [c.id for c in ai.generate([ChatMessage("user", "x")]).tool_calls] == ["a", "b"]


def test_script_can_fail_on_cue():
    ai = ScriptedAIService([text("fine"), AITimeoutError("slow"), AIUnavailableError("down")])
    ai.generate([ChatMessage("user", "x")])
    with pytest.raises(AITimeoutError):
        ai.generate([ChatMessage("user", "x")])
    with pytest.raises(AIUnavailableError):
        ai.generate([ChatMessage("user", "x")])


def test_an_unexpected_extra_ai_call_fails_loudly():
    ai = ScriptedAIService([text("only one")])
    ai.generate([ChatMessage("user", "x")])
    with pytest.raises(ScriptExhaustedError):
        ai.generate([ChatMessage("user", "x")])


def test_generate_reply_works_for_a_text_step():
    assert ScriptedAIService([text("hello")]).generate_reply([ChatMessage("user", "x")]) == "hello"


# --- OpenAI mapping (fake network) ---


def make_service(handler) -> OpenAIService:
    client = openai.OpenAI(
        api_key=FAKE_KEY,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    return OpenAIService(
        api_key=FAKE_KEY, model="test-model", timeout_seconds=5, max_output_tokens=123, client=client
    )


def completion(message: dict, finish_reason: str = "stop", usage: dict | None = None) -> httpx2.Response:
    body = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "test-model",
        "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish_reason}],
    }
    if usage is not None:
        body["usage"] = usage
    return httpx2.Response(200, json=body)


def tool_call_json(call_id: str, name: str, arguments: str) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def test_tool_definitions_are_sent_only_when_given():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return completion({"content": "ok"})

    service = make_service(handler)
    service.generate([ChatMessage("user", "hi")], TOOLS)
    service.generate([ChatMessage("user", "hi")])

    assert [t["function"]["name"] for t in seen[0]["tools"]] == sorted(ALL_TOOL_NAMES)
    assert "tools" not in seen[1]


def test_a_tool_request_from_the_ai_is_parsed():
    def handler(request):
        return completion(
            {"content": None, "tool_calls": [tool_call_json("call_9", "search_products", '{"query": "shoes"}')]},
            finish_reason="tool_calls",
        )

    response = make_service(handler).generate([ChatMessage("user", "shoes?")], TOOLS)
    assert response.text is None
    assert response.tool_calls == (ToolCallRequest("call_9", "search_products", '{"query": "shoes"}'),)


def test_several_tool_requests_keep_their_order():
    def handler(request):
        return completion(
            {
                "content": None,
                "tool_calls": [
                    tool_call_json("a", "search_products", "{}"),
                    tool_call_json("b", "search_knowledge", '{"question": "returns"}'),
                ],
            },
            finish_reason="tool_calls",
        )

    response = make_service(handler).generate([ChatMessage("user", "x")], TOOLS)
    assert [c.id for c in response.tool_calls] == ["a", "b"]


def test_tool_arguments_are_passed_on_untouched_even_if_they_are_not_valid_json():
    """Validating them is the executor's job; the AI service must not hide a bad request."""

    def handler(request):
        return completion(
            {"content": None, "tool_calls": [tool_call_json("c", "search_products", '{"query": "sho')]},
            finish_reason="length",
        )

    response = make_service(handler).generate([ChatMessage("user", "x")], TOOLS)
    assert response.tool_calls[0].arguments == '{"query": "sho'
    assert response.truncated is True


def test_conversation_with_a_tool_round_is_sent_in_openai_format():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return completion({"content": "Two pairs found."})

    request_for_tool = ToolCallRequest("call_1", "search_products", '{"query": "shoes"}')
    messages = [
        ChatMessage("user", "shoes?"),
        ChatMessage("assistant", "", tool_calls=(request_for_tool,)),
        ChatMessage("tool", '{"ok": true}', tool_call_id="call_1"),
    ]
    reply = make_service(handler).generate(messages, TOOLS)

    sent = seen["body"]["messages"]
    assert reply.text == "Two pairs found."
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool"]
    assert sent[2]["content"] is None
    assert sent[2]["tool_calls"] == [
        {"id": "call_1", "type": "function", "function": {"name": "search_products", "arguments": '{"query": "shoes"}'}}
    ]
    assert sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": '{"ok": true}'}


def test_token_usage_is_read():
    def handler(request):
        return completion({"content": "hi"}, usage={"prompt_tokens": 120, "completion_tokens": 7, "total_tokens": 127})

    response = make_service(handler).generate([ChatMessage("user", "hi")])
    assert response.usage == TokenUsage(input_tokens=120, output_tokens=7)


def test_missing_usage_is_fine():
    response = make_service(lambda request: completion({"content": "hi"})).generate([ChatMessage("user", "hi")])
    assert response.usage is None and response.truncated is False


def test_cut_off_text_is_flagged():
    response = make_service(lambda request: completion({"content": "The shoes are"}, finish_reason="length")).generate(
        [ChatMessage("user", "x")]
    )
    assert response.truncated is True


def test_no_text_and_no_tool_call_is_still_an_error():
    with pytest.raises(AIUnavailableError):
        make_service(lambda request: completion({"content": None})).generate([ChatMessage("user", "x")], TOOLS)


def test_plain_reply_refuses_to_pretend_when_the_ai_asks_for_a_tool():
    def handler(request):
        return completion(
            {"content": None, "tool_calls": [tool_call_json("c", "search_products", "{}")]}, finish_reason="tool_calls"
        )

    with pytest.raises(AIUnavailableError):
        make_service(handler).generate_reply([ChatMessage("user", "x")])


def test_failures_while_using_tools_are_translated_like_before():
    def handler(request):
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(AITimeoutError):
        make_service(handler).generate([ChatMessage("user", "x")], TOOLS)
