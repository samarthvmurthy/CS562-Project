"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/esql.py
Purpose: Read a query written in ESQL (the extended SQL of MF/EMF queries)
         and work out the six Phi operands from it, so the user can type a
         query instead of the operands. Example:

             select cust, sum(x.quant), sum(y.quant), sum(z.quant)
             from sales
             where year = 2016
             group by cust; x, y, z
             such that x.state = 'NY', y.state = 'NJ', z.state = 'CT'
             having sum(x.quant) > 2 * sum(y.quant)

         How the operands are found:
           S      = the select list (its text is kept for the column headers)
           V      = the attributes before ';' or ':' in the group by
                    (GROUP BY may be left out: then V is empty and n = 0)
           n      = the number of grouping variables after ';' or ':'
                    (they are numbered 1, 2, 3, ... in that order)
           sigma  = the such that conditions, one per grouping variable
           G      = the having condition
           F      = every aggregate used in select, such that and having
           WHERE  = the where condition

         The grouping variable names are renamed to numbers (x.state ->
         1.state), so after this file the query is handled exactly like
         Phi input by phi/parser.py.

Map of this file:
    1. Clause patterns       CLAUSES, EsqlResult (the result object)
    2. Text helpers          mask_quotes(), strip_comments(), looks_like_esql()
    3. Clauses               split_clauses(): query -> {clause keyword: text};
                             read_group_by(): attributes and variable names
    4. Grouping variables    rename_variables() x.col -> 1.col;
                             variables_used() which variables a condition uses
    5. SUCH THAT             split_top_level_and(), read_such_that():
                             one predicate per grouping variable
    6. Entry points          parse_esql(); parse_any_text() / parse_any_file()
                             detect ESQL or Phi and call the right reader
"""

import re
from dataclasses import dataclass

from phi.aggregates import AGGREGATE_FUNCTIONS
from phi.errors import PhiError
from phi.parser import ALL_COLUMNS, build_query, clean_text, parse_text, split_list
from phi.schema import SALES_COLUMNS
from phi.translator import KEYWORDS

# ---------------------------------------------------------------------------
# 1. Clause patterns and the result object
# ---------------------------------------------------------------------------

# Clause keywords, in the order they must appear.
CLAUSES = ["select", "from", "where", "group by", "such that", "having"]
CLAUSE_PATTERN = re.compile(r"\b(select|from|where|group\s+by|such\s+that|having)\b", re.IGNORECASE)

# A grouping variable column such as x.state (name, dot, column).
VARIABLE_COLUMN = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)")

# The parser adds aggregates missing from F-VECT with a warning. For a query
# there is no F-VECT to forget, so these warnings are not shown.
ADDED_AGGREGATE_WARNING = "was not in F-VECT"


@dataclass
class EsqlResult:
    """A query read from ESQL: the checked PhiQuery, the Phi sections it was built from,
    and the grouping variable names in order (names[0] is variable 1)."""

    query: object
    sections: dict
    variable_names: list


# ---------------------------------------------------------------------------
# 2. Text helpers
# ---------------------------------------------------------------------------

def mask_quotes(text):
    """Return `text` with everything inside quotes replaced by spaces (same length).

    Searching the masked text for keywords and x.column never matches
    inside a text value such as 'Group by me', and positions still line up.
    """
    masked = []
    quote = None
    for char in text:
        if quote:
            masked.append(quote if char == quote else " ")
            if char == quote:
                quote = None
        else:
            if char in "'\"":
                quote = char
            masked.append(char)
    return "".join(masked)


def strip_comments(text):
    """Remove comment lines (starting with -- or #) and a final ';'."""
    lines = [line for line in text.splitlines()
             if not line.strip().startswith(("--", "#"))]
    body = "\n".join(lines).strip()
    return body[:-1].strip() if body.endswith(";") else body


def looks_like_esql(text):
    """True if the text is a query (its first real line starts with SELECT but is not a Phi header)."""
    body = strip_comments(clean_text(text))
    first_line = body.splitlines()[0].strip() if body else ""
    return (bool(re.match(r"select\b", first_line, re.IGNORECASE))
            and not re.match(r"select\s+(attribute|condition)", first_line, re.IGNORECASE))


# ---------------------------------------------------------------------------
# 3. Splitting the query into clauses
# ---------------------------------------------------------------------------

def split_clauses(text):
    """Split the query into {clause keyword: text}. Raises PhiError on a missing or misplaced clause."""
    # Find every clause keyword (outside quotes) with its position.
    masked = mask_quotes(text)
    found = []
    for match in CLAUSE_PATTERN.finditer(masked):
        keyword = " ".join(match.group(1).lower().split())  # "group  by" -> "group by"
        found.append((keyword, match.start(), match.end()))

    if not found or found[0][0] != "select" or masked[:found[0][1]].strip():
        raise PhiError("A query must start with SELECT.")
    # Each clause's text runs from the end of its keyword to the next keyword.
    clauses = {}
    last_position = -1
    for index, (keyword, start, end) in enumerate(found):
        if keyword in clauses:
            raise PhiError(f"The query has more than one {keyword.upper()} clause.")
        position = CLAUSES.index(keyword)
        if position < last_position:
            raise PhiError(f"{keyword.upper()} is in the wrong place. The order is: "
                           f"SELECT, FROM, WHERE, GROUP BY, SUCH THAT, HAVING.")
        last_position = position
        clause_end = found[index + 1][1] if index + 1 < len(found) else len(text)
        clauses[keyword] = text[end:clause_end].strip()

    if "from" not in clauses:
        raise PhiError("The query has no FROM clause.")
    if clauses["from"].lower() != "sales":
        raise PhiError(f"FROM must be the sales table, not '{clauses['from']}'.")
    return clauses


def read_group_by(text):
    """Split 'cust, prod; x, y' (or ':') into (grouping attributes text, list of variable names)."""
    masked = mask_quotes(text)
    separator = re.search(r"[;:]", masked)  # "group by cust; x, y" or "group by cust: x, y"
    if not separator:
        return text.strip(), []  # no grouping variables: a plain group-by (n = 0)
    attributes = text[:separator.start()].strip()
    names = [name.strip() for name in text[separator.end():].split(",") if name.strip()]

    # Check each variable name.
    seen = set()
    for name in names:
        lower = name.lower()
        if not re.fullmatch(r"[A-Za-z_]\w*", name):
            raise PhiError(f"'{name}' is not a valid grouping variable name. Use names like x, y or ny.")
        if lower in SALES_COLUMNS or lower in KEYWORDS or lower in AGGREGATE_FUNCTIONS:
            raise PhiError(f"'{name}' cannot be a grouping variable name because it is a "
                           f"column, keyword or function name.")
        if lower in seen:
            raise PhiError(f"The grouping variable '{name}' is listed twice.")
        seen.add(lower)
    return attributes, names


# ---------------------------------------------------------------------------
# 4. Grouping variable names
# ---------------------------------------------------------------------------

def rename_variables(text, numbers):
    """Replace x.col with 1.col (using `numbers`, name -> number). Raises PhiError on an unknown name."""
    masked = mask_quotes(text)
    pieces = []
    last = 0
    for match in VARIABLE_COLUMN.finditer(masked):
        name = match.group(1).lower()
        if name not in numbers:
            known = ", ".join(numbers) or "none"
            raise PhiError(f"'{text[match.start():match.end()]}' uses '{match.group(1)}', which is "
                           f"not a grouping variable (the grouping variables are: {known}).")
        pieces.append(text[last:match.start()])
        pieces.append(f"{numbers[name]}.{match.group(2)}")
        last = match.end()
    pieces.append(text[last:])
    return "".join(pieces)


def is_aggregate_argument(masked, position):
    """True if the text just before `position` is an aggregate call such as 'avg(' ."""
    pattern = r"\b(" + "|".join(AGGREGATE_FUNCTIONS) + r")\s*\(\s*$"
    return re.search(pattern, masked[:position], re.IGNORECASE) is not None


def variables_used(text, numbers):
    """Return the set of grouping variable numbers whose row columns (x.col) appear in `text`.

    x.col inside an aggregate, as in avg(x.quant), is a use of x's aggregate,
    not of a row column, so it does not count.
    """
    masked = mask_quotes(text)
    return {numbers[match.group(1).lower()]
            for match in VARIABLE_COLUMN.finditer(masked)
            if match.group(1).lower() in numbers
            and not is_aggregate_argument(masked, match.start())}


# ---------------------------------------------------------------------------
# 5. The SUCH THAT clause
# ---------------------------------------------------------------------------

def split_top_level_and(text):
    """Split a condition on its top-level ANDs; return (pieces, has_top_level_or).

    The AND inside 'BETWEEN a AND b' and anything inside parentheses is not split.
    """
    masked = mask_quotes(text)
    pieces = []
    start = 0
    depth = 0
    open_betweens = 0
    has_or = False
    for match in re.finditer(r"\(|\)|\b[A-Za-z_]\w*\b", masked):
        token = match.group(0)
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif depth == 0:
            word = token.lower()
            if word == "between":
                open_betweens += 1
            elif word == "and" and open_betweens:
                open_betweens -= 1  # this AND belongs to BETWEEN
            elif word == "and":
                pieces.append(text[start:match.start()].strip())
                start = match.end()
            elif word == "or":
                has_or = True
    pieces.append(text[start:].strip())
    return [piece for piece in pieces if piece], has_or


def read_such_that(text, numbers):
    """Turn the SUCH THAT clause into {variable number: condition text using i.col}.

    Conditions may be separated by commas (handout style) or joined with AND
    (spec style); each part is given to the grouping variable whose columns it uses.
    """
    parts_by_var = {}
    for condition in split_list(text, separators=","):
        conjuncts, has_or = split_top_level_and(condition)
        if has_or and len(variables_used(condition, numbers)) > 1:
            raise PhiError(f"The condition '{condition}' mixes grouping variables with OR. Write "
                           f"one condition per grouping variable, separated by commas.")
        if has_or:
            conjuncts = [condition]  # keep an OR condition whole
        for conjunct in conjuncts:
            used = variables_used(conjunct, numbers)
            if not used:
                raise PhiError(f"The such that condition '{conjunct}' does not use any grouping "
                               f"variable. Write it like x.state = 'NY'.")
            if len(used) > 1:
                raise PhiError(f"The such that condition '{conjunct}' uses columns of more than one "
                               f"grouping variable. A condition may use the columns of one variable "
                               f"only; refer to other variables through aggregates like avg(x.quant).")
            parts_by_var.setdefault(used.pop(), []).append(rename_variables(conjunct, numbers))
    return {var: " and ".join(parts) for var, parts in parts_by_var.items()}


# ---------------------------------------------------------------------------
# 6. Entry points
# ---------------------------------------------------------------------------

def variable_help(names):
    """A note such as '(grouping variables: x = 1, y = 2)' to add to error messages."""
    if not names:
        return ""
    pairs = ", ".join(f"{name} = {number}" for number, name in enumerate(names, start=1))
    return f"\n(The grouping variables are numbered in group by order: {pairs}.)"


def parse_esql(text):
    """Read an ESQL query and return an EsqlResult. Raises PhiError with a clear message."""
    body = strip_comments(clean_text(text))
    if not body:
        raise PhiError("The query is empty.")
    clauses = split_clauses(body)
    # No GROUP BY: no grouping attributes and no grouping variables (a plain
    # select if S has no aggregates, otherwise one group over all rows).
    attributes, names = read_group_by(clauses.get("group by", ""))
    numbers = {name.lower(): number for number, name in enumerate(names, start=1)}

    if "such that" in clauses and not names:
        raise PhiError("The query has SUCH THAT but no grouping variables. List them after "
                       "the grouping attributes, e.g. group by cust; x, y")

    try:
        predicates = read_such_that(clauses.get("such that", ""), numbers)
        select_text = rename_variables(clauses["select"], numbers)
        sections = {
            "S": select_text,
            "n": str(len(names)),
            "V": attributes,
            "F": "",  # every aggregate used is added by build_query
            "SIGMA": "\n".join(predicates[var] for var in sorted(predicates)),
            "G": rename_variables(clauses.get("having", ""), numbers),
            "WHERE": rename_variables(clauses.get("where", ""), numbers),
        }
        query = build_query(sections)
    except PhiError as error:
        raise PhiError(f"{error}{variable_help(names)}") from None

    # Use the select items as typed (e.g. "sum(x.quant)") for the output headers.
    # A * stands for every column, so it is expanded the same way the parser does.
    typed_items = []
    for typed in split_list(clauses["select"]):
        typed_items += list(SALES_COLUMNS) if typed == ALL_COLUMNS else [typed]
    for item, typed in zip(query.select, typed_items):
        item.text = typed
    query.warnings = [warning for warning in query.warnings
                      if ADDED_AGGREGATE_WARNING not in warning]
    sections["F"] = ", ".join(aggregate.key for aggregate in query.aggregates)
    return EsqlResult(query, sections, names)


def parse_any_text(text):
    """Read a query in either format: an ESQL query or the Phi operands.

    Returns (PhiQuery, EsqlResult or None). The EsqlResult is None for Phi input.
    """
    if looks_like_esql(text):
        result = parse_esql(text)
        return result.query, result
    return parse_text(text), None


def parse_any_file(path):
    """Read a query file in either format. Returns (PhiQuery, EsqlResult or None)."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise PhiError(f"Cannot read the query file '{path}': {exc.strerror}.") from None
    return parse_any_text(text)
