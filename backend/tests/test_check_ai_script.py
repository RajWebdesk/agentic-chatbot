"""The AI connection check script (tested with a scripted AI: no real call)."""

import pytest
from pydantic import SecretStr

from app.ai.scripted import ScriptedAIService, call_tool, text
from app.ai.types import AITimeoutError, ModelResponse, TokenUsage
from app.config import settings
from scripts import check_ai

FAKE_KEY = "AIza-test-not-a-real-gemini-key-123456"


def test_a_working_provider_passes_both_checks(capsys):
    ai = ScriptedAIService(
        [
            ModelResponse(text="pong", usage=TokenUsage(10, 2)),
            call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'),
            # check 3, the full round trip: ask for the tool, then answer from its result
            call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'),
            text("Yes, two pairs."),
        ]
    )
    assert check_ai.run_checks(ai) is True
    out = capsys.readouterr().out
    assert "pong" in out and "asked for: search_products" in out
    assert "tool run:  search_products  ok=True" in out and "Yes, two pairs." in out


def test_a_cut_off_reply_is_reported_as_a_problem(capsys):
    ai = ScriptedAIService(
        [ModelResponse(text="po", truncated=True), call_tool("search_products"), call_tool("search_products"), text("ok")]
    )
    assert check_ai.run_checks(ai) is False
    assert "AI_MAX_OUTPUT_TOKENS" in capsys.readouterr().out


def test_an_ai_that_ignores_the_tools_is_reported(capsys):
    ai = ScriptedAIService([text("pong"), text("Yes, we have shoes!"), text("Yes, we have shoes!")])
    assert check_ai.run_checks(ai) is False
    out = capsys.readouterr().out
    assert "without using a tool" in out and "no tool was used" in out.lower()


def test_failures_are_reported_not_raised(capsys):
    ai = ScriptedAIService([AITimeoutError("slow"), AITimeoutError("slow"), AITimeoutError("slow")])
    assert check_ai.run_checks(ai) is False
    assert capsys.readouterr().out.count("AITimeoutError") == 3


def test_the_key_is_never_printed(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(FAKE_KEY))
    monkeypatch.setattr(settings, "gemini_model", "gemini-test")
    text_out = "\n".join(check_ai.describe_settings())
    assert FAKE_KEY not in text_out
    assert "key:               set" in text_out
    assert "FREE key" in text_out  # the privacy reminder appears for unpaid keys


def test_with_the_fake_provider_it_refuses_to_pretend(capsys):
    assert settings.ai_provider == "fake"  # the test run forces this (tests/conftest.py)
    assert check_ai.main() == 2
    assert "nothing real to check" in capsys.readouterr().out
