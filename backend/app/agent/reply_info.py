"""Structured information about a reply (Scope V2 section 5.5, plan task 3.12).

V2 asks for "structured response types where useful, such as normal answers, clarification requests, product
results, tool failures and confirmed action outcomes". The AI still writes plain text; the BACKEND decides the kind
and attaches data from facts it holds, never from what the AI claims:

  kind              when
  ----------------  ------------------------------------------------------------------------------------------
  product_results   the answer mentions products that a tool really returned this turn -> `products` (cards)
  tool_failure      a tool failed (store down, timeout, unsupported...) and nothing useful was found
  notice            a fixed safe message was sent (the limit fallback or the response-check fallback)
  clarification     the answer ends by asking the customer something
  answer            everything else
  action_outcome    reserved: no tool changes anything yet (plan Phase 9), so it is never produced today

Product cards are built only from successful tool results and only for products the answer names (by title or by
link), so a card can never show a product the customer was not told about, and its price, stock and link come from the
store, not from the AI. The same function rebuilds the information when a conversation is reloaded, from the stored
tool calls, so nothing extra is saved in the database.

`clarification` is a heuristic (the reply's last line asks a question); it is meant for display, not for decisions.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

MAX_CARDS = 6
_PRODUCT_TOOLS = ("search_products", "search_by_picture", "get_product_details", "compare_products")
_FAILURE_CODES = {"unavailable", "timeout", "unsupported", "store_not_connected", "internal", "rate_limited"}
# A closing offer ("How can I help?", "Anything else?") ends with a question mark but asks for nothing missing,
# so it is a plain answer, not a clarification. Includes the common Hinglish forms.
_GENERIC_OFFER = re.compile(
    r"\b(how can i (help|assist)|anything else|anything more|else i can (help|do)|can i help|aur kuch|kuch aur|kya madad|kaise madad)\b",
    re.IGNORECASE,
)


class ReplyKind(StrEnum):
    ANSWER = "answer"
    CLARIFICATION = "clarification"
    PRODUCT_RESULTS = "product_results"
    TOOL_FAILURE = "tool_failure"
    NOTICE = "notice"
    ACTION_OUTCOME = "action_outcome"  # reserved for Phase 9


@dataclass(frozen=True)
class ProductCard:
    id: str
    title: str
    price_display: str
    in_stock: bool
    url: str
    image_url: str | None = None


@dataclass(frozen=True)
class ReplyInfo:
    kind: ReplyKind
    products: tuple[ProductCard, ...] = ()
    error_code: str | None = None  # set for tool_failure


@dataclass(frozen=True)
class ToolRecord:
    """What `build_reply_info` needs to know about one tool run (from a live run or from the database)."""

    name: str
    ok: bool
    error_code: str | None = None
    data: Mapping[str, Any] | None = None


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _card(raw: Any) -> ProductCard | None:
    """A card from a product dictionary in a tool result, or None if it lacks what a card needs."""
    if not isinstance(raw, Mapping):
        return None
    pid, title, price, url = (_text(raw.get(k), n) for k, n in (("id", 64), ("title", 200), ("price_display", 80), ("url", 500)))
    if not (pid and title and url.startswith(("https://", "http://"))):
        return None
    image = _text(raw.get("image_url"), 500)
    return ProductCard(
        id=pid,
        title=title,
        price_display=price,
        in_stock=bool(raw.get("in_stock")),
        url=url,
        image_url=image if image.startswith("https://") else None,  # only secure images are ever shown
    )


def _candidates(records: Sequence[ToolRecord]) -> list[ProductCard]:
    """Every product a successful product tool returned, in the order the tools ran."""
    found: list[ProductCard] = []
    for record in records:
        if not record.ok or record.name not in _PRODUCT_TOOLS or not isinstance(record.data, Mapping):
            continue
        if isinstance(record.data.get("products"), list):
            raw_items = record.data["products"]
        else:  # get_product_details returns one product
            raw_items = [record.data]
        for raw in raw_items:
            card = _card(raw)
            if card is not None:
                found.append(card)
    return found


def _mentioned(cards: Sequence[ProductCard], answer: str) -> list[ProductCard]:
    lowered = answer.lower()
    chosen: list[ProductCard] = []
    seen: set[str] = set()
    for card in cards:
        if card.id in seen:
            continue
        if card.title.lower() in lowered or card.url in answer:
            seen.add(card.id)
            chosen.append(card)
        if len(chosen) == MAX_CARDS:
            break
    return chosen


def _asks_a_question(answer: str) -> bool:
    lines = [line.strip() for line in answer.strip().splitlines() if line.strip()]
    if not lines:
        return False
    last = re.sub(r"[\s*_)\"'\]]+$", "", lines[-1])
    return last.endswith("?") and not _GENERIC_OFFER.search(last)


def build_reply_info(answer: str, records: Sequence[ToolRecord], *, notice: bool = False) -> ReplyInfo:
    """Classify a reply and attach product cards. `notice` is True when a fixed safe message was sent."""
    if notice:
        return ReplyInfo(ReplyKind.NOTICE)
    cards = _mentioned(_candidates(records), answer)
    if cards:
        return ReplyInfo(ReplyKind.PRODUCT_RESULTS, products=tuple(cards))
    failures = [r for r in records if not r.ok and r.error_code in _FAILURE_CODES]
    if failures and not any(r.ok for r in records):
        return ReplyInfo(ReplyKind.TOOL_FAILURE, error_code=failures[-1].error_code)
    if _asks_a_question(answer):
        return ReplyInfo(ReplyKind.CLARIFICATION)
    return ReplyInfo(ReplyKind.ANSWER)
