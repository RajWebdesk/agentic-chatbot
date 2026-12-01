"""Checks that the configured AI provider really works, using two tiny invented messages.

Run from the backend folder:   uv run python -m scripts.check_ai

It prints the settings in use (never the key itself), sends a harmless test message, and
then checks that the AI can ASK for a tool (the tool is not run). Only invented test text
is sent, never real customer data. A real call may cost a little (free on a free key).
"""

import sys

from app.ai.base import AIService
from app.ai.factory import get_ai_service
from app.ai.types import AIServiceError, ChatMessage
from app.config import settings
from app.tools.default_registry import default_registry
from app.tools.permissions import ALL_TOOL_NAMES


def describe_settings() -> list[str]:
    """Settings in words. The key is reported only as 'set' or 'NOT set'."""
    provider = settings.ai_provider
    key = {"openai": settings.openai_api_key, "gemini": settings.gemini_api_key}.get(provider)
    model = {"openai": settings.openai_model, "gemini": settings.gemini_model}.get(provider)
    lines = [
        f"provider:          {provider}",
        f"model:             {model or '(not set)'}",
        f"key:               {'set' if key and key.get_secret_value() else 'NOT set'}",
        f"environment:       {settings.environment}",
        f"max output tokens: {settings.ai_max_output_tokens}",
        f"reasoning effort:  {settings.ai_reasoning_effort or '(not set)'}",
    ]
    if provider == "gemini":
        lines.append(f"key declared paid: {settings.gemini_key_is_paid}")
        if not settings.gemini_key_is_paid:
            lines.append("NOTE: treated as a FREE key. Google may use and read what is sent: test data only.")
    return lines


def run_checks(ai: AIService) -> bool:
    """Run both checks. Returns True if everything worked."""
    ok = True

    print("\n1) Plain message")
    try:
        response = ai.generate([ChatMessage("user", "Reply with exactly one word: pong")])
        print(f"   reply:     {response.text!r}")
        print(f"   usage:     {response.usage}")
        print(f"   truncated: {response.truncated}")
        if response.truncated or not response.text:
            ok = False
            print("   PROBLEM: the reply was empty or cut off. Raise AI_MAX_OUTPUT_TOKENS (thinking models need room).")
    except AIServiceError as error:
        ok = False
        print(f"   FAILED: {type(error).__name__}: {error}")

    print("\n2) Can the AI ask for a tool? (the tool is NOT run)")
    try:
        response = ai.generate(
            [
                ChatMessage(
                    "system",
                    "You are a shop assistant. Use the tools to look things up. Never guess products or prices.",
                ),
                ChatMessage("user", "Do you have black shoes under 2000 rupees?"),
            ],
            default_registry.definitions(ALL_TOOL_NAMES),
        )
        if response.tool_calls:
            for call in response.tool_calls:
                print(f"   asked for: {call.name}  arguments: {call.arguments}")
        else:
            ok = False
            print(f"   PROBLEM: it answered without using a tool: {response.text!r}")
    except AIServiceError as error:
        ok = False
        print(f"   FAILED: {type(error).__name__}: {error}")

    return ok


def main() -> int:
    print("Settings in use")
    for line in describe_settings():
        print("  " + line)

    if settings.ai_provider == "fake":
        print("\nAI_PROVIDER is 'fake', so there is nothing real to check. Set AI_PROVIDER=gemini in backend/.env.")
        return 2
    try:
        ai = get_ai_service()
    except AIServiceError as error:
        print(f"\nCannot start: {error}")
        return 2

    ok = run_checks(ai)
    print("\nRESULT:", "everything worked" if ok else "something needs attention (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
