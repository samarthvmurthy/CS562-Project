"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_analyzer.py
Purpose: Unit tests for the scan plan (phi/analyzer.py): MF vs EMF lookup
         and the dependency levels.
"""

import pytest

from phi.analyzer import LOOKUP_EMF, LOOKUP_MF, analyze
from phi.errors import PhiError
from phi.parser import parse_text


def plan_for(group, predicates, n=None, select=None):
    """Parse a small query with the given V and predicate lines and return its ScanPlan."""
    n = n if n is not None else len(predicates)
    select = select or ", ".join([group.split(",")[0]] + [f"{i}_count_quant" for i in range(1, n + 1)])
    text = (f"SELECT ATTRIBUTE(S):\n{select}\nNUMBER OF GROUPING VARIABLES(n):\n{n}\n"
            f"GROUPING ATTRIBUTES(V):\n{group}\nF-VECT([F]):\nNONE\n"
            f"SELECT CONDITION-VECT([σ]):\n" + "\n".join(predicates) + "\n")
    return analyze(parse_text(text))


def test_no_bare_attribute_is_mf():
    """1.state='NY' implicitly means rows of this group: MF."""
    assert plan_for("cust", ["1.state='NY'"]).lookup == {1: LOOKUP_MF}


def test_equality_on_every_grouping_attribute_is_mf():
    """1.prod = prod and 1.month = month covers all of V: still a direct lookup."""
    plan = plan_for("prod, month", ["1.prod = prod and 1.month = month and 1.year = 2017"])
    assert plan.lookup[1] == LOOKUP_MF


@pytest.mark.parametrize("predicate", [
    "1.prod = prod",                         # only part of V
    "1.prod = prod and 1.month < month",     # not an equality
    "1.prod = prod or 1.month = month",      # equalities not at the top level
])
def test_emf_cases(predicate):
    """Anything else that uses a grouping attribute needs the loop over all groups."""
    assert plan_for("prod, month", [predicate]).lookup[1] == LOOKUP_EMF


def test_independent_variables_share_one_scan():
    """Three independent variables are all computed in scan 1."""
    plan = plan_for("cust", ["1.state='NY'", "2.state='NJ'", "3.state='CT'"])
    assert plan.levels == [[1, 2, 3]]


def test_dependent_variables_get_later_scans():
    """2 needs 1, 3 needs 2: three scans; 4 is independent and joins scan 1."""
    plan = plan_for("cust", ["1.state='NY'",
                             "2.quant > 1_avg_quant",
                             "3.quant > 2_max_quant",
                             "4.state='CT'"])
    assert plan.levels == [[1, 4], [2], [3]]
    assert plan.dependencies[3] == {2}


def test_whole_group_aggregate_is_not_a_dependency():
    """F0 aggregates are ready after scan 0, so they do not add a level."""
    assert plan_for("cust", ["1.quant > avg_quant"]).levels == [[1]]


def test_cycle_is_an_error():
    """1 needs 2 and 2 needs 1: no order exists."""
    with pytest.raises(PhiError, match="cycle"):
        plan_for("cust", ["1.quant > 2_avg_quant", "2.quant > 1_avg_quant"])


def test_variable_without_aggregates_needs_no_scan():
    """A variable whose aggregates are never used is left out of the scans."""
    plan = plan_for("cust", ["1.state='NY'", "2.state='NJ'"], select="cust, 1_count_quant")
    assert plan.levels == [[1]]
    assert plan.unused == [2]
