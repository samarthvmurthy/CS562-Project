"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_esql.py
Purpose: Unit tests for reading ESQL queries (phi/esql.py): the derived Phi
         operands must equal the hand-written Phi files of the demo queries.
"""

import pytest

from phi.errors import PhiError
from phi.esql import looks_like_esql, parse_any_text, parse_esql, split_top_level_and
from phi.parser import parse_file


@pytest.mark.parametrize("number", range(1, 12))
def test_esql_versions_match_phi_files(number):
    """queries/esql/qN_esql.txt gives the same operands as queries/qN.txt."""
    esql = parse_esql(open(f"queries/esql/q{number}_esql.txt").read()).query
    phi = parse_file(f"queries/q{number}.txt")
    assert esql.n == phi.n
    assert esql.group_attrs == phi.group_attrs
    # Every aggregate the Phi file computes and uses is also computed for the ESQL query.
    assert {a.key for a in phi.aggregates} <= {a.key for a in esql.aggregates}
    assert len(esql.select) == len(phi.select)
    assert sorted(esql.predicates) == sorted(phi.predicates)
    assert (esql.having is None) == (phi.having is None)
    assert (esql.where is None) == (phi.where is None)


def test_spec_query_with_and_joined_conditions():
    """Spec style: all conditions joined with AND are split per grouping variable."""
    result = parse_esql("select cust, sum(x.quant), sum(y.quant) from sales "
                        "group by cust: x, y such that x.state = 'NY' and y.state = 'NJ' "
                        "having sum(x.quant) > 2 * sum(y.quant);")
    assert result.sections["SIGMA"] == "1.state = 'NY'\n2.state = 'NJ'"
    assert result.sections["G"] == "sum(1.quant) > 2 * sum(2.quant)"
    assert [item.text for item in result.query.select] == ["cust", "sum(x.quant)", "sum(y.quant)"]
    assert result.query.warnings == []


def test_dependent_condition_goes_to_its_own_variable():
    """y.quant > avg(x.quant) belongs to y: x.quant inside avg() is x's aggregate, not a row column."""
    result = parse_esql("select cust, count(y.quant) from sales group by cust; x, y "
                        "such that x.state = 'NY', y.state = 'NJ' and y.quant > avg(x.quant)")
    assert result.query.predicates[2].text == "2.state = 'NJ' and 2.quant > avg(1.quant)"


def test_between_and_or_are_kept_together():
    """The AND of BETWEEN is not a split point; an OR condition stays whole."""
    assert split_top_level_and("x.date between '2018-01-01' and '2018-03-31' and y.day <= 7") == \
        (["x.date between '2018-01-01' and '2018-03-31'", "y.day <= 7"], False)
    result = parse_esql("select prod, count(x.quant) from sales group by prod; x "
                        "such that x.state = 'NY' or x.state = 'NJ'")
    assert result.query.predicates[1].text == "1.state = 'NY' or 1.state = 'NJ'"


def test_text_inside_quotes_is_not_read_as_keywords_or_variables():
    """'group by' or 'x.y' inside a text value does not confuse the reader."""
    result = parse_esql("select cust, count(x.quant) from sales group by cust; x "
                        "such that x.prod = 'group by x.state'")
    assert result.query.predicates[1].text == "1.prod = 'group by x.state'"


def test_format_detection():
    """Phi files and ESQL files are told apart; comments before the query are fine."""
    assert looks_like_esql("-- my query\nselect cust, sum(quant) from sales group by cust")
    assert not looks_like_esql("SELECT ATTRIBUTE(S):\ncust\n")
    query, esql_result = parse_any_text("SELECT ATTRIBUTE(S):\ncust, sum_quant\n"
                                        "NUMBER OF GROUPING VARIABLES(n):\n0\n"
                                        "GROUPING ATTRIBUTES(V):\ncust\nF-VECT([F]):\nsum_quant\n")
    assert query.n == 0 and esql_result is None


@pytest.mark.parametrize("text, message", [
    ("cust from sales group by cust", "must start with SELECT"),
    ("select cust from orders group by cust", "must be the sales table"),
    ("select cust, sum(quant) from sales", "MF/EMF queries are grouping queries"),
    ("select * from sales group by cust", "only allowed in a plain select"),
    ("select * from sales having count(quant) > 1", "no groups to filter"),
    ("select cust from sales group by cust having count(quant) > 1 where year = 2016",
     "wrong place"),
    ("select cust, sum(w.quant) from sales group by cust; x such that x.state='NY'",
     "not a grouping variable"),
    ("select cust from sales group by cust; x, x such that x.state='NY'", "listed twice"),
    ("select cust from sales group by cust; state such that state.quant > 1",
     "cannot be a grouping variable name"),
    ("select cust from sales group by cust such that x.state='NY'", "no grouping variables"),
    ("select cust from sales group by cust; x, y such that x.state='NY' and y.quant > x.quant",
     "more than one grouping variable"),
    ("select cust from sales group by cust; x, y such that x.state='NY' or y.state='NJ'",
     "mixes grouping variables with OR"),
    ("select cust from sales group by cust; x such that cust = 'Dan'",
     "does not use any grouping variable"),
    ("select cust, sum(x.qty) from sales group by cust; x such that x.state='NY'",
     "Unknown column 'qty'"),
])
def test_esql_errors(text, message):
    """Bad queries give clear messages."""
    with pytest.raises(PhiError, match=message):
        parse_esql(text)


def test_errors_name_the_variable_numbers():
    """Errors from the shared checks explain how x, y map to 1, 2."""
    with pytest.raises(PhiError, match="x = 1, y = 2"):
        parse_esql("select cust, sum(x.quant) from sales group by cust; x, y "
                   "such that x.state = 5, y.state = 'NJ'")


def test_plain_select_without_group_by():
    """No GROUP BY and no aggregates is a plain select; * headers are the column names."""
    result = parse_esql("select *, quant * 2 from sales where state = 'NY';")
    assert result.query.plain
    assert [item.text for item in result.query.select] == [
        "cust", "prod", "day", "month", "year", "state", "quant", "date", "quant * 2"]
