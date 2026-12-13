"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_translator.py
Purpose: Unit tests for phi/translator.py. Besides checking the generated
         code text, the tests run the code with the real runtime helpers on
         sample rows and entries, including NULL aggregates.
"""

import datetime

import pytest

from phi.errors import PhiError
from phi.translator import (RUNTIME_HELPERS, ExprContext, bare_columns_in, conjuncts,
                            parse_expression, translate, translate_condition, variables_in,
                            aggregates_in)

GROUP_ATTRS = ["cust", "prod"]


def where(text):
    """Translate a WHERE condition."""
    return translate_condition(parse_expression(text), ExprContext("where", GROUP_ATTRS))


def predicate(text, var=1, n=3):
    """Translate a predicate of grouping variable `var`."""
    return translate_condition(parse_expression(text, n), ExprContext("predicate", GROUP_ATTRS, var))


def having(text, n=3):
    """Translate a HAVING condition."""
    return translate_condition(parse_expression(text, n), ExprContext("having", GROUP_ATTRS))


def run(code, row=None, entry=None):
    """Evaluate translated code the way the generated program will."""
    namespace = {"datetime": datetime}
    exec(RUNTIME_HELPERS, namespace)
    namespace.update(row=row or {}, entry=entry or {})
    return eval(code, namespace)


# ----- generated code text -----

def test_spec_predicate():
    """i.col reads the row; = becomes ==; curly-free quotes kept."""
    assert predicate("1.state='NY'") == "row['state'] == 'NY'"


def test_emf_predicate_uses_entry_for_bare_grouping_attribute():
    """A bare grouping attribute in a predicate reads the mf-structure entry."""
    assert predicate("1.cust = cust and 1.state <> 'NY'") == \
        "row['cust'] == entry['cust'] and row['state'] != 'NY'"


def test_dependent_predicate_is_null_safe():
    """Comparing with an aggregate that can be NULL uses compare()."""
    assert predicate("2.state='NJ' and 2.quant > avg_1_quant", var=2) == \
        "sql_and(row['state'] == 'NJ', compare(row['quant'], '>', entry['1_avg_quant']))"


def test_count_is_not_null_safe_wrapped():
    """count is never NULL, so plain Python is enough."""
    assert having("1_count_quant >= 2") == "entry['1_count_quant'] >= 2"


def test_date_literal_conversion():
    """Text compared with the date column becomes a datetime.date."""
    assert where("date >= '2017-03-01'") == "row['date'] >= datetime.date.fromisoformat('2017-03-01')"


def test_number_in_quotes_is_accepted():
    """year='2016' works like year=2016, as in SQL."""
    assert where("year = '2016'") == "row['year'] == 2016"


def test_keywords_any_case_and_function_call_syntax():
    """AND/OR/NOT in any case, and sum(1.quant) style aggregates."""
    assert having("sum(1.quant) > 10 AND NOT avg(quant) < 5") == \
        "sql_and(compare(entry['1_sum_quant'], '>', 10), sql_not(compare(entry['0_avg_quant'], '<', 5)))"


def test_between_and_in():
    """BETWEEN and IN are rewritten into plain comparisons."""
    assert where("month between 1 and 3") == "row['month'] >= 1 and row['month'] <= 3"
    assert where("state in ('NY', 'NJ')") == "row['state'] == 'NY' or row['state'] == 'NJ'"
    assert where("state not in ('NY')") == "not (row['state'] == 'NY')"


def test_select_expression_type():
    """A SELECT expression gives a value, not a condition."""
    result = translate(parse_expression("1_sum_quant / 2_sum_quant", 2), ExprContext("select", GROUP_ATTRS))
    assert result.code == "arith(entry['1_sum_quant'], '/', entry['2_sum_quant'])"
    assert result.type == "num"


# ----- behavior when run -----

def test_spec_having_runs_with_nulls():
    """The spec HAVING never crashes; NULL parts count as unknown, like SQL."""
    code = having("1_sum_quant > 2 * 2_sum_quant or 1_avg_quant > 3_avg_quant")
    full = {"1_sum_quant": 100, "2_sum_quant": 10, "1_avg_quant": 5, "3_avg_quant": 9}
    assert run(code, entry=full) is True
    # 2_sum_quant is NULL but the OR's other side is true -> True (SQL: NULL OR TRUE = TRUE)
    assert run(code, entry={**full, "2_sum_quant": None, "1_avg_quant": 10}) is True
    # Both sides unknown or false -> not True, so the group is dropped
    assert run(code, entry={**full, "2_sum_quant": None, "3_avg_quant": None}) is None
    assert run(code, entry={**full, "1_sum_quant": 1}) is False


def test_not_of_unknown_stays_unknown():
    """NOT NULL-comparison is unknown, not True (a plain Python 'not' would be wrong here)."""
    assert run(having("not 1_max_quant > 5"), entry={"1_max_quant": None}) is None


def test_division_by_zero_gives_null():
    """Dividing by zero does not crash the generated program."""
    assert run(having("1_sum_quant / 1_count_quant > 1"),
               entry={"1_sum_quant": 5, "1_count_quant": 0}) is None


def test_is_null():
    """IS NULL works on empty aggregates."""
    code = having("2_max_quant is null")
    assert run(code, entry={"2_max_quant": None}) is True
    assert run(code, entry={"2_max_quant": 3}) is False


def test_date_comparison_runs():
    """Date comparison works with real date values from psycopg2."""
    code = where("date between '2017-01-01' and '2017-03-31'")
    assert run(code, row={"date": datetime.date(2017, 2, 14)}) is True
    assert run(code, row={"date": datetime.date(2017, 4, 1)}) is False


# ----- errors -----

@pytest.mark.parametrize("text, message", [
    ("1.state = 'NY", "missing its closing quote"),
    ("1.state = 'NY' and", "ended too early"),
    ("1.stat = 'NY'", "Unknown column 'stat'"),
    ("4.state = 'NY'", "n\\) is 3"),
    ("0.state = 'NY'", "numbered from 1"),
    ("1.state = 'NY' and year = 2016", "write 1.year"),
    ("1.state = 'NY' and 1_sum_quant > 3", "its own aggregate"),
    ("1.state = 5", "Cannot compare"),
    ("1.state + 1 > 2", "needs numbers"),
    ("1.date > '2017-13-01'", "not a valid date"),
    ("1.quant", "Expected a condition"),
    ("1.quant > 1 > 0", "Chained comparisons"),
    ("1.state = 'NY' @", "Unexpected character '@'"),
    ("1_median_quant > 3", "Unknown aggregate function"),
    ("foo > 3", "Unknown name 'foo'"),
])
def test_predicate_errors(text, message):
    """Bad predicates give clear messages."""
    with pytest.raises(PhiError, match=message):
        predicate(text)


def test_error_message_points_at_the_problem():
    """Errors show the text with a ^ under the bad spot."""
    with pytest.raises(PhiError) as info:
        predicate("1.state = 'NY' and 1.stat = 'NJ'")
    lines = str(info.value).splitlines()
    assert lines[-1].index("^") - 4 == "1.state = 'NY' and ".index("and") + 4


def test_context_rules():
    """Aggregates not allowed in WHERE; non-grouping columns not allowed in HAVING; i.col only in predicates."""
    with pytest.raises(PhiError, match="WHERE is applied to single rows"):
        where("sum_quant > 3")
    with pytest.raises(PhiError, match="not a grouping attribute"):
        having("quant > 3")
    with pytest.raises(PhiError, match="only allowed in the such-that"):
        having("1.quant > 3")


# ----- analysis helpers -----

def test_analysis_helpers():
    """Helpers that the analyzer uses to find variables, columns, aggregates and top-level ANDs."""
    expression = parse_expression("1.prod = prod and 1.month < month and 1.quant > avg_quant", 1)
    assert variables_in(expression) == {1}
    assert bare_columns_in(expression) == {"prod", "month"}
    assert [a.key for a in aggregates_in(expression)] == ["0_avg_quant"]
    assert len(conjuncts(expression.root)) == 3
