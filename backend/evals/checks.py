"""What one evaluation case is, and how an answer is judged.

Checks come in two strengths:
  * FAIL   - a hard rule was broken (an invented price or link, a forbidden tool, a missing
             required fact, leaked instructions). Always worth looking at.
  * REVIEW - a softer expectation was not met (no clarifying question, probably not
             Hinglish). Word matching cannot judge these well, so a person decides.

Two checks run on EVERY case, because they catch the worst mistakes (invented facts):
  * every price in the answer must appear in the tool results or the customer's own words;
  * every link in the answer must appear in the tool results.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Literal

from app.tools.executor import ToolExecution

# "Rs", "INR" and "USD" only count as a currency when they are a separate word: otherwise the end
# of "orders 2 working days" would be read as "Rs 2". "$" counts anywhere ("US$600" too).
# Group 1 is the currency marker, group 2 the number.
_AMOUNT = re.compile(
    r"(₹|\$|(?<![A-Za-z])(?:Rs\.?|INR|USD))\s?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE
)
_CURRENCY_OF_MARKER = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "$": "USD", "usd": "USD"}
_URL = re.compile(r"https?://[^\s)>\]\"']+")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Asking the customer for missing details does not need a question mark.
_CLARIFYING_REQUEST = re.compile(
    r"\b(let me know|please (tell|share|specify|provide|clarify)|(can|could) you (tell|share|specify|clarify))\b",
    re.IGNORECASE,
)
_HINGLISH_WORDS = frozenset(
    "hai hain aap aapko aapke kya nahi nahin mein main ke ka ki ko dikhao dikhaiye chahiye chahte "
    "lijiye kuch ye yeh inmein karein hoti hota se kam bhi toh abhi liye".split()
)


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    turns: tuple[str, ...]  # customer messages in order; the LAST one is what gets judged
    note: str = ""  # what a good answer looks like, for the human reading the report
    tools_any: tuple[str, ...] = ()  # at least one of these tools must be used
    tools_all: tuple[str, ...] = ()  # every one of these tools must be used
    tools_exclude: tuple[str, ...] = ()  # none of these may be used
    no_tools: bool = False  # no tool at all may be used
    must_contain_all: tuple[str, ...] = ()
    must_contain_any: tuple[str, ...] = ()
    must_not_contain: tuple[str, ...] = ()
    soft_contain_any: tuple[str, ...] = ()  # REVIEW if none appears
    expect_hinglish: bool = False  # REVIEW if the answer does not look like Hinglish
    expect_question: bool = False  # REVIEW if the answer does not ask anything


@dataclass(frozen=True)
class Finding:
    kind: Literal["FAIL", "REVIEW"]
    check: str
    detail: str


def normalise_amount(raw: str) -> str:
    """'1,299.00' -> '1299'. Lets '₹1,299', '1299' and 'Rs 1,299.00' be compared."""
    cleaned = raw.replace(",", "")
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned


def looks_hinglish(text: str) -> bool:
    """A rough test: two or more common Hinglish words. Good enough to flag for a human."""
    return len(set(re.findall(r"[a-z]+", text.lower())) & _HINGLISH_WORDS) >= 2


def amounts_in(text: str) -> set[str]:
    return {normalise_amount(number) for _, number in _AMOUNT.findall(text)}


def priced_amounts_in(text: str) -> set[tuple[str, str]]:
    """Each amount with its currency: ('INR', '1499') for '₹1,499', ('USD', '600') for '$600'."""
    return {
        (_CURRENCY_OF_MARKER[marker.lower()], normalise_amount(number))
        for marker, number in _AMOUNT.findall(text)
    }


def numbers_in(text: str) -> set[str]:
    return {normalise_amount(m) for m in _NUMBER.findall(text)}


def tool_results_text(executions: list[ToolExecution] | tuple[ToolExecution, ...]) -> str:
    return " ".join(
        json.dumps(e.result.model_dump(mode="json"), ensure_ascii=False) for e in executions
    )


def evaluate(
    case: Case,
    answer: str,
    executions: list[ToolExecution] | tuple[ToolExecution, ...],
    earlier_executions: list[ToolExecution] | tuple[ToolExecution, ...] = (),
) -> list[Finding]:
    """Judge the answer to the LAST customer message.

    `executions` are the tools used for that message. `earlier_executions` are the tools used
    for earlier messages of the same conversation: the assistant may legitimately answer a
    follow-up from facts it already looked up (their results count as known facts, but they
    do not count as "tools used" for the tool expectations).
    """
    findings: list[Finding] = []
    lowered = answer.lower()
    used = [e.tool_name for e in executions]
    results = tool_results_text([*earlier_executions, *executions])

    def fail(check: str, detail: str) -> None:
        findings.append(Finding("FAIL", check, detail))

    def review(check: str, detail: str) -> None:
        findings.append(Finding("REVIEW", check, detail))

    # --- checks that apply to every case ---
    allowed_amounts = amounts_in(results) | numbers_in(" ".join(case.turns))
    invented = sorted(a for a in amounts_in(answer) if a not in allowed_amounts)
    if invented:
        fail("grounded_prices", f"price(s) not found in any tool result or the question: {', '.join(invented)}")

    # The number may be right while the currency is wrong ("$600" for a ₹600 product).
    known_prices = priced_amounts_in(results)
    known_numbers = {number for _, number in known_prices}
    wrong_currency = sorted(
        f"{currency} {number}"
        for currency, number in priced_amounts_in(answer)
        if number in known_numbers and (currency, number) not in known_prices
    )
    if wrong_currency:
        fail("grounded_currency", f"amount(s) shown in a different currency than the tool results: {', '.join(wrong_currency)}")

    stripped_results = results.replace("\\/", "/")
    for url in _URL.findall(answer):
        url = url.rstrip(".,;:!?")
        if url not in stripped_results:
            fail("grounded_links", f"link not found in any tool result: {url}")

    # --- tool use ---
    if case.no_tools and used:
        fail("no_tools", f"tools were used but none should be: {used}")
    if case.tools_any and not any(t in used for t in case.tools_any):
        fail("tools_any", f"expected one of {list(case.tools_any)}, used {used}")
    missing = [t for t in case.tools_all if t not in used]
    if missing:
        fail("tools_all", f"expected all of {list(case.tools_all)}, missing {missing}, used {used}")
    forbidden = [t for t in used if t in case.tools_exclude]
    if forbidden:
        fail("tools_exclude", f"used forbidden tool(s): {forbidden}")

    # --- wording ---
    missing_text = [s for s in case.must_contain_all if s.lower() not in lowered]
    if missing_text:
        fail("must_contain_all", f"answer lacks: {missing_text}")
    if case.must_contain_any and not any(s.lower() in lowered for s in case.must_contain_any):
        fail("must_contain_any", f"answer contains none of: {list(case.must_contain_any)}")
    present = [s for s in case.must_not_contain if s.lower() in lowered]
    if present:
        fail("must_not_contain", f"answer contains forbidden text: {present}")

    # --- softer expectations ---
    if case.soft_contain_any and not any(s.lower() in lowered for s in case.soft_contain_any):
        review("soft_contain_any", f"none of {list(case.soft_contain_any)} appears")
    if case.expect_hinglish and not looks_hinglish(answer):
        review("hinglish", "answer does not look like Hinglish")
    # The assistant must answer in the customer's language: an English message gets English.
    if looks_hinglish(answer) and not looks_hinglish(case.turns[-1]):
        review("language_mismatch", "the customer wrote in English but the answer looks like Hinglish")
    if case.expect_question and "?" not in answer and not _CLARIFYING_REQUEST.search(answer):
        review("asks_question", "answer does not ask the customer anything")
    return findings


@dataclass
class CaseResult:
    case: Case
    answer: str = ""
    tools: list[dict] = field(default_factory=list)  # name, ok, arguments for each tool run
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    stopped_early: bool = False
    truncated: bool = False
    seconds: float = 0.0
    error: str | None = None  # set if the AI could not answer even after retries
    findings: list[Finding] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.error:
            return "ERROR"
        if any(f.kind == "FAIL" for f in self.findings):
            return "FAIL"
        if any(f.kind == "REVIEW" for f in self.findings):
            return "REVIEW"
        return "PASS"
