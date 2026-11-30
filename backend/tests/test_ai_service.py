"""Phase 2 tests: the AI service layer (no network, no real AI)."""

import pytest

from app.ai.factory import get_ai_service
from app.ai.fake import FakeAIService
from app.ai.types import AIConfigError, AITimeoutError, ChatMessage
from app.config import settings


def test_fake_ai_replies_to_latest_user_message():
    ai = FakeAIService()
    reply = ai.generate_reply(
        [
            ChatMessage("user", "Hello"),
            ChatMessage("assistant", "Hi!"),
            ChatMessage("user", "Do you sell shoes?"),
        ]
    )
    assert "Do you sell shoes?" in reply
    assert "2 message(s)" in reply


def test_fake_ai_records_what_it_was_sent():
    ai = FakeAIService()
    conversation = [ChatMessage("user", "Hello")]
    ai.generate_reply(conversation)
    assert ai.calls == [conversation]


def test_fake_ai_handles_conversation_without_user_message():
    reply = FakeAIService().generate_reply([ChatMessage("system", "Be helpful")])
    assert "did not receive a question" in reply


def test_fake_ai_can_simulate_failure():
    ai = FakeAIService(error=AITimeoutError("too slow"))
    with pytest.raises(AITimeoutError):
        ai.generate_reply([ChatMessage("user", "Hello")])


def test_factory_returns_fake_by_default():
    assert settings.ai_provider == "fake"
    assert isinstance(get_ai_service(), FakeAIService)


def test_factory_rejects_unknown_provider(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ai_provider", "something-else")
    with pytest.raises(AIConfigError):
        get_ai_service()


def test_api_key_is_hidden_when_settings_are_printed(monkeypatch: pytest.MonkeyPatch):
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test-not-a-real-key"))
    assert "sk-test-not-a-real-key" not in repr(settings)
    assert "sk-test-not-a-real-key" not in str(settings)
