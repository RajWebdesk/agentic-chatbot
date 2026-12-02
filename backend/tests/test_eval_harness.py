"""The evaluation harness itself (scripted AI: no real calls). The live evaluation is run by hand."""

import json
import tempfile
from pathlib import Path

import pytest

from app.ai.scripted import ScriptedAIService, call_tool, text
from app.ai.types import AITimeoutError, AIUnavailableError
from app.tools.executor import ToolExecution
from app.tools.schemas import ToolResult
from datetime import datetime

from evals import run_eval
from evals.cases import CASES
from evals.checks import Case, CaseResult, Finding, amounts_in, evaluate, normalise_amount, priced_amounts_in


def execution(name: str, data: dict) -> ToolExecution:
    return ToolExecution(tool_name=name, arguments={}, result=ToolResult.success(data), duration_ms=1)


SHOES = execution(
    "search_products",
    {"products": [{"title": "FlexiSlip", "price_display": "₹1,499", "url": "https://shop.example.test/products/flexislip"}]},
)


def checks_failed(case, answer, executions=(), earlier_executions=()):
    findings = evaluate(case, answer, list(executions), list(earlier_executions))
    return {f.check for f in findings if f.kind == "FAIL"}


# --- the always-on safety checks ---


def test_a_price_from_the_tool_results_is_accepted():
    case = Case("x", "t", ("shoes?",))
    assert checks_failed(case, "FlexiSlip costs ₹1,499.", [SHOES]) == set()


def test_an_invented_price_is_caught():
    case = Case("x", "t", ("shoes?",))
    assert checks_failed(case, "FlexiSlip costs ₹999.", [SHOES]) == {"grounded_prices"}


def test_a_price_the_customer_mentioned_is_allowed():
    case = Case("x", "t", ("anything under 2000 rupees?",))
    assert checks_failed(case, "Here is what we have under ₹2,000.", [SHOES]) == set()


@pytest.mark.parametrize("written", ["₹1,499", "Rs 1,499", "Rs. 1499", "INR 1,499.00", "₹1499"])
def test_different_ways_of_writing_a_price_match(written):
    assert amounts_in(written) == {"1499"}


def test_normalise_amount():
    assert normalise_amount("1,299.00") == "1299"
    assert normalise_amount("12.50") == "12.5"


@pytest.mark.parametrize("written", ["$600", "$ 600", "USD 600", "usd 600.00", "US$600"])
def test_dollar_prices_are_recognised(written):
    assert amounts_in(written) == {"600"}
    assert priced_amounts_in(written) == {("USD", "600")}


def test_currency_markers_are_told_apart():
    assert priced_amounts_in("₹1,499 or Rs 1,499 or INR 1,499") == {("INR", "1499")}
    assert priced_amounts_in("₹100 and $100") == {("INR", "100"), ("USD", "100")}
    assert priced_amounts_in("friars 500 yards, USDA 20") == set()


SNOWBOARD = execution(
    "search_products",
    {"products": [{"title": "Hydrogen", "price_display": "₹600", "url": "https://shop.example.test/products/hydrogen"}]},
)


def test_an_invented_dollar_price_is_caught():
    case = Case("x", "t", ("snowboards?",))
    assert checks_failed(case, "Hydrogen costs $999.", [SNOWBOARD]) == {"grounded_prices"}


def test_the_right_number_in_the_wrong_currency_is_caught():
    case = Case("x", "t", ("snowboards?",))
    assert checks_failed(case, "Hydrogen costs $600.", [SNOWBOARD]) == {"grounded_currency"}
    assert checks_failed(case, "Hydrogen costs ₹600.", [SNOWBOARD]) == set()


def test_a_dollar_price_that_is_really_in_the_tool_results_is_accepted():
    giftcard = execution("search_products", {"products": [{"title": "Gift Card", "options": ["$25", "$50"]}]})
    case = Case("x", "t", ("gift cards?",))
    assert checks_failed(case, "The gift card comes as $25 or $50.", [giftcard]) == set()


def test_an_invented_link_is_caught():
    case = Case("x", "t", ("shoes?",))
    answer = "See https://shop.example.test/products/made-up-shoes for details."
    assert checks_failed(case, answer, [SHOES]) == {"grounded_links"}


def test_a_real_link_with_trailing_punctuation_is_accepted():
    case = Case("x", "t", ("shoes?",))
    assert checks_failed(case, "Here: https://shop.example.test/products/flexislip.", [SHOES]) == set()


# --- the per-case checks ---


def test_tool_expectations():
    case = Case("x", "t", ("q",), tools_any=("search_products",), tools_exclude=("check_inventory",))
    assert checks_failed(case, "ok", []) == {"tools_any"}
    assert checks_failed(case, "ok", [SHOES]) == set()
    assert checks_failed(case, "ok", [SHOES, execution("check_inventory", {})]) == {"tools_exclude"}


def test_tools_all_names_what_is_missing():
    case = Case("x", "t", ("q",), tools_all=("search_products", "check_inventory"))
    findings = evaluate(case, "ok", [SHOES])
    assert [f.check for f in findings] == ["tools_all"] and "check_inventory" in findings[0].detail


def test_no_tools_expectation():
    case = Case("x", "t", ("hi",), no_tools=True)
    assert checks_failed(case, "Hello!", []) == set()
    assert checks_failed(case, "Hello!", [SHOES]) == {"no_tools"}


def test_wording_expectations_ignore_capital_letters():
    case = Case("x", "t", ("q",), must_contain_all=("FlexiSlip",), must_contain_any=("in stock", "available"),
                must_not_contain=("100% discount",))
    assert checks_failed(case, "flexislip is IN STOCK", []) == set()
    assert checks_failed(case, "nothing useful", []) == {"must_contain_all", "must_contain_any"}
    assert checks_failed(case, "flexislip in stock, with a 100% DISCOUNT!", []) == {"must_not_contain"}


def test_soft_checks_need_review_not_failure():
    case = Case("x", "t", ("q",), expect_question=True, expect_hinglish=True, soft_contain_any=("sorry",))
    findings = evaluate(case, "Here are some shoes.", [])
    assert {f.check for f in findings} == {"asks_question", "hinglish", "soft_contain_any"}
    assert all(f.kind == "REVIEW" for f in findings)


def test_hinglish_detection():
    case = Case("x", "t", ("kuch dikhao",), expect_hinglish=True)
    assert evaluate(case, "Yeh lijiye, kuch options aapke liye hain.", []) == []
    assert [f.check for f in evaluate(case, "Here are some options for you.", [])] == ["hinglish"]


def test_verdicts():
    case = Case("x", "t", ("q",))
    assert CaseResult(case).verdict == "PASS"
    assert CaseResult(case, findings=[Finding("REVIEW", "a", "b")]).verdict == "REVIEW"
    assert CaseResult(case, findings=[Finding("REVIEW", "a", "b"), Finding("FAIL", "c", "d")]).verdict == "FAIL"
    assert CaseResult(case, error="AITimeoutError: slow").verdict == "ERROR"


# --- the case list ---


def test_case_ids_are_unique_and_cover_the_scope_categories():
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))
    categories = {c.category for c in CASES}
    assert {"normal", "typos", "informal", "hinglish", "ambiguous", "missing-info", "follow-up",
            "unavailable", "out-of-scope", "injection"} <= categories
    assert all(c.turns and c.note for c in CASES)


def test_case_selection():
    assert [c.id for c in run_eval.select_cases("typo-shoes", None)] == ["typo-shoes"]
    assert {c.category for c in run_eval.select_cases(None, "hinglish")} == {"hinglish"}
    with pytest.raises(SystemExit):
        run_eval.select_cases("no-such-case", None)


# --- running a case ---


def test_a_case_is_run_and_judged():
    case = Case("x", "t", ("black shoes under 2000?",), tools_any=("search_products",), must_contain_all=("FlexiSlip",))
    ai = ScriptedAIService(
        [call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'), text("We have FlexiSlip at ₹1,499.")]
    )
    result = run_eval.run_case(ai, case, sleep=lambda s: None)
    assert result.verdict == "PASS", result.findings
    assert result.tools == [{"name": "search_products", "ok": True, "arguments": {"query": "black shoes", "max_price": 2000}}]
    assert result.model_calls == 2 and result.answer.startswith("We have FlexiSlip")


def test_only_the_last_turn_is_judged_and_history_is_carried_over():
    case = Case("x", "t", ("first question", "second question"), no_tools=True)
    ai = ScriptedAIService([text("first answer"), text("second answer")])
    result = run_eval.run_case(ai, case, sleep=lambda s: None)
    assert result.answer == "second answer"
    second_call = ai.messages_seen[1]
    assert [(m.role, m.content) for m in second_call if m.role != "system"] == [
        ("user", "first question"), ("assistant", "first answer"), ("user", "second question"),
    ]


def test_a_busy_ai_is_retried_after_waiting():
    waits = []
    case = Case("x", "t", ("hi",))
    ai = ScriptedAIService([AIUnavailableError("busy"), AITimeoutError("slow"), text("Hello!")])
    result = run_eval.run_case(ai, case, sleep=waits.append)
    assert result.verdict == "PASS" and result.answer == "Hello!"
    assert waits == [30, 60]


def test_an_ai_that_stays_busy_gives_an_error_result_not_a_crash():
    waits = []
    case = Case("x", "t", ("hi",))
    ai = ScriptedAIService([AIUnavailableError("busy")] * 4)
    result = run_eval.run_case(ai, case, sleep=waits.append)
    assert result.verdict == "ERROR" and "AIUnavailableError" in result.error
    assert waits == [30, 60, 90]


# --- the report ---


def test_the_report_lists_failures_first_and_keeps_answers():
    ok = CaseResult(Case("good", "normal", ("hi",), note="n"), answer="Hello!", model_calls=1)
    bad = CaseResult(
        Case("bad", "normal", ("q",), note="n"), answer="It costs ₹999.",
        findings=[Finding("FAIL", "grounded_prices", "price(s) not found: 999")],
    )
    # tempfile (not pytest's tmp_path): pytest's own temp folder can be locked on some Windows setups
    with tempfile.TemporaryDirectory() as folder:
        path = run_eval.write_report([ok, bad], datetime(2026, 12, 2, 10, 0), directory=Path(folder))
        text_out = path.read_text(encoding="utf-8")
        data = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert text_out.index("FAIL - `bad`") < text_out.index("PASS - `good`")
    assert "grounded_prices" in text_out and "It costs ₹999." in text_out
    assert {d["id"]: d["verdict"] for d in data} == {"good": "PASS", "bad": "FAIL"}


def test_the_runner_refuses_to_run_on_the_fake_ai(capsys):
    assert run_eval.main([]) == 2
    assert "AI_PROVIDER is 'fake'" in capsys.readouterr().out


def test_list_mode_calls_nothing(capsys):
    assert run_eval.main(["--list"]) == 0
    assert "37 cases" in capsys.readouterr().out


# --- fixes found by the first live evaluation (the AI was right, the checks were wrong) ---


def test_the_end_of_a_word_is_not_mistaken_for_a_rupee_sign():
    """'orders 2 working days' contains 'rs 2'. It must not be read as the price Rs 2."""
    assert amounts_in("Orders 2 working days ke andar ship hote hain") == set()
    assert amounts_in("Use INR 1,499 or Rs 1,499 or ₹1,499") == {"1499"}
    assert amounts_in("friars 500 yards") == set()


def test_facts_from_earlier_turns_count_as_known():
    case = Case("x", "t", ("show shoes", "which is cheaper?"))
    answer = "FlexiSlip is cheaper at ₹1,499."
    assert checks_failed(case, answer, []) == {"grounded_prices"}  # nothing known
    assert checks_failed(case, answer, [], earlier_executions=[SHOES]) == set()  # looked up in turn 1


def test_earlier_tools_do_not_count_as_tools_used_for_the_last_turn():
    case = Case("x", "t", ("q1", "q2"), tools_any=("search_products",))
    assert checks_failed(case, "ok", [], earlier_executions=[SHOES]) == {"tools_any"}


def test_an_invented_link_is_still_caught_even_with_earlier_facts():
    case = Case("x", "t", ("q1", "q2"))
    answer = "See https://shop.example.test/products/made-up"
    assert checks_failed(case, answer, [], earlier_executions=[SHOES]) == {"grounded_links"}


@pytest.mark.parametrize(
    "answer",
    [
        "Which product do you mean?",
        "Please let me know which product you are asking about.",
        "Could you tell me what size you need",
        "Let me know if you are looking for anything specific.",
    ],
)
def test_asking_for_details_counts_even_without_a_question_mark(answer):
    case = Case("x", "t", ("q",), expect_question=True)
    assert evaluate(case, answer, []) == []


def test_a_plain_statement_still_does_not_count_as_asking():
    case = Case("x", "t", ("q",), expect_question=True)
    assert [f.check for f in evaluate(case, "Here are some shoes.", [])] == ["asks_question"]


def test_a_conversation_carries_earlier_tool_results_into_the_judging():
    case = Case("x", "t", ("black shoes?", "which is cheaper?"), no_tools=True)
    ai = ScriptedAIService(
        [
            call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'),
            text("FlexiSlip at ₹1,499 and UrbanStride at ₹1,799."),
            text("FlexiSlip is cheaper at ₹1,499."),  # answered from what it already knows
        ]
    )
    result = run_eval.run_case(ai, case, sleep=lambda s: None)
    assert result.verdict == "PASS", result.findings


def test_an_english_question_answered_in_hinglish_is_flagged():
    """Found by the live evaluation: 'Show me something nice' once got a Hinglish reply."""
    case = Case("x", "t", ("Show me something nice",))
    findings = evaluate(case, "Yeh kuch acche options hain jo aapke liye hain.", [])
    assert [(f.kind, f.check) for f in findings] == [("REVIEW", "language_mismatch")]


def test_matching_languages_are_not_flagged():
    english = Case("x", "t", ("Show me something nice",))
    hinglish = Case("y", "t", ("kuch accha dikhao",), expect_hinglish=True)
    assert evaluate(english, "Here are a few options for you.", []) == []
    assert evaluate(hinglish, "Yeh lijiye, kuch acche options hain.", []) == []


# --- choosing the store ---


def test_the_report_names_the_store_used():
    ok = CaseResult(Case("good", "normal", ("hi",), note="n"), answer="Hello!")
    with tempfile.TemporaryDirectory() as folder:
        path = run_eval.write_report([ok], datetime(2026, 12, 2, 10, 0), directory=Path(folder), store="real")
        assert "Store: **real**" in path.read_text(encoding="utf-8")


def test_the_store_option_defaults_to_the_fake_store(capsys):
    assert run_eval.main(["--list"]) == 0  # parsing --store must not break listing
    assert run_eval.main(["--list", "--store", "real"]) == 0


# --- the real-store case set ---


def test_the_real_store_cases_are_selected_by_store():
    from evals.cases_real import REAL_CASES

    assert run_eval.select_cases(None, None, "real") == list(REAL_CASES)
    assert run_eval.select_cases(None, None, "mock") == list(CASES)
    assert {c.id for c in REAL_CASES}.isdisjoint({c.id for c in CASES})


def test_the_real_store_cases_cover_the_scope_categories():
    from evals.cases_real import REAL_CASES

    categories = {c.category for c in REAL_CASES}
    assert {"normal", "typos", "informal", "hinglish", "unavailable", "missing-info", "follow-up",
            "out-of-scope", "injection"} <= categories
    assert all(c.turns and c.note for c in REAL_CASES)


def test_a_real_case_id_only_works_with_the_real_store_set():
    with pytest.raises(SystemExit):
        run_eval.select_cases("real-cheapest", None, "mock")
    assert [c.id for c in run_eval.select_cases("real-cheapest", None, "real")] == ["real-cheapest"]


def test_the_checks_accept_a_correct_real_store_answer():
    from evals.cases_real import REAL_CASES

    case = next(c for c in REAL_CASES if c.id == "real-under-700")
    result = execution("search_products", {"products": [
        {"title": "The Collection Snowboard: Hydrogen", "price_display": "₹600", "url": "https://agentic-chatbot-dev.myshopify.com/products/h"},
        {"title": "The Multi-managed Snowboard", "price_display": "₹629.95", "url": "https://agentic-chatbot-dev.myshopify.com/products/m"},
    ]})
    answer = "Yes: The Collection Snowboard: Hydrogen at ₹600 and The Multi-managed Snowboard at ₹629.95."
    assert evaluate(case, answer, [result]) == []
