"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/aggregates.py
Purpose: Parse aggregate names such as 1_sum_quant, sum_1_quant or avg_quant
         into one normalized form: (grouping variable number, function, column).

Map of this file:
    1. Accepted names     AGGREGATE_FUNCTIONS and the three naming-style regexes
    2. Aggregate          the normalized form, with .key / .result_type / .nullable
    3. Reading names      make_aggregate() checks the parts, parse_aggregate() reads a name

Example: "1_sum_quant", "sum_1_quant" and sum(1.quant) all become
Aggregate(var=1, func="sum", column="quant"), whose key is "1_sum_quant".
"""

import re
from dataclasses import dataclass

from phi.errors import PhiError
from phi.schema import SALES_COLUMNS, TYPE_NAMES, column_list

# ---------------------------------------------------------------------------
# 1. Accepted names
# ---------------------------------------------------------------------------

# The aggregate functions the engine can compute in Python.
AGGREGATE_FUNCTIONS = ("sum", "count", "avg", "min", "max")

# Functions that only make sense on numbers.
NUMERIC_ONLY_FUNCTIONS = ("sum", "avg")

# Naming styles that are accepted (all matched in lower case):
#   1_sum_quant  -> spec style:      <var>_<func>_<column>
#   sum_1_quant  -> handout style:   <func>_<var>_<column>
#   sum_quant    -> whole group (F0): <func>_<column>, same as 0_sum_quant
SPEC_STYLE = re.compile(r"^(\d+)_([a-z]+)_([a-z][a-z0-9_]*)$")
HANDOUT_STYLE = re.compile(r"^([a-z]+)_(\d+)_([a-z][a-z0-9_]*)$")
WHOLE_GROUP_STYLE = re.compile(r"^([a-z]+)_([a-z][a-z0-9_]*)$")


# ---------------------------------------------------------------------------
# 2. The normalized form of an aggregate
# ---------------------------------------------------------------------------

@dataclass(frozen=True)  # frozen: can be compared with == and used in sets
class Aggregate:
    """One aggregate of the F-VECT, e.g. Aggregate(1, "sum", "quant") for 1_sum_quant.

    var 0 means the whole group (the F0 aggregates).
    """

    var: int
    func: str
    column: str

    @property
    def key(self):
        """Normalized name used as the field name in the mf-structure, e.g. '1_sum_quant'."""
        return f"{self.var}_{self.func}_{self.column}"

    @property
    def result_type(self):
        """Simple type of the aggregate value: count/sum/avg give numbers, min/max keep the column type."""
        if self.func in ("count", "sum", "avg"):
            return "num"
        return SALES_COLUMNS[self.column]

    @property
    def nullable(self):
        """True if the value can be NULL (no rows matched). Only count is never NULL (it is 0)."""
        return self.func != "count"


# ---------------------------------------------------------------------------
# 3. Reading and checking aggregate names
# ---------------------------------------------------------------------------

def make_aggregate(var, func, column, n=None, original=None):
    """Build and validate an Aggregate from its three parts.

    `n` is the number of grouping variables (None skips the range check).
    `original` is the text the user typed, used in error messages.
    Raises PhiError with a clear message if any part is invalid.
    """
    shown = original or f"{var}_{func}_{column}"
    if func not in AGGREGATE_FUNCTIONS:
        raise PhiError(f"Unknown aggregate function '{func}' in '{shown}'. "
                       f"Use one of: {', '.join(AGGREGATE_FUNCTIONS)}.")
    if column not in SALES_COLUMNS:
        raise PhiError(f"Unknown column '{column}' in '{shown}'. "
                       f"Columns of sales are: {column_list()}.")
    if func in NUMERIC_ONLY_FUNCTIONS and SALES_COLUMNS[column] != "num":
        column_type = TYPE_NAMES[SALES_COLUMNS[column]]
        raise PhiError(f"'{shown}': {func} needs a number column, but '{column}' is {column_type}.")
    if n is not None and var > n:
        raise PhiError(f"'{shown}' uses grouping variable {var}, but the number of "
                       f"grouping variables (n) is {n}.")
    return Aggregate(var, func, column)


def parse_aggregate(name, n=None):
    """Parse an aggregate name in any accepted style.

    Returns an Aggregate, or None if `name` does not look like an aggregate
    at all (for example a plain column name such as 'cust').
    Raises PhiError if it looks like an aggregate but is invalid,
    e.g. '1_median_quant' or 'sum_1_qty'.
    """
    text = name.strip().lower()

    # Try the two styles that carry a variable number first.
    match = SPEC_STYLE.match(text)
    if match:
        var_text, func, column = match.groups()
        return make_aggregate(int(var_text), func, column, n, name)
    match = HANDOUT_STYLE.match(text)
    if match:
        func, var_text, column = match.groups()
        return make_aggregate(int(var_text), func, column, n, name)

    # Whole-group style <func>_<column>. Only treat it as an aggregate if at
    # least one half is recognized, so typos get a helpful message while
    # unrelated words fall through to "unknown name" in the translator.
    match = WHOLE_GROUP_STYLE.match(text)
    if match:
        func, column = match.groups()
        if func in AGGREGATE_FUNCTIONS or column in SALES_COLUMNS:
            return make_aggregate(0, func, column, n, name)
    return None
