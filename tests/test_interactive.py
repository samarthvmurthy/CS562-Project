"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_interactive.py
Purpose: Unit tests for interactive input (phi/interactive.py), using a
         scripted list of answers in place of the keyboard.
"""

import pytest

from phi.interactive import InputCancelled, read_query_interactively
from phi.parser import parse_text


def scripted(answers):
    """Return (ask, say, messages): ask() hands out `answers` in order, say() records messages."""
    remaining = list(answers)
    messages = []

    def ask(prompt):
        """Give the next scripted answer, or behave like Ctrl-D when none are left."""
        if not remaining:
            raise EOFError
        return remaining.pop(0)

    return ask, messages.append, messages


# "2" chooses the Phi operands; the rest are the sections in order.
SPEC_ANSWERS = ["2", "cust, 1_sum_quant, 2_sum_quant, 3_sum_quant", "3", "cust",
                "1_sum_quant, 1_avg_quant, 2_sum_quant, 3_sum_quant, 3_avg_quant",
                "1.state='NY'", "2.state='NJ'", "3.state='CT'",
                "1_sum_quant > 2 * 2_sum_quant or 1_avg_quant > 3_avg_quant", "NONE"]


def test_spec_example_typed_in():
    """Typing the spec example gives the same query as reading it from a file."""
    ask, say, _ = scripted(SPEC_ANSWERS)
    query, file_text, _ = read_query_interactively(ask, say)
    assert query.n == 3
    assert [a.key for a in query.aggregates][:2] == ["1_sum_quant", "1_avg_quant"]
    assert query.predicates[2].text == "2.state='NJ'"
    assert query.where is None


def test_mistakes_are_asked_again():
    """Bad answers print an error and ask the same section again."""
    answers = list(SPEC_ANSWERS)
    answers[2:3] = ["three", "3"]                          # n
    answers[6:7] = ["state='NY'", "1.state=\u2019NY\u2019"]  # variable 1 (no prefix, then curly quotes)
    ask, say, messages = scripted(answers)
    query, _, _ = read_query_interactively(ask, say)
    assert query.predicates[1].text == "1.state='NY'"
    assert sum("Error:" in message for message in messages) == 2


def test_select_is_asked_again_when_v_shows_a_problem():
    """'prod' in S is only known to be wrong once V = cust is entered."""
    answers = ["2", "cust, prod, sum_quant", "0", "cust", "cust, sum_quant", "NONE", "NONE", "NONE"]
    ask, say, messages = scripted(answers)
    query, _, _ = read_query_interactively(ask, say)
    assert [item.text for item in query.select] == ["cust", "sum_quant"]
    assert any("not a grouping attribute" in message for message in messages)


def test_n_zero_asks_no_predicates():
    """With n = 0 there are no predicate questions."""
    answers = ["2", "cust, prod, avg_quant, max_quant", "0", "cust, prod", "avg_quant, max_quant",
               "NONE", "year = 2016"]
    ask, say, _ = scripted(answers)
    query, _, _ = read_query_interactively(ask, say)
    assert query.predicates == {}
    assert query.where.text == "year = 2016"


def test_none_predicate_and_missing_aggregates():
    """NONE for a predicate is allowed; aggregates missing from F-VECT are added."""
    answers = ["2", "cust, 1_count_quant, 2_count_quant", "2", "cust", "NONE",
               "1.state='NY'", "NONE", "NONE", "NONE"]
    ask, say, _ = scripted(answers)
    query, _, _ = read_query_interactively(ask, say)
    assert 2 not in query.predicates
    assert [a.key for a in query.aggregates] == ["1_count_quant", "2_count_quant"]


def test_ctrl_d_cancels():
    """Running out of input (Ctrl-D) cancels cleanly."""
    ask, say, _ = scripted(["2", "cust"])
    with pytest.raises(InputCancelled):
        read_query_interactively(ask, say)


def test_saved_text_reads_back_the_same():
    """The saved text is in the spec format, and reading it back gives the same query."""
    ask, say, _ = scripted(SPEC_ANSWERS)
    query, file_text, _ = read_query_interactively(ask, say)
    again = parse_text(file_text)
    assert [a.key for a in again.aggregates] == [a.key for a in query.aggregates]
    assert {var: e.text for var, e in again.predicates.items()} == \
        {var: e.text for var, e in query.predicates.items()}
    assert again.having.text == query.having.text


def test_bad_format_choice_is_asked_again():
    """Only 1 or 2 is accepted as the format choice."""
    ask, say, messages = scripted(["3"] + SPEC_ANSWERS)
    query, _, esql_result = read_query_interactively(ask, say)
    assert query.n == 3 and esql_result is None
    assert any("type 1 or 2" in message for message in messages)


def test_typed_esql_query():
    """Choice 1: a query over several lines, ended by ';'. A bad query is asked again."""
    answers = ["1",
               "select cust, sum(w.quant) from sales group by cust; x such that x.state='NY';",
               "select cust, sum(x.quant), sum(y.quant)",
               "from sales",
               "group by cust; x, y",
               "such that x.state = 'NY', y.state = 'NJ';"]
    ask, say, messages = scripted(answers)
    query, file_text, esql_result = read_query_interactively(ask, say)
    assert esql_result.variable_names == ["x", "y"]
    assert [item.text for item in query.select] == ["cust", "sum(x.quant)", "sum(y.quant)"]
    assert query.predicates[2].text == "2.state = 'NJ'"
    assert file_text.startswith("select cust, sum(x.quant)") and file_text.endswith(";\n")
    assert any("not a grouping variable" in message for message in messages)


def test_typed_esql_query_ended_by_empty_line():
    """A query may also end with an empty line instead of ';'."""
    answers = ["1", "select cust, avg(quant) from sales", "group by cust", ""]
    ask, say, _ = scripted(answers)
    query, _, esql_result = read_query_interactively(ask, say)
    assert query.n == 0 and esql_result.variable_names == []


def test_plain_select_typed_in():
    """The Phi sections of a plain select, typed one by one: * is accepted once n and V are known."""
    answers = ["2", "*", "0", "NONE", "NONE", "NONE", "state = 'NY' and year = 2016"]
    ask, say, _ = scripted(answers)
    query, file_text, _ = read_query_interactively(ask, say)
    assert query.plain and len(query.select) == 8
    assert parse_text(file_text).plain  # the saved file reads back the same way
