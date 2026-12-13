"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_aggregates.py
Purpose: Unit tests for aggregate name parsing (phi/aggregates.py).
"""

import pytest

from phi.aggregates import Aggregate, parse_aggregate
from phi.errors import PhiError


@pytest.mark.parametrize("name", ["1_sum_quant", "sum_1_quant", "1_SUM_Quant"])
def test_both_naming_styles_give_the_same_aggregate(name):
    """Spec style and handout style (any case) normalize to the same thing."""
    assert parse_aggregate(name) == Aggregate(1, "sum", "quant")


@pytest.mark.parametrize("name", ["avg_quant", "0_avg_quant", "avg_0_quant"])
def test_whole_group_aggregates_use_variable_zero(name):
    """F0 aggregates can be written without a number or with 0."""
    assert parse_aggregate(name) == Aggregate(0, "avg", "quant")


def test_key_and_types():
    """The key is the normalized name; min/max keep the column type, count is never NULL."""
    assert parse_aggregate("max_2_cust").key == "2_max_cust"
    assert parse_aggregate("max_2_cust").result_type == "str"
    assert parse_aggregate("count_1_cust").result_type == "num"
    assert parse_aggregate("count_1_cust").nullable is False
    assert parse_aggregate("min_date").result_type == "date"


@pytest.mark.parametrize("name", ["cust", "quant", "hello", "x"])
def test_non_aggregates_return_none(name):
    """Plain columns and unrelated words are not aggregates."""
    assert parse_aggregate(name) is None


@pytest.mark.parametrize("name, message", [
    ("1_median_quant", "Unknown aggregate function 'median'"),
    ("median_quant", "Unknown aggregate function 'median'"),
    ("sum_1_qty", "Unknown column 'qty'"),
    ("sum_qty", "Unknown column 'qty'"),
    ("avg_1_cust", "needs a number column"),
    ("sum_date", "needs a number column"),
])
def test_bad_aggregates_give_clear_errors(name, message):
    """Typos in the function or column name are reported, not silently ignored."""
    with pytest.raises(PhiError, match=message):
        parse_aggregate(name)


def test_variable_out_of_range():
    """An aggregate of variable 4 is rejected when n = 3."""
    with pytest.raises(PhiError, match="n\\) is 3"):
        parse_aggregate("4_sum_quant", n=3)
    assert parse_aggregate("3_sum_quant", n=3).var == 3
