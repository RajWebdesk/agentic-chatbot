"""Task 2.12 (Scope V2 5.6): the conversation history is cut to a size budget, newest messages first."""

import logging

import pytest

from app.agent.history import fit_history
from app.ai.types import ChatMessage


def user(text):
    return ChatMessage("user", text)


def assistant(text):
    return ChatMessage("assistant", text)


def texts(messages):
    return [m.content for m in messages]


def test_an_empty_history_stays_empty():
    assert fit_history([], 100) == []


def test_a_history_inside_the_budget_is_unchanged():
    history = [user("hello"), assistant("hi there"), user("more")]
    assert fit_history(history, 1000) == history


def test_the_budget_counts_characters_and_an_exact_fit_is_kept():
    history = [user("aaaa"), assistant("bbbb"), user("cccc")]  # 12 characters
    assert fit_history(history, 12) == history
    assert texts(fit_history(history, 11)) == ["cccc"]


def test_the_oldest_messages_are_dropped_first():
    history = [user("old question"), assistant("old answer"), user("new question"), assistant("new answer")]
    assert texts(fit_history(history, len("new question") + len("new answer"))) == ["new question", "new answer"]


def test_order_is_preserved():
    history = [user("a" * 10), assistant("b" * 10), user("c" * 10), assistant("d" * 10), user("e" * 10)]
    kept = fit_history(history, 40)
    assert texts(kept) == ["b" * 10, "c" * 10, "d" * 10, "e" * 10][-len(kept):]
    assert kept == history[-len(kept):]  # a contiguous run of the newest messages, in the original order


def test_the_result_never_starts_with_an_assistant_message():
    history = [user("q1"), assistant("a1"), user("q2"), assistant("a2")]
    # The budget fits a1, q2, a2 but a conversation must open with the customer: a1 goes too.
    kept = fit_history(history, len("a1") + len("q2") + len("a2"))
    assert texts(kept) == ["q2", "a2"] and kept[0].role == "user"


def test_a_message_is_kept_whole_or_not_at_all():
    history = [user("short"), assistant("x" * 500), user("last")]
    kept = fit_history(history, 100)
    assert texts(kept) == ["last"]  # the long answer does not fit, so it is dropped, never cut in half


def test_dropping_is_contiguous_so_there_is_no_hole_in_the_middle():
    history = [user("tiny"), assistant("x" * 500), user("small"), assistant("ok")]
    kept = fit_history(history, 50)
    assert texts(kept) == ["small", "ok"]  # "tiny" would have fit, but it is older than the dropped message


def test_if_the_newest_message_alone_is_too_big_nothing_is_kept():
    assert fit_history([user("q"), assistant("x" * 500)], 100) == []


def test_only_an_assistant_message_is_left_means_an_empty_history():
    assert fit_history([user("x" * 500), assistant("ok")], 10) == []


def test_the_input_is_not_modified():
    history = [user("a"), assistant("b" * 50), user("c")]
    snapshot = list(history)
    fit_history(history, 5)
    assert history == snapshot


def test_a_trim_is_logged_and_no_trim_is_not(caplog):
    long_history = [user("a" * 50), assistant("b" * 50), user("c" * 10)]
    with caplog.at_level(logging.INFO, logger="app.agent.history"):
        fit_history(long_history, 20)
    assert any("history trimmed" in r.message for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.agent.history"):
        fit_history(long_history, 1000)
    assert not caplog.records


@pytest.mark.parametrize("budget", [1, 10, 50, 100, 500])
def test_the_result_always_fits_the_budget_and_starts_with_the_customer(budget):
    history = [user("q" * 7), assistant("a" * 30), user("r" * 12), assistant("b" * 45), user("s" * 3), assistant("c" * 22)]
    kept = fit_history(history, budget)
    assert sum(len(m.content) for m in kept) <= budget
    assert not kept or kept[0].role == "user"
