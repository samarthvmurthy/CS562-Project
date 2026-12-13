"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_compare.py
Purpose: Unit tests for how compare.py normalizes results before comparing.
"""

import datetime
import decimal

from compare import normalize_rows, query_paths


def test_python_and_postgres_numbers_compare_equal():
    """A Python float average equals a PostgreSQL numeric after rounding; int equals Decimal."""
    mine = normalize_rows([["Boo", 460.65000000001, 977]])
    theirs = normalize_rows([["Boo", decimal.Decimal("460.6500000000"), decimal.Decimal(977)]])
    assert mine == theirs


def test_row_order_does_not_matter_and_nulls_sort():
    """Rows are sorted, and NULLs do not break the sort."""
    first = normalize_rows([["b", None], ["a", 2], ["a", None]])
    second = normalize_rows([["a", None], ["b", None], ["a", 2]])
    assert first == second == [["a", 2.0], ["a", None], ["b", None]]


def test_real_differences_remain():
    """Differences beyond 4 decimal places, and NULL vs 0, are still different."""
    assert normalize_rows([[1.0001]]) != normalize_rows([[1.0002]])
    assert normalize_rows([[None]]) != normalize_rows([[0]])
    day = datetime.date(2016, 1, 1)
    assert normalize_rows([[day]]) == normalize_rows([[datetime.date(2016, 1, 1)]])


def test_query_paths():
    """Short names and file paths both find the .txt/.sql pair."""
    assert query_paths("q3") == ("queries/q3.txt", "queries/q3.sql")
    assert query_paths("queries/q3.txt") == ("queries/q3.txt", "queries/q3.sql")
