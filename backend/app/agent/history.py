"""Keeping the conversation history inside a size budget (Scope V2 5.6, plan task 2.12).

Until now only the number of messages was limited (the latest 20). That is not enough: a few long
answers can still make the request large, slow and expensive. V2 asks for the context length to be
managed, so the history is also cut to a character budget (`CHAT_HISTORY_MAX_CHARS`, about four
characters per token for English and Hinglish written in Latin letters).

The rules, in order:
1. The NEWEST messages are kept; the OLDEST are dropped first (follow-up questions refer to recent turns).
2. A message is kept whole or not at all (a half message could change its meaning).
3. Dropping is contiguous: once one message does not fit, everything older is dropped too, so the AI never
   sees a conversation with a hole in the middle.
4. The history always starts with a customer message (a conversation that opens with the assistant
   confuses some models).

Summarising the dropped part is a separate, bigger decision (it costs an extra AI call and can distort
facts): see open question D-064.
"""

import logging
from collections.abc import Sequence

from app.ai.types import ChatMessage

logger = logging.getLogger(__name__)


def fit_history(history: Sequence[ChatMessage], max_chars: int) -> list[ChatMessage]:
    """`history` is oldest first. Returns the part of it that fits `max_chars` characters of text."""
    kept: list[ChatMessage] = []
    used = 0
    for message in reversed(history):
        size = len(message.content)
        if used + size > max_chars:
            break
        kept.append(message)
        used += size
    kept.reverse()
    while kept and kept[0].role != "user":
        used -= len(kept[0].content)
        kept.pop(0)
    if len(kept) < len(history):
        logger.info(
            "history trimmed by size: kept %d of %d messages (%d characters, budget %d)",
            len(kept), len(history), used, max_chars,
        )
    return kept
