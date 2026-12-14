"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: tests/test_parser.py
Purpose: Unit tests for reading Phi input (phi/parser.py).
"""

import pytest

from phi.errors import PhiError
from phi.parser import parse_text, split_sections
from phi.schema import SALES_COLUMNS

# The example from the project spec, pasted with curly quotes as in the PDF.
SPEC_EXAMPLE = """
SELECT ATTRIBUTE(S):
cust, 1_sum_quant, 2_sum_quant, 3_sum_quant
NUMBER OF GROUPING VARIABLES(n):
3
GROUPING ATTRIBUTES(V):
cust
F-VECT([F]):
1_sum_quant, 1_avg_quant, 2_sum_quant, 3_sum_quant, 3_avg_quant
SELECT CONDITION-VECT([σ]):
1.state=\u2019NY\u2019
2.state=\u2019NJ\u2019
3.state=\u2019CT\u2019
HAVING_CONDITION(G):
1_sum_quant > 2 * 2_sum_quant or 1_avg_quant > 3_avg_quant
"""

# The example from the "Overall Logic" handout: comment headers, ; separated predicates.
HANDOUT_EXAMPLE = """
# 1. S - projected columns / expressions
cust, count_1_quant, sum_2_quant, max_3_quant
# 2. n - number of grouping variables
3
# 3. V - grouping attributes
cust
# 4. F-VECT \u2013 vector of aggregate functions
count_1_quant, sum_2_quant, max_3_quant
# 5. PRED-LIST \u2013 list of predicates for grouping var\u2019s
1.state = \u2018NY\u2019; 2.state = \u2018NJ\u2019; 3.state = \u2018CT\u2019
# 6. HAVING
NONE
"""

# The 11/27 milestone query: n = 0 with a WHERE section.
SIMPLE_GROUP_BY = """
SELECT ATTRIBUTE(S):
cust, prod, avg_quant, max_quant
NUMBER OF GROUPING VARIABLES(n):
0
GROUPING ATTRIBUTES(V):
cust, prod
F-VECT([F]):
avg_quant, max_quant
SELECT CONDITION-VECT([σ]):
HAVING_CONDITION(G):
NONE
WHERE:
year=2016
"""


def make_query(select="cust, 1_sum_quant", n="1", group="cust", f_vect="1_sum_quant",
               sigma="1.state='NY'", having="NONE", where=None):
    """Build a small Phi input with chosen sections, for error tests."""
    text = (f"SELECT ATTRIBUTE(S):\n{select}\nNUMBER OF GROUPING VARIABLES(n):\n{n}\n"
            f"GROUPING ATTRIBUTES(V):\n{group}\nF-VECT([F]):\n{f_vect}\n"
            f"SELECT CONDITION-VECT([σ]):\n{sigma}\nHAVING_CONDITION(G):\n{having}\n")
    if where is not None:
        text += f"WHERE:\n{where}\n"
    return parse_text(text)


def test_spec_example():
    """The spec input parses into the expected operands."""
    query = parse_text(SPEC_EXAMPLE)
    assert [item.text for item in query.select] == ["cust", "1_sum_quant", "2_sum_quant", "3_sum_quant"]
    assert query.n == 3
    assert query.group_attrs == ["cust"]
    assert [a.key for a in query.aggregates] == \
        ["1_sum_quant", "1_avg_quant", "2_sum_quant", "3_sum_quant", "3_avg_quant"]
    assert query.predicates[1].text == "1.state='NY'"  # curly quotes fixed
    assert query.predicates[3].text == "3.state='CT'"
    assert query.having.text.startswith("1_sum_quant > 2 * 2_sum_quant")
    assert query.where is None
    assert query.warnings == []


def test_handout_example():
    """Handout format: comment headers, handout aggregate names, ; separated predicates."""
    query = parse_text(HANDOUT_EXAMPLE)
    assert query.n == 3
    assert [a.key for a in query.aggregates] == ["1_count_quant", "2_sum_quant", "3_max_quant"]
    assert sorted(query.predicates) == [1, 2, 3]
    assert query.predicates[2].text == "2.state = 'NJ'"
    assert query.having is None


def test_simple_group_by_with_where():
    """n = 0 with an empty predicate section and a WHERE."""
    query = parse_text(SIMPLE_GROUP_BY)
    assert query.n == 0
    assert query.group_attrs == ["cust", "prod"]
    assert [a.key for a in query.aggregates] == ["0_avg_quant", "0_max_quant"]
    assert query.predicates == {}
    assert query.where.text == "year=2016"


def test_inline_section_content_and_lowercase_headers():
    """Content may follow the colon on the header line; headers in any case."""
    query = parse_text("select attribute(s): cust, sum_quant\nnumber of grouping variables(n): 0\n"
                       "grouping attributes(v): cust\nf-vect([f]): sum_quant\n")
    assert query.n == 0
    assert query.aggregates[0].key == "0_sum_quant"


def test_missing_aggregates_are_added_with_warning():
    """Aggregates used in S, predicates or HAVING but missing from F are added."""
    query = make_query(select="cust, 1_sum_quant, 1_max_quant", n="2", f_vect="1_sum_quant",
                       sigma="1.state='NY'\n2.state='NJ' and 2.quant > avg_quant",
                       having="2_count_quant > 0")
    keys = [a.key for a in query.aggregates]
    assert keys == ["1_sum_quant", "1_max_quant", "0_avg_quant", "2_count_quant"]
    assert len([w for w in query.warnings if "was not in F-VECT" in w]) == 3


def test_several_predicates_for_one_variable_are_anded():
    """Two lines for variable 1 become one condition."""
    query = make_query(sigma="1.state='NY'\n1.year=2016")
    assert query.predicates[1].text == "(1.state='NY') and (1.year=2016)"


def test_variable_without_predicate_warns():
    """A variable with no predicate is allowed, with a warning."""
    query = make_query(n="2", sigma="1.state='NY'")
    assert 2 not in query.predicates
    assert any("Grouping variable 2 has no predicate" in w for w in query.warnings)


def test_select_expression_and_empty_group_by():
    """S may hold expressions; V may be empty (one group over all rows)."""
    query = make_query(select="sum_quant / count_quant", n="0", group="", f_vect="", sigma="")
    assert query.group_attrs == []
    assert [a.key for a in query.aggregates] == ["0_sum_quant", "0_count_quant"]


@pytest.mark.parametrize("kwargs, message", [
    ({"n": "three"}, "must be a whole number"),
    ({"n": "-1"}, "must be a whole number"),
    ({"group": "customer"}, "unknown column 'customer'"),
    ({"f_vect": "1_median_quant"}, "Unknown aggregate function 'median'"),
    ({"f_vect": "quant"}, "is not an aggregate"),
    ({"f_vect": "2_sum_quant"}, "n\\) is 1"),
    ({"select": "cust, quant"}, "not a grouping attribute"),
    ({"select": ""}, "SELECT ATTRIBUTE\\(S\\) is empty"),
    ({"sigma": "state='NY'"}, "does not say which grouping variable"),
    ({"n": "2", "sigma": "1.state='NY' and 2.state='NJ'"}, "grouping variables 1 and 2"),
    ({"sigma": "2.state='NY'"}, "n\\) is 1"),
    ({"having": "quant > 5"}, "HAVING_CONDITION\\(G\\)"),
    ({"where": "sum_quant > 5"}, "WHERE: WHERE is applied to single rows"),
])
def test_input_errors(kwargs, message):
    """Bad input gives a clear PhiError naming the section."""
    with pytest.raises(PhiError, match=message):
        make_query(**kwargs)


def test_missing_and_repeated_sections():
    """Missing required sections and repeated headers are reported."""
    with pytest.raises(PhiError, match="F-VECT\\(\\[F\\]\\): is missing"):
        parse_text("SELECT ATTRIBUTE(S):\ncust\nNUMBER OF GROUPING VARIABLES(n):\n0\n"
                   "GROUPING ATTRIBUTES(V):\ncust\n")
    with pytest.raises(PhiError, match="appears twice"):
        split_sections("HAVING:\nNONE\nHAVING:\nNONE\n")
    with pytest.raises(PhiError, match="not inside any section"):
        split_sections("cust, prod\nSELECT ATTRIBUTE(S):\ncust\n")
    # n = 1 with no predicate section at all is an error.
    with pytest.raises(PhiError, match="SELECT CONDITION-VECT"):
        parse_text("SELECT ATTRIBUTE(S):\ncust\nNUMBER OF GROUPING VARIABLES(n):\n1\n"
                   "GROUPING ATTRIBUTES(V):\ncust\nF-VECT([F]):\nNONE\n")


def test_plain_select_with_star():
    """n = 0, no V and no aggregates in S is a plain select; * expands to every column."""
    query = parse_text(open("queries/q11.txt").read())
    assert query.plain
    assert [item.text for item in query.select] == list(SALES_COLUMNS)
    assert query.aggregates == [] and query.group_attrs == []
    assert query.where.text == "state = 'NY' and year = 2016"


def test_plain_select_ignores_f_vect_and_rejects_having():
    """A plain select may use expressions over row columns; F-VECT is dropped, HAVING is an error."""
    query = make_query(select="cust, quant * 2", n="0", group="", f_vect="sum_quant", sigma="")
    assert query.plain and query.aggregates == []
    assert any("F-VECT is not used" in warning for warning in query.warnings)
    with pytest.raises(PhiError, match="plain select .* Put conditions on rows in WHERE"):
        make_query(select="cust", n="0", group="", f_vect="", sigma="", having="quant > 5")


@pytest.mark.parametrize("kwargs", [
    {"select": "*, sum_quant", "n": "0", "group": "", "f_vect": "", "sigma": ""},   # aggregate
    {"select": "*", "n": "0", "group": "cust", "f_vect": "", "sigma": ""},          # V given
    {"select": "*"},                                                              # n = 1
])
def test_star_only_in_plain_select(kwargs):
    """* is rejected as soon as the query groups (n > 0, V given or aggregates in S)."""
    with pytest.raises(PhiError, match="only allowed in a plain select"):
        make_query(**kwargs)


def test_grouping_query_still_is_a_grouping_query():
    """Aggregates in S with no V stay one group over all rows, not a plain select."""
    query = make_query(select="sum_quant", n="0", group="", f_vect="", sigma="")
    assert not query.plain


def test_bare_column_error_explains_grouping():
    """A bare column that is not in V gets the 'grouping queries' explanation."""
    with pytest.raises(PhiError, match="MF/EMF queries are grouping queries.*inside an aggregate "
                                       "such as max_quant"):
        make_query(select="cust, quant")


def test_plain_comments_are_not_headers():
    """A comment that starts with a header word (e.g. '# having ...') is just a comment."""
    query = parse_text("# having sum(x.quant) > 5\n# such that x.state = 'NY'\n" + SPEC_EXAMPLE)
    assert query.n == 3
