"""Plan task 3.12: deciding what kind of reply this is, and which product cards go with it."""

import pytest

from app.agent.reply_info import MAX_CARDS, ProductCard, ReplyKind, ToolRecord, build_reply_info


def product(pid="p1", title="Hydrogen", url="https://shop.test/products/hydrogen", **extra):
    base = {"id": pid, "title": title, "price_display": "₹600", "in_stock": True, "url": url, "image_url": "https://cdn.test/h.png"}
    base.update(extra)
    return base


def search(*products):
    return ToolRecord("search_products", True, data={"products": list(products)})


def kind(answer, *records, **kw):
    return build_reply_info(answer, list(records), **kw).kind


# --- product results ---


def test_a_product_named_in_the_answer_becomes_a_card_with_the_stores_facts():
    info = build_reply_info("The Hydrogen is a good choice.", [search(product())])
    assert info.kind is ReplyKind.PRODUCT_RESULTS
    assert info.products == (ProductCard("p1", "Hydrogen", "₹600", True, "https://shop.test/products/hydrogen", "https://cdn.test/h.png"),)


def test_a_product_that_was_found_but_not_mentioned_gets_no_card():
    info = build_reply_info("Hydrogen is nice.", [search(product(), product("p2", "Oxygen", "https://shop.test/products/oxygen"))])
    assert [c.id for c in info.products] == ["p1"]


def test_a_product_can_be_matched_by_its_link_alone():
    info = build_reply_info("See [this one](https://shop.test/products/hydrogen).", [search(product())])
    assert [c.id for c in info.products] == ["p1"]


def test_matching_ignores_capital_letters():
    assert kind("the HYDROGEN rocks", search(product())) is ReplyKind.PRODUCT_RESULTS


def test_the_same_product_from_two_tools_is_one_card():
    details = ToolRecord("get_product_details", True, data=product())
    info = build_reply_info("Hydrogen costs ₹600.", [search(product()), details])
    assert len(info.products) == 1


def test_details_and_compare_results_also_give_cards():
    details = ToolRecord("get_product_details", True, data=product())
    assert [c.id for c in build_reply_info("About Hydrogen.", [details]).products] == ["p1"]
    compare = ToolRecord("compare_products", True, data={"products": [product(), product("p2", "Oxygen", "https://shop.test/o")]})
    assert [c.id for c in build_reply_info("Hydrogen vs Oxygen.", [compare]).products] == ["p1", "p2"]


def test_at_most_six_cards_are_shown():
    many = [product(f"p{i}", f"Board {i}", f"https://shop.test/b{i}") for i in range(10)]
    answer = " ".join(f"Board {i}" for i in range(10))
    assert len(build_reply_info(answer, [search(*many)]).products) == MAX_CARDS


def test_products_from_a_failed_tool_never_become_cards():
    failed = ToolRecord("search_products", False, error_code="unavailable", data={"products": [product()]})
    assert kind("Hydrogen is nice.", failed) is not ReplyKind.PRODUCT_RESULTS


def test_a_non_product_tool_never_gives_cards():
    knowledge = ToolRecord("search_knowledge", True, data={"products": [product()]})
    assert kind("Hydrogen is nice.", knowledge) is ReplyKind.ANSWER


# --- what a card may contain ---


def test_an_insecure_image_is_dropped_but_the_card_stays():
    info = build_reply_info("Hydrogen.", [search(product(image_url="http://cdn.test/h.png"))])
    assert info.products[0].image_url is None


def test_a_missing_image_is_fine():
    assert build_reply_info("Hydrogen.", [search(product(image_url=None))]).products[0].image_url is None


@pytest.mark.parametrize("url", ["javascript:alert(1)", "", "ftp://x.test/a", "//x.test/a"])
def test_a_product_without_a_web_link_gets_no_card(url):
    assert kind("Hydrogen.", search(product(url=url))) is not ReplyKind.PRODUCT_RESULTS


def test_a_product_missing_its_id_or_title_gets_no_card():
    assert kind("Hydrogen.", search(product(pid=""))) is not ReplyKind.PRODUCT_RESULTS
    assert kind("Hydrogen.", search(product(title=""))) is not ReplyKind.PRODUCT_RESULTS


def test_garbage_in_the_data_is_ignored_not_fatal():
    odd = ToolRecord("search_products", True, data={"products": ["text", 5, None, product()]})
    assert [c.id for c in build_reply_info("Hydrogen.", [odd]).products] == ["p1"]
    assert kind("Hydrogen.", ToolRecord("search_products", True, data=None)) is ReplyKind.ANSWER


def test_long_text_in_a_card_is_cut():
    info = build_reply_info("x" * 10 + " Hydrogen", [search(product(title="Hydrogen" + "!" * 400))])
    assert info.products == ()  # the cut title no longer appears in the answer
    info = build_reply_info("Hydrogen" + "!" * 400, [search(product(title="Hydrogen" + "!" * 400))])
    assert len(info.products[0].title) == 200


# --- the other kinds ---


def test_a_notice_wins_over_everything():
    assert kind("Sorry.", search(product()), notice=True) is ReplyKind.NOTICE
    assert build_reply_info("Hydrogen", [search(product())], notice=True).products == ()


@pytest.mark.parametrize("code", ["unavailable", "timeout", "unsupported", "store_not_connected", "internal"])
def test_a_failed_lookup_with_nothing_found_is_a_tool_failure(code):
    info = build_reply_info("I could not check right now.", [ToolRecord("search_products", False, error_code=code)])
    assert info.kind is ReplyKind.TOOL_FAILURE and info.error_code == code


def test_the_last_failure_is_reported():
    records = [ToolRecord("search_products", False, error_code="timeout"), ToolRecord("check_inventory", False, error_code="unavailable")]
    assert build_reply_info("Sorry.", records).error_code == "unavailable"


@pytest.mark.parametrize("code", ["not_found", "invalid_arguments", "not_allowed"])
def test_mistakes_by_the_ai_are_not_tool_failures(code):
    assert kind("I did not find it.", ToolRecord("get_product_details", False, error_code=code)) is ReplyKind.ANSWER


def test_a_failure_next_to_a_success_is_not_a_tool_failure():
    records = [ToolRecord("search_products", False, error_code="timeout"), ToolRecord("search_knowledge", True, data={})]
    assert kind("Here is what I found.", *records) is ReplyKind.ANSWER


@pytest.mark.parametrize(
    "answer",
    ["Which size would you like?", "Which size would you like? ", "**Which size would you like?**", "(Which size?)", "Great choice!\n\nWhat is your budget?"],
)
def test_a_reply_that_ends_with_a_question_is_a_clarification(answer):
    assert kind(answer) is ReplyKind.CLARIFICATION


@pytest.mark.parametrize(
    "answer",
    [
        "It costs ₹600.", "Why? Because it is good.", "Hello there!", "", "   ",
        "Hello! How can I help?", "Here you go. Is there anything else I can help you with?",
        "Kya main aur kuch madad kar sakta hoon?",
    ],
)
def test_other_replies_are_plain_answers(answer):
    assert kind(answer) is ReplyKind.ANSWER


def test_products_win_over_a_closing_question():
    assert kind("The Hydrogen fits. Want the size guide?", search(product())) is ReplyKind.PRODUCT_RESULTS


def test_the_reserved_kind_is_never_produced():
    produced = {kind(a, search(product())) for a in ("Hydrogen", "Which?", "x")} | {kind("x", notice=True)}
    assert ReplyKind.ACTION_OUTCOME not in produced
