"""Checking that an answer only uses facts it was given (Scope V2 section 8, plan task 3.13).

The assistant must never invent a price, a currency or a link. The prompt asks it not to, and the
evaluation measures how often it fails; this module is the safety net that runs on EVERY real answer
before it reaches the customer.

An answer is checked against what it was allowed to know:
  * the results of the tools run for this question (prices and links),
  * the assistant's own earlier answers in the conversation (a follow-up may repeat a price it already
    gave, and those answers were checked when they were sent),
  * what the store owner saved for customers: website, greeting and notes (D-098),
  * the customer's own messages (only numbers: "under 700 rupees" lets the answer say 700),
  * the amounts in a file the customer just sent (D-104): "your receipt shows ₹999".

What is checked, and what is not:
  * every money amount written with a currency sign or word (₹, Rs, INR, $, USD) must be known;
  * a known number shown in a DIFFERENT currency ("$600" for a ₹600 product) is refused;
  * every web address must appear in the tool results or earlier answers.
  Other numbers (days, sizes, phone numbers) are not money and are not checked here: that is a limit,
  not a guarantee. Amounts written after the number ("600 dollars") are not recognised either.

The same functions are used by the evaluation harness (`evals/checks.py`), so tests and live answers
follow identical rules.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.tools.executor import ToolExecution

# "Rs", "INR" and "USD" only count as a currency when they are a separate word: otherwise the end
# of "orders 2 working days" would be read as "Rs 2". "$" counts anywhere ("US$600" too).
# Group 1 is the currency marker, group 2 the number.
_AMOUNT = re.compile(r"(₹|\$|€|£|(?<![A-Za-z])(?:Rs\.?|INR|USD|EUR|GBP|AED|CAD|AUD|SGD|CHF|SEK|NOK|DKK|NZD|JPY|CNY|HKD|ZAR|BRL|MXN|PLN|SAR|QAR|KWD|MYR|THB|IDR|VND|KRW|NPR|LKR|BDT|PKR))\s?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)
# The same written after the number: "600 dollars", "5€", "999 INR". Group 1 is the number, group 2 the currency.
_AMOUNT_AFTER = re.compile(r"(?<![\w.,])(\d[\d,]*(?:\.\d+)?)\s?(€|£|₹|(?:rupees?|dollars?|euros?|INR|USD|EUR|GBP|AED|CAD|AUD|SGD|CHF|SEK|NOK|DKK|NZD|JPY|CNY|HKD|ZAR|BRL|MXN|PLN|SAR|QAR|KWD|MYR|THB|IDR|VND|KRW|NPR|LKR|BDT|PKR)(?![A-Za-z]))", re.IGNORECASE)
_CURRENCY_OF_MARKER = {
    "₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "rupee": "INR", "rupees": "INR", "$": "USD", "usd": "USD", "dollar": "USD",
    "dollars": "USD", "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "£": "GBP", "gbp": "GBP", "aed": "AED", "cad": "CAD",
    "aud": "AUD", "sgd": "SGD",
    **{code.lower(): code for code in "CHF SEK NOK DKK NZD JPY CNY HKD ZAR BRL MXN PLN SAR QAR KWD MYR THB IDR VND KRW NPR LKR BDT PKR".split()},
}
# Claims that something was DONE. A cart changes only when the cart tool says so, and the assistant cannot send a return,
# refund or cancellation at all (only the customer's Confirm button does), so an unbacked claim is as bad as a made-up price.
_CART_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)?(?: now| just| already)? (?:added|removed|updated|put)\b[^.!?\n]{0,80}\b(?:cart|bag|basket)\b|"
    r"(?:has|have) been (?:added to|removed from|updated in) (?:your|the) (?:shopping )?(?:cart|bag|basket)\b)",
    re.IGNORECASE,
)
_SENT_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)?(?: now| just| already)? (?:sent|submitted|placed|processed|issued|cancell?ed|refunded)\b"
    r"[^.!?\n]{0,60}\b(?:return|refund|exchange|order)\b|"
    r"(?:your|the) (?:return|refund|exchange|cancellation)(?: request)? (?:has been|was|is now) "
    r"(?:sent|submitted|placed|processed|approved|issued|completed)\b)",
    re.IGNORECASE,
)
_CONDITIONAL = re.compile(r"\b(?:once|after|if|when|until|before|whether)\b", re.IGNORECASE)
# A number the CUSTOMER typed may be repeated only when the sentence is about their budget or denies it, never to state a price.
_BUDGET_TALK = re.compile(
    r"\b(?:under|below|within|budget|less|more|over|above|around|upto|up to|between|range|max(?:imum)?|min(?:imum)?|not|cannot|"
    r"can't|don't|unable|no(?= (?:\w+ ){0,2}?(?:products?|items?|options?|results?|matches|one|ones)\b)|kam|tak|andar|neeche|upar|nahi|nahin)\b|n't\b",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s)>\]\"']+")
# In an ANSWER an address is read exactly as the chat widget links it (public/widget.js). Stopping at a quote or bracket, as above,
# would check only the trusted beginning of "https://shop.example'@other.example" while the shopper is sent to other.example.
_ANSWER_URL = re.compile(r"\]\((https?://[^\s)]+)\)|(https?://[^\s<>()\[\]]+)")
_EMPHASIS = re.compile(r"(?<=[\d\s₹$€£.])[*_`~]+|[*_`~]+(?=[\d\s₹$€£])")  # "₹**1**" is a price too
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class Violation:
    kind: str  # "price", "currency", "link" or "action"
    detail: str  # short and safe to put in a log or a correction request

    def __str__(self) -> str:
        return self.detail


def normalise_amount(raw: str) -> str:
    """'1,299.00' -> '1299'. Lets '₹1,299', '1299' and 'Rs 1,299.00' be compared."""
    cleaned = raw.replace(",", "")
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned


def _money(text: str) -> list[tuple[str, str]]:
    """(currency marker, number) for every amount of money written in the text."""
    before = _AMOUNT.findall(text)
    rest = _AMOUNT.sub(" ", text)  # so "₹5 USD" is not counted twice
    return [*before, *((marker, number) for number, marker in _AMOUNT_AFTER.findall(rest))]


def amounts_in(text: str) -> set[str]:
    return {normalise_amount(number) for _, number in _money(text)}


def priced_amounts_in(text: str) -> set[tuple[str, str]]:
    """Each amount with its currency: ('INR', '1499') for '₹1,499', ('USD', '600') for '$600'."""
    return {
        (_CURRENCY_OF_MARKER[marker.lower()], normalise_amount(number))
        for marker, number in _money(text)
    }


def numbers_in(text: str) -> set[str]:
    return {normalise_amount(m) for m in _NUMBER.findall(text)}


def urls_in(text: str) -> list[str]:
    """Web addresses in the text, without the full stop or comma that may follow one in a sentence."""
    return [url.rstrip(".,;:!?") for url in _URL.findall(text)]


def answer_urls(answer: str) -> list[str]:
    """The addresses a shopper could click in this answer, without trailing punctuation, quotes or emphasis marks."""
    return [(target or bare).rstrip(".,;:!?'\"*_`~\\/") for target, bare in _ANSWER_URL.findall(answer)]


def tool_results_text(executions: Sequence[ToolExecution]) -> str:
    """What the tools returned, as one piece of text to search in."""
    return " ".join(json.dumps(e.result.model_dump(mode="json"), ensure_ascii=False) for e in executions)


def check_grounding(
    answer: str,
    *,
    tool_results: str,
    earlier_answers: Sequence[str] = (),
    customer_messages: Sequence[str] = (),
    store_facts: str = "",
    done: frozenset[str] | None = None,
    file_facts: str = "",
) -> list[Violation]:
    """Everything in `answer` that it had no source for. Empty means the answer is grounded."""
    known_text = " ".join([tool_results, *earlier_answers, store_facts])
    # A file the customer sent may be quoted for its amounts only: never for its links or for claims that something was done.
    priced_text = f"{known_text} {file_facts}"
    known_prices = priced_amounts_in(priced_text)
    known_numbers = {number for _, number in known_prices}
    known_amounts = amounts_in(priced_text) | numbers_in(file_facts)
    customer_numbers = numbers_in(" ".join(customer_messages))
    # A customer's own number counts only in a sentence about their budget (or refusing it): "it costs ₹1" is not confirmed
    # just because the customer typed 1.
    stated_as_price: set[str] = set()
    plain = _EMPHASIS.sub("", answer)
    for sentence in re.split(r"(?<=[.!?।])\s+|\n", plain):
        if not _BUDGET_TALK.search(sentence):
            stated_as_price |= amounts_in(sentence)
    allowed_numbers = known_amounts | (customer_numbers - stated_as_price)

    violations: list[Violation] = []
    shown = priced_amounts_in(plain)

    unknown = sorted({number for number in amounts_in(plain) if number not in allowed_numbers})
    for number in unknown:
        written = sorted(f"{currency} {n}" for currency, n in shown if n == number)
        violations.append(Violation("price", f"the amount {', '.join(written)} does not appear in any tool result"))

    for currency, number in sorted(shown):
        if number in known_numbers and (currency, number) not in known_prices:
            known = sorted(c for c, n in known_prices if n == number)
            violations.append(
                Violation("currency", f"{number} is shown in {currency} but the tool results give it in {', '.join(known)}")
            )

    # Tool results are JSON: undo its escapes, then compare WHOLE addresses (a shortened one can be another website).
    readable = known_text.replace("\\/", "/").replace("\\n", " ").replace("\\r", " ").replace("\\t", " ")
    known_links = {link.rstrip("/*_\\") for link in urls_in(readable)}
    for url in dict.fromkeys(answer_urls(answer)):  # each address once, in order
        if url not in known_links:
            violations.append(Violation("link", f"the link {url} does not appear in any tool result"))
    if done is not None:  # the names of the tools that succeeded for this message
        violations.extend(_unbacked_claims(plain.replace("\u2019", "'"), known_text, done))
    return violations


def _unbacked_claims(answer: str, known_text: str, done: frozenset[str]) -> list[Violation]:
    """Claims of a finished action with no successful tool behind them. Quoting a policy or an earlier answer is fine."""
    checks = (
        (_CART_CLAIM, {"change_cart"}, "the cart was not changed: no tool did that, so do not say it was"),
        (_SENT_CLAIM, {"lookup_order", "request_human_help"}, "nothing was sent or processed: no tool did that, so do not say it was"),
    )
    found = []
    for claim, tools, detail in checks:
        if done & tools or claim.search(known_text):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n", answer):
            match = claim.search(sentence)
            if match and not _CONDITIONAL.search(sentence[: match.start()]):
                found.append(Violation("action", detail))
                break
    return found
