"""Plan task 3.13: the response check inside the agent loop (scripted AI, mock store: no key, no cost)."""

import pytest

from app.agent.grounding import check_grounding
from app.agent.loop import GROUNDING_FALLBACK_TEXT, run_agent
from app.ai.scripted import ScriptedAIService, call_tool, text
from app.ai.types import AIUnavailableError, ChatMessage, ModelResponse, TokenUsage
from app.config import settings
from app.models import DEFAULT_PROJECT_ID
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool

SEARCH = '{"query": "sneakers"}'


@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext.for_project(DEFAULT_PROJECT_ID)


@pytest.fixture
def product(ctx):
    """A real product from the mock store: its name, price text and link."""
    result = execute_tool(default_registry, "search_products", SEARCH, ctx).result
    first = result.data["products"][0]
    return first["title"], first["price_display"], first["url"]


def run(ai, ctx, user="show me sneakers", history=()):
    return run_agent(ai, default_registry, ctx, list(history), user, system_prompt="test prompt")


# --- grounded answers pass untouched ---


def test_a_grounded_answer_is_sent_as_it_is(ctx, product):
    title, price, url = product
    answer = f"{title} costs {price}: {url}"
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text(answer)])
    result = run(ai, ctx)
    assert (result.text, result.guard, result.guard_issues, result.model_calls) == (answer, "ok", (), 2)


def test_an_answer_with_no_money_or_links_is_ok(ctx):
    result = run(ScriptedAIService([text("Hello! How can I help?")]), ctx, user="hi")
    assert result.guard == "ok" and result.model_calls == 1


# --- enforce: one correction, then a safe message ---


def test_an_invented_price_is_corrected_with_one_retry(ctx, product):
    title, price, url = product
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text(f"{title} costs ₹99999."), text(f"{title} costs {price}.")])
    result = run(ai, ctx)
    assert result.text == f"{title} costs {price}."
    assert result.guard == "corrected" and result.model_calls == 3
    assert any("99999" in issue for issue in result.guard_issues)


def test_the_ai_is_told_what_was_wrong_and_may_not_use_tools_when_correcting(ctx, product):
    title, price, _ = product
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), text(f"It is {price}.")])
    run(ai, ctx)
    correction = ai.messages_seen[2][-1]
    assert correction.role == "system" and "99999" in correction.content and "ONLY" in correction.content
    assert ai.tools_offered[2] == []  # it may only re-write the answer


def test_the_draft_that_was_refused_is_shown_to_the_ai_during_the_correction(ctx, product):
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), text("It is fine.")])
    run(ai, ctx)
    assert any(m.role == "assistant" and m.content == "It is ₹99999." for m in ai.messages_seen[2])


def test_a_second_bad_answer_gets_the_safe_message(ctx, product):
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), text("It is ₹88888.")])
    result = run(ai, ctx)
    assert result.text == GROUNDING_FALLBACK_TEXT and result.guard == "replaced" and result.model_calls == 3


def test_asking_for_tools_instead_of_correcting_gets_the_safe_message(ctx, product):
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), call_tool("search_products", SEARCH)])
    assert run(ai, ctx).text == GROUNDING_FALLBACK_TEXT


def test_if_the_ai_fails_during_the_correction_the_customer_still_gets_a_safe_answer(ctx, product):
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), AIUnavailableError("busy")])
    result = run(ai, ctx)
    assert result.text == GROUNDING_FALLBACK_TEXT and result.guard == "replaced"


def test_the_safe_message_is_itself_grounded():
    assert check_grounding(GROUNDING_FALLBACK_TEXT, tool_results="") == []


def test_an_invented_link_is_corrected(ctx, product):
    title, price, url = product
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("See https://shop.invented.test/x"), text(f"See {url}")])
    result = run(ai, ctx)
    assert result.text == f"See {url}" and result.guard == "corrected"


def test_a_price_in_the_wrong_currency_is_corrected(ctx, product):
    title, price, _ = product
    number = price.replace("₹", "").replace(",", "")
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text(f"It costs ${number}."), text(f"It costs {price}.")])
    result = run(ai, ctx)
    assert result.guard == "corrected" and any("USD" in issue for issue in result.guard_issues)


def test_the_retry_is_counted_in_calls_and_tokens(ctx, product):
    _, price, _ = product
    steps = [
        ModelResponse(tool_calls=call_tool("search_products", SEARCH).tool_calls, usage=TokenUsage(100, 10)),
        ModelResponse(text="It is ₹99999.", usage=TokenUsage(200, 20)),
        ModelResponse(text=f"It is {price}.", usage=TokenUsage(300, 30)),
    ]
    result = run(ScriptedAIService(steps), ctx)
    assert result.model_calls == 3 and result.usage == TokenUsage(600, 60)


# --- what an answer may rely on ---


def test_a_follow_up_may_repeat_a_price_from_an_earlier_answer(ctx):
    history = [ChatMessage("user", "price?"), ChatMessage("assistant", "The Hydrogen costs ₹600.")]
    result = run(ScriptedAIService([text("Yes, the Hydrogen is ₹600.")]), ctx, "and again?", history)
    assert result.guard == "ok"


def test_a_follow_up_may_not_invent_a_new_price(ctx):
    history = [ChatMessage("user", "price?"), ChatMessage("assistant", "The Hydrogen costs ₹600.")]
    ai = ScriptedAIService([text("Now it is ₹650."), text("I don't have another price.")])
    result = run(ai, ctx, "and now?", history)
    assert result.text == "I don't have another price." and result.guard == "corrected"


def test_the_customers_own_number_may_be_repeated(ctx):
    result = run(ScriptedAIService([text("I could not find anything under ₹700.")]), ctx, "anything under 700 rupees?")
    assert result.guard == "ok"


# --- the other modes ---


def test_log_mode_sends_the_answer_unchanged_but_records_the_problem(ctx, product, monkeypatch, caplog):
    monkeypatch.setattr(settings, "response_checks", "log")
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It costs ₹99999.")])
    with caplog.at_level("WARNING", logger="app.agent.loop"):
        result = run(ai, ctx)
    assert result.text == "It costs ₹99999." and result.guard == "logged" and result.model_calls == 2
    assert result.guard_issues and any("response check failed" in r.message for r in caplog.records)


def test_off_mode_does_not_check(ctx, product, monkeypatch):
    monkeypatch.setattr(settings, "response_checks", "off")
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It costs ₹99999.")])
    result = run(ai, ctx)
    assert result.text == "It costs ₹99999." and result.guard == "off" and result.guard_issues == ()


def test_enforce_is_the_default():
    assert settings.response_checks == "enforce"


def test_a_failed_check_is_logged_for_the_developer(ctx, product, caplog):
    ai = ScriptedAIService([call_tool("search_products", SEARCH), text("It is ₹99999."), text("It is ₹88888.")])
    with caplog.at_level("WARNING", logger="app.agent.loop"):
        run(ai, ctx)
    messages = " | ".join(r.message for r in caplog.records)
    assert "response check failed" in messages and "still ungrounded" in messages


# ---------------------------------------------------------------- links the store owner saved (D-098)


def test_the_stores_own_website_may_be_given_without_a_tool(ctx):
    answer = "Our website is https://shop.example.test/"
    result = run_agent(
        ScriptedAIService([text(answer)]), default_registry, ctx, [], "what is your website?", system_prompt="test prompt",
        store_facts="https://shop.example.test",
    )
    assert (result.text, result.guard) == (answer, "ok")


def test_a_different_website_is_still_refused(ctx):
    bad = "Our website is https://shop.example.test.evil.example/"
    result = run_agent(
        ScriptedAIService([text(bad), text(bad)]), default_registry, ctx, [], "what is your website?", system_prompt="test prompt",
        store_facts="https://shop.example.test",
    )
    assert result.text == GROUNDING_FALLBACK_TEXT
