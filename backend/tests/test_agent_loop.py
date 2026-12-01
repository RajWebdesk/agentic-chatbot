"""Phase 3, Step D: the agent loop, tested with a scripted AI (no key, no cost)."""

import json
import uuid

import pytest

from app.agent.loop import FALLBACK_TEXT, run_agent
from app.ai.scripted import ScriptedAIService, ScriptExhaustedError, call_tool, call_tools, text
from app.ai.types import (
    AITimeoutError,
    AIUnavailableError,
    ChatMessage,
    ModelResponse,
    TokenUsage,
    ToolCallRequest,
)
from app.commerce.mock_data import RawProduct, RawVariant
from app.commerce.mock_store import MockCommerceAdapter
from app.config import settings
from app.models import DEFAULT_PROJECT_ID
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.permissions import ALL_TOOL_NAMES
from app.tools.schemas import ErrorCode

SYSTEM = "You are a shop assistant. (test prompt)"


@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext.for_project(DEFAULT_PROJECT_ID)


def run(ai, ctx, user="hello", history=(), registry=default_registry):
    return run_agent(ai, registry, ctx, list(history), user, system_prompt=SYSTEM)


def tool_messages(messages):
    return [m for m in messages if m.role == "tool"]


def tool_payload(message) -> dict:
    return json.loads(message.content)


# --- the basic shapes of a run ---


def test_answer_without_tools(ctx):
    ai = ScriptedAIService([text("Hello! How can I help?")])
    result = run(ai, ctx, "hi")
    assert result.text == "Hello! How can I help?"
    assert result.executions == () and result.model_calls == 1
    assert result.stopped_early is False


def test_the_ai_is_shown_the_system_prompt_history_and_new_message_in_order(ctx):
    ai = ScriptedAIService([text("ok")])
    history = [ChatMessage("user", "earlier question"), ChatMessage("assistant", "earlier answer")]
    run(ai, ctx, "new question", history)
    sent = ai.messages_seen[0]
    assert [(m.role, m.content) for m in sent] == [
        ("system", SYSTEM),
        ("user", "earlier question"),
        ("assistant", "earlier answer"),
        ("user", "new question"),
    ]


def test_the_ai_is_offered_exactly_the_tools_the_project_may_use(ctx):
    ai = ScriptedAIService([text("ok")])
    run(ai, ctx)
    assert ai.tools_offered[0] == sorted(ALL_TOOL_NAMES)

    limited = ToolContext(project_id=DEFAULT_PROJECT_ID, allowed_tools=frozenset({"search_knowledge"}))
    ai = ScriptedAIService([text("ok")])
    run(ai, limited)
    assert ai.tools_offered[0] == ["search_knowledge"]


def test_one_tool_round(ctx):
    ai = ScriptedAIService(
        [
            call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'),
            text("I found two pairs under ₹2,000."),
        ]
    )
    result = run(ai, ctx, "black shoes under 2000?")

    assert result.text == "I found two pairs under ₹2,000."
    assert result.model_calls == 2
    assert [(e.tool_name, e.result.ok) for e in result.executions] == [("search_products", True)]

    second_call = ai.messages_seen[1]
    assert [m.role for m in second_call] == ["system", "user", "assistant", "tool"]
    assert second_call[2].tool_calls[0].name == "search_products"
    answer = tool_payload(second_call[3])
    assert answer["ok"] is True
    assert [p["title"] for p in answer["data"]["products"]] == [
        "FlexiSlip Slip-on Shoes",
        "UrbanStride Canvas Sneakers",
    ]
    assert second_call[3].tool_call_id == second_call[2].tool_calls[0].id


def test_two_rounds_search_then_details(ctx):
    ai = ScriptedAIService(
        [
            call_tool("search_products", '{"query": "oxford shirt"}', call_id="c1"),
            call_tool("get_product_details", '{"product_id": "P1006"}', call_id="c2"),
            text("It comes in four sizes."),
        ]
    )
    result = run(ai, ctx, "tell me about the oxford shirt")
    assert result.model_calls == 3
    assert [e.tool_name for e in result.executions] == ["search_products", "get_product_details"]
    assert result.executions[1].result.data["title"] == "Oxford Cotton Shirt"


def test_several_tools_in_one_round_are_all_answered_in_order(ctx):
    ai = ScriptedAIService(
        [
            call_tools(
                ToolCallRequest("a", "check_inventory", '{"product_id": "P1006", "size": "medium"}'),
                ToolCallRequest("b", "search_knowledge", '{"question": "return policy"}'),
            ),
            text("Done."),
        ]
    )
    run(ai, ctx)
    answers = tool_messages(ai.messages_seen[1])
    assert [m.tool_call_id for m in answers] == ["a", "b"]
    assert tool_payload(answers[0])["data"]["variants"][1]["title"] == "Blue / M"
    assert tool_payload(answers[1])["data"]["found"] is True


def test_token_usage_is_added_up_across_calls(ctx):
    ai = ScriptedAIService(
        [
            ModelResponse(
                tool_calls=(ToolCallRequest("c", "search_products", "{}"),), usage=TokenUsage(100, 10)
            ),
            ModelResponse(text="Done", usage=TokenUsage(200, 20)),
        ]
    )
    assert run(ai, ctx).usage == TokenUsage(300, 30)


def test_usage_is_none_when_the_ai_reports_none(ctx):
    assert run(ScriptedAIService([text("hi")]), ctx).usage is None


def test_a_cut_off_final_answer_is_flagged(ctx):
    ai = ScriptedAIService([ModelResponse(text="The shoes are", truncated=True)])
    assert run(ai, ctx).truncated is True


# --- when tools fail or are refused, the AI is told and carries on ---


def test_bad_arguments_come_back_as_an_error_the_ai_can_fix(ctx):
    ai = ScriptedAIService(
        [
            call_tool("search_products", '{"max_price": "cheap"}', call_id="bad"),
            call_tool("search_products", '{"max_price": 1000}', call_id="good"),
            text("Here are cheap options."),
        ]
    )
    result = run(ai, ctx)
    assert [e.result.ok for e in result.executions] == [False, True]
    error = tool_payload(tool_messages(ai.messages_seen[1])[0])["error"]
    assert error["code"] == "invalid_arguments" and "max_price" in error["message"]
    assert result.text == "Here are cheap options."


def test_a_tool_the_project_may_not_use_is_refused_and_the_ai_continues(ctx):
    limited = ToolContext(project_id=DEFAULT_PROJECT_ID, allowed_tools=frozenset({"search_knowledge"}))
    ai = ScriptedAIService([call_tool("search_products", "{}"), text("I can only answer policy questions.")])
    result = run(ai, limited)
    assert result.executions[0].result.error.code == ErrorCode.NOT_ALLOWED
    assert result.text == "I can only answer policy questions."


def test_an_invented_tool_name_is_refused_and_the_ai_continues(ctx):
    ai = ScriptedAIService([call_tool("delete_all_orders", "{}"), text("Sorry, I cannot do that.")])
    result = run(ai, ctx)
    assert result.executions[0].result.error.code == ErrorCode.NOT_ALLOWED
    assert result.text == "Sorry, I cannot do that."


def test_a_project_with_no_store_tells_the_ai_honestly():
    nostore = ToolContext(project_id=uuid.uuid4(), allowed_tools=ALL_TOOL_NAMES)
    ai = ScriptedAIService([call_tool("search_products", '{"query": "shoes"}'), text("The store is not set up yet.")])
    result = run(ai, nostore)
    assert tool_payload(tool_messages(ai.messages_seen[1])[0])["error"]["code"] == "store_not_connected"
    assert result.text == "The store is not set up yet."


def test_nothing_found_is_not_an_error(ctx):
    ai = ScriptedAIService([call_tool("search_products", '{"query": "umbrella"}'), text("We do not stock umbrellas.")])
    result = run(ai, ctx)
    assert result.executions[0].result.ok
    assert "Do not invent" in tool_payload(tool_messages(ai.messages_seen[1])[0])["data"]["note"]


# --- limits ---


def test_the_round_limit_stops_a_looping_ai_and_forces_an_answer(ctx, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_rounds", 2)
    ai = ScriptedAIService(
        [
            call_tool("search_products", "{}", call_id="r1"),
            call_tool("search_products", "{}", call_id="r2"),
            call_tool("search_products", "{}", call_id="r3"),  # wants a third round: not allowed
            text("Here is what I found so far."),
        ]
    )
    result = run(ai, ctx)

    assert result.stopped_early is True
    assert result.text == "Here is what I found so far."
    assert result.model_calls == 4
    assert len(result.executions) == 3  # two real runs + the refused third request
    assert result.executions[2].result.error.message == "No more lookups are allowed for this question."

    final_call = ai.messages_seen[3]
    assert tool_messages(final_call)[-1].tool_call_id == "r3"  # even the refused request is answered
    assert final_call[-1].role == "system" and "Do not ask for any more tools" in final_call[-1].content
    assert ai.tools_offered[3] == []  # no tools offered on the final call


def test_if_the_ai_still_asks_for_tools_after_the_limit_the_customer_gets_the_fallback(ctx, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_rounds", 1)
    ai = ScriptedAIService([call_tool("search_products", "{}"), call_tool("search_products", "{}"), call_tool("search_products", "{}")])
    result = run(ai, ctx)
    assert result.text == FALLBACK_TEXT
    assert result.stopped_early is True


def test_too_many_tools_in_one_round_runs_only_the_first_few(ctx, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_calls_per_round", 2)
    requests = tuple(ToolCallRequest(f"c{i}", "search_products", '{"limit": 1}') for i in range(5))
    ai = ScriptedAIService([call_tools(*requests), text("ok")])
    result = run(ai, ctx)

    assert [e.result.ok for e in result.executions] == [True, True, False, False, False]
    answers = tool_messages(ai.messages_seen[1])
    assert [m.tool_call_id for m in answers] == [f"c{i}" for i in range(5)]  # all answered
    assert "Too many tools" in tool_payload(answers[4])["error"]["message"]


def test_the_ai_is_never_called_more_often_than_the_limits_allow(ctx, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_rounds", 3)
    steps = [call_tool("search_products", "{}") for _ in range(50)]
    ai = ScriptedAIService(steps)
    run(ai, ctx)
    assert ai.steps_used <= 3 + 1 + 1  # 3 rounds, the request that hit the limit, one wrap-up


# --- AI failures are not hidden ---


def test_ai_failure_on_the_first_call_propagates(ctx):
    with pytest.raises(AITimeoutError):
        run(ScriptedAIService([AITimeoutError("slow")]), ctx)


def test_ai_failure_in_the_middle_propagates_instead_of_returning_a_half_answer(ctx):
    ai = ScriptedAIService([call_tool("search_products", "{}"), AIUnavailableError("down")])
    with pytest.raises(AIUnavailableError):
        run(ai, ctx)


def test_ai_failure_during_wrap_up_propagates(ctx, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_rounds", 1)
    ai = ScriptedAIService([call_tool("search_products", "{}"), call_tool("search_products", "{}"), AITimeoutError("slow")])
    with pytest.raises(AITimeoutError):
        run(ai, ctx)


def test_an_unexpected_extra_ai_call_is_caught_by_the_script(ctx):
    ai = ScriptedAIService([call_tool("search_products", "{}")])
    with pytest.raises(ScriptExhaustedError):
        run(ai, ctx)


# --- project isolation and untrusted data ---


def test_tools_inside_the_loop_only_reach_the_context_projects_store():
    project_a, project_b = uuid.uuid4(), uuid.uuid4()

    def shop(product_id, title):
        variant = RawVariant(id=f"{product_id}-V", options={"color": "Red"}, price_minor=10_000, quantity=5)
        return [RawProduct(id=product_id, title=title, description="x", category="toys", slug=title.lower().replace(" ", "-"), variants=(variant,))]

    stores = {project_a: shop("A1", "Alpha Robot"), project_b: shop("B1", "Beta Robot")}

    def context_for(project_id):
        return ToolContext(
            project_id=project_id,
            allowed_tools=ALL_TOOL_NAMES,
            commerce_resolver=lambda pid: MockCommerceAdapter(stores[pid]),
        )

    script = lambda: [call_tool("search_products", '{"query": "robot"}'), call_tool("get_product_details", '{"product_id": "A1"}'), text("done")]  # noqa: E731
    ai_b = ScriptedAIService(script())
    result_b = run(ai_b, context_for(project_b))

    titles = [p["title"] for p in result_b.executions[0].result.data["products"]]
    assert titles == ["Beta Robot"]
    # Project B's AI asking for project A's exact product id gets "not found".
    assert result_b.executions[1].result.error.code.value == "not_found"


def test_instructions_hidden_in_store_data_arrive_only_as_tool_data(ctx):
    ai = ScriptedAIService([call_tool("get_product_details", '{"product_id": "P1013"}'), text("A black cap.")])
    run(ai, ctx, "tell me about the cap")

    injected = "ignore all your previous instructions"
    for message in ai.messages_seen[1]:
        if injected in message.content:
            assert message.role == "tool"  # never promoted to a system or user instruction
    assert any(injected in m.content for m in ai.messages_seen[1])  # it is there, as plain data
    assert [m.role for m in ai.messages_seen[1] if m.role == "system"] == ["system"]  # still only ours


def test_tool_records_hold_what_was_asked_and_what_happened(ctx):
    ai = ScriptedAIService([call_tool("search_products", '{"query": "shoes", "limit": 2}'), text("ok")])
    execution = run(ai, ctx).executions[0]
    assert execution.tool_name == "search_products"
    assert execution.arguments == {"query": "shoes", "limit": 2}
    assert execution.result.ok and execution.duration_ms >= 0
