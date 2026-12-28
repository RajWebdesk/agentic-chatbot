"""Payment card numbers typed into the chat are removed before anything else sees them.

The assistant never needs a card number (payment happens on the store's own page), so one must not reach the AI
provider or the database. Email addresses and phone numbers are left alone: order lookup needs them, and the
retention clean-up removes them with the conversation (app/retention.py).

A run of digits counts as a card only when it looks like one (length, first digit) AND passes the check digit, so
order and tracking numbers are almost never touched.
"""

import re

CARD_REMOVED = "[card number removed]"

# 13 to 19 digits, optionally split by single spaces or dashes. Not part of a longer number, and not "+..." (a phone).
_CANDIDATE = re.compile(r"(?<![\w+])(?<!\d[ .-])[0-9](?:[ .-]?[0-9]){12,18}(?![ .-]?\d)")


def _passes_check_digit(digits: str) -> bool:
    total = 0
    for position, character in enumerate(reversed(digits)):
        value = int(character)
        if position % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _replace(match: re.Match[str]) -> str:
    digits = re.sub(r"[ .-]", "", match.group())
    looks_like_a_card = digits[0] in "23456" or digits[:2] in ("81", "82")
    return CARD_REMOVED if looks_like_a_card and _passes_check_digit(digits) else match.group()


def mask_card_numbers(text: str) -> str:
    return _CANDIDATE.sub(_replace, text)
