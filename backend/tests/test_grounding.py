"""Plan task 3.13: the rules that decide whether an answer only uses facts it was given."""

import json

import pytest

from app.agent.grounding import (
    Violation,
    amounts_in,
    check_grounding,
    numbers_in,
    priced_amounts_in,
    urls_in,
)

RESULTS = json.dumps(
    {
        "products": [
            {"title": "Hydrogen", "price_display": "₹600", "url": "https://shop.test/products/hydrogen"},
            {"title": "Ski wax", "price_display": "₹9.95 - ₹49.95", "url": "https://shop.test/products/ski-wax"},
        ]
    },
    ensure_ascii=False,
)


def kinds(answer, **kwargs) -> list[str]:
    return [v.kind for v in check_grounding(answer, tool_results=kwargs.pop("tool_results", RESULTS), **kwargs)]


# --- prices ---


def test_an_answer_that_only_uses_known_prices_and_links_is_grounded():
    answer = "Hydrogen costs ₹600: https://shop.test/products/hydrogen. Ski wax is ₹9.95 - ₹49.95."
    assert check_grounding(answer, tool_results=RESULTS) == []


@pytest.mark.parametrize("written", ["₹600", "Rs 600", "Rs. 600", "INR 600", "₹600.00", "inr 600"])
def test_the_same_price_written_differently_is_still_known(written):
    assert kinds(f"It costs {written}.") == []


def test_an_invented_price_is_caught():
    violations = check_grounding("Hydrogen costs ₹999.", tool_results=RESULTS)
    assert [v.kind for v in violations] == ["price"]
    assert "999" in violations[0].detail and isinstance(violations[0], Violation)


def test_every_invented_price_is_listed_once():
    found = check_grounding("₹111, ₹111 and ₹222", tool_results=RESULTS)
    assert [v.kind for v in found] == ["price", "price"]


def test_a_price_the_customer_mentioned_is_allowed_whatever_the_source():
    assert kinds("I have nothing under ₹700.", customer_messages=["anything under 700 rupees?"]) == []


def test_a_price_from_an_earlier_answer_is_allowed_in_a_follow_up():
    assert kinds("As I said, it is ₹1,299.", tool_results="", earlier_answers=["The board costs ₹1,299."]) == []


def test_a_price_nobody_gave_is_caught_even_with_history():
    assert kinds("It is ₹1,300.", tool_results="", earlier_answers=["The board costs ₹1,299."]) == ["price"]


def test_numbers_that_are_not_money_are_not_checked():
    assert kinds("Delivery takes 4 to 6 working days, call 555-0142, size 9, 15% off.") == []


def test_an_amount_without_a_currency_sign_is_not_treated_as_a_price():
    assert kinds("It weighs 3.5 kilos and costs 999 in my opinion.") == []


# --- currencies ---


def test_the_right_number_in_the_wrong_currency_is_caught():
    assert kinds("Hydrogen costs $600.") == ["currency"]


def test_a_dollar_amount_that_really_is_in_the_results_is_fine():
    gift = json.dumps({"options": ["$25", "$50"]})
    assert kinds("Gift cards come as $25 or $50.", tool_results=gift) == []


def test_the_currency_message_says_what_the_tools_gave():
    detail = check_grounding("Hydrogen costs $600.", tool_results=RESULTS)[0].detail
    assert "USD" in detail and "INR" in detail


# --- links ---


def test_an_invented_link_is_caught():
    assert kinds("See https://shop.test/products/made-up.") == ["link"]


def test_a_known_link_with_punctuation_after_it_is_fine():
    assert kinds("Here: https://shop.test/products/hydrogen.") == []
    assert kinds("(https://shop.test/products/hydrogen), thanks!") == []


def test_markdown_links_are_checked_by_their_address():
    assert kinds("[View](https://shop.test/products/hydrogen)") == []
    assert kinds("[View](https://evil.test/products/hydrogen)") == ["link"]


def test_json_escaped_slashes_in_the_results_do_not_hide_a_known_link():
    escaped = '{"url": "https:\\/\\/shop.test\\/products\\/hydrogen"}'
    assert kinds("https://shop.test/products/hydrogen", tool_results=escaped) == []


def test_a_link_from_an_earlier_answer_is_allowed():
    assert kinds("https://shop.test/a", tool_results="", earlier_answers=["see https://shop.test/a"]) == []


def test_a_repeated_bad_link_is_reported_once():
    assert kinds("https://bad.test/x and again https://bad.test/x") == ["link"]


# --- mixed and edge cases ---


def test_several_kinds_of_problem_are_all_reported():
    answer = "Hydrogen is $600 or ₹999, see https://nope.test/x"
    assert sorted(kinds(answer)) == ["currency", "link", "price"]


def test_an_empty_answer_has_no_problems():
    assert check_grounding("", tool_results=RESULTS) == []


def test_no_tool_results_means_any_price_is_a_problem():
    assert kinds("It costs ₹500.", tool_results="") == ["price"]


def test_a_violation_prints_as_its_detail():
    violation = check_grounding("₹999", tool_results=RESULTS)[0]
    assert str(violation) == violation.detail


# --- the small helpers ---


def test_helpers():
    assert amounts_in("₹1,499 and Rs 12.50") == {"1499", "12.5"}
    assert priced_amounts_in("$5 and ₹5") == {("USD", "5"), ("INR", "5")}
    assert numbers_in("size 9 and 1,299.00") == {"9", "1299"}
    assert urls_in("a https://x.test/a. b (https://y.test/b)") == ["https://x.test/a", "https://y.test/b"]
