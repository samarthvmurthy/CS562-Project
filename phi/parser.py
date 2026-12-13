"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/parser.py
Purpose: Read the six operands of the Phi operator (S, n, V, F-VECT, the
         such-that predicates and HAVING), plus an optional WHERE, and check
         them. The result is a PhiQuery object that the code generator uses.

Accepted input (the spec format; section headers end with a colon):

    SELECT ATTRIBUTE(S):
    cust, 1_sum_quant, 2_sum_quant, 3_sum_quant
    NUMBER OF GROUPING VARIABLES(n):
    3
    GROUPING ATTRIBUTES(V):
    cust
    F-VECT([F]):
    1_sum_quant, 1_avg_quant, 2_sum_quant, 3_sum_quant, 3_avg_quant
    SELECT CONDITION-VECT([σ]):
    1.state='NY'
    2.state='NJ'
    3.state='CT'
    HAVING_CONDITION(G):
    1_sum_quant > 2 * 2_sum_quant or 1_avg_quant > 3_avg_quant
    WHERE:
    NONE

The handout format (headers written as comments such as "# 1. S - ...",
predicates separated by ";") is accepted too.
"""

import re
from dataclasses import dataclass, field

from phi.aggregates import Aggregate
from phi.errors import PhiError
from phi.schema import SALES_COLUMNS, column_list
from phi.translator import (AggregateRef, ExprContext, Expression, aggregates_in,
                            parse_expression, translate, translate_condition, variables_in)

# Section keys, in the order they are asked for in interactive mode.
SECTION_ORDER = ["S", "n", "V", "F", "SIGMA", "G", "WHERE"]

# Header text shown to the user for each section.
SECTION_TITLES = {
    "S": "SELECT ATTRIBUTE(S)",
    "n": "NUMBER OF GROUPING VARIABLES(n)",
    "V": "GROUPING ATTRIBUTES(V)",
    "F": "F-VECT([F])",
    "SIGMA": "SELECT CONDITION-VECT([σ])",
    "G": "HAVING_CONDITION(G)",
    "WHERE": "WHERE",
}

# Sections that must be present in a query file.
REQUIRED_SECTIONS = ["S", "n", "V", "F"]

# Header patterns, matched at the start of a line (case is ignored).
HEADER_PATTERNS = [
    ("S", r"SELECT\s+ATTRIBUTE"),
    ("n", r"NUMBER\s+OF\s+GROUPING\s+VAR"),
    ("V", r"GROUPING\s+ATTRIBUTE"),
    ("F", r"F\s*[-_]?\s*VECT"),
    ("SIGMA", r"SELECT\s+CONDITION|PRED(ICATE)?\s*[-_]?\s*LIST|SUCH\s+THAT"),
    ("G", r"HAVING"),
    ("WHERE", r"WHERE"),
]

# Extra short headers allowed only in comment lines, as in the handout ("# 1. S - ...").
COMMENT_HEADER_PATTERNS = [
    ("S", r"S\b"),
    ("n", r"n\b"),
    ("V", r"V\b"),
]

# Characters that word processors and PDFs put in place of plain ones.
CHARACTER_FIXES = {
    "\u2018": "'", "\u2019": "'",    # curly single quotes
    "\u201c": '"', "\u201d": '"',    # curly double quotes
    "\u2013": "-", "\u2014": "-",    # en dash and em dash
    "\u00a0": " ",                   # non-breaking space
}

# Words that mean "this section is empty".
EMPTY_WORDS = {"", "none", "null", "-", "n/a"}


@dataclass
class SelectItem:
    """One item of S: the text exactly as typed (used as the column header) and its parsed form."""

    text: str
    expression: Expression


@dataclass
class PhiQuery:
    """The six Phi operands (plus WHERE), parsed and checked."""

    select: list                 # list of SelectItem (operand S)
    n: int                       # number of grouping variables
    group_attrs: list            # grouping attributes V
    aggregates: list             # F-VECT as Aggregate objects, F0 ones included
    predicates: dict             # grouping variable number -> Expression (operand σ)
    having: object = None        # Expression or None (operand G)
    where: object = None         # Expression or None
    warnings: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# Splitting the input into sections
# ---------------------------------------------------------------------------

def clean_text(text):
    """Replace curly quotes, long dashes and non-breaking spaces with plain characters."""
    for bad, good in CHARACTER_FIXES.items():
        text = text.replace(bad, good)
    return text


def match_header(line):
    """If `line` is a section header, return (section key, text after the colon); else None.

    A plain line counts as a header only if it starts with a header name and
    either has a colon or is all upper case, so normal content is never
    mistaken for a header. A comment line (#) is a header only when it is
    numbered like the handout ("# 1. S - ..."), so ordinary comments such as
    "# having sum(x.quant) > ..." stay comments; numbered comment headers may
    also use the short names S, n and V.
    """
    stripped = line.strip()
    is_comment = stripped.startswith("#")
    body = stripped.lstrip("#").strip()
    numbering = re.match(r"^\d+\s*[.)]\s*", body)  # numbering like "1." or "4)"
    if is_comment and not numbering:
        return None
    if numbering:
        body = body[numbering.end():]

    patterns = HEADER_PATTERNS + (COMMENT_HEADER_PATTERNS if is_comment else [])
    for key, pattern in patterns:
        flags = 0 if pattern in ("S\\b", "n\\b", "V\\b") else re.IGNORECASE
        if not re.match(pattern, body, flags):
            continue
        if is_comment:
            return key, ""  # the rest of a comment header is a description, not content
        if ":" in body:
            return key, body.split(":", 1)[1].strip()
        if body == body.upper() and not re.search(r"[=<>'\"]", body):
            return key, ""
    return None


def split_sections(text):
    """Split the input text into {section key: content text}.

    Raises PhiError for repeated sections or text that is outside any section.
    """
    sections = {}
    current = None
    for line_number, raw_line in enumerate(clean_text(text).splitlines(), start=1):
        line = raw_line.strip()
        header = match_header(line)
        if header:
            key, inline_content = header
            if key in sections:
                raise PhiError(f"Line {line_number}: the section {SECTION_TITLES[key]} "
                               f"appears twice.")
            sections[key] = [inline_content] if inline_content else []
            current = key
        elif not line or line.startswith("#"):
            continue  # blank lines and comments are ignored
        elif current is None:
            raise PhiError(f"Line {line_number}: '{line}' is not inside any section. "
                           f"The file should start with {SECTION_TITLES['S']}:")
        else:
            sections[current].append(line)
    return {key: "\n".join(lines) for key, lines in sections.items()}


def split_list(text, separators=","):
    """Split `text` on any of `separators`, but not inside quotes or parentheses.

    Empty pieces are dropped. Used for comma lists and for predicate lists.
    """
    pieces = []
    current = []
    depth = 0
    quote = None
    for char in text:
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char in separators and depth <= 0:
            pieces.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    pieces.append("".join(current).strip())
    return [piece for piece in pieces if piece]


def is_empty(text):
    """True if a section's content means 'nothing' (empty or NONE)."""
    return text is None or text.strip().lower() in EMPTY_WORDS


# ---------------------------------------------------------------------------
# Building and checking the PhiQuery
# ---------------------------------------------------------------------------

def parse_n(text):
    """Read the number of grouping variables; it must be a whole number 0 or more."""
    value = (text or "").strip()
    if not re.fullmatch(r"\d+", value):
        raise PhiError(f"NUMBER OF GROUPING VARIABLES(n) must be a whole number like 0, 1 or 3, "
                       f"not '{value}'.")
    return int(value)


def parse_group_attrs(text, warnings):
    """Read the grouping attributes V and check that each one is a column of sales."""
    attrs = []
    for item in split_list(text or ""):
        name = item.lower()
        if is_empty(name):
            continue
        if name not in SALES_COLUMNS:
            raise PhiError(f"GROUPING ATTRIBUTES(V): unknown column '{item}'. "
                           f"Columns of sales are: {column_list()}.")
        if name in attrs:
            warnings.append(f"Grouping attribute '{name}' is listed twice; using it once.")
            continue
        attrs.append(name)
    return attrs


def parse_f_vect(text, n):
    """Read F-VECT into a list of Aggregate objects, without repeats."""
    aggregates = []
    for item in split_list(text or ""):
        if is_empty(item):
            continue
        try:
            expression = parse_expression(item, n)
        except PhiError as exc:
            raise PhiError(f"F-VECT([F]): {exc}") from None
        if not isinstance(expression.root, AggregateRef):
            raise PhiError(f"F-VECT([F]): '{item}' is not an aggregate. "
                           f"Write it like 1_sum_quant, sum_1_quant or avg_quant.")
        if expression.root.aggregate not in aggregates:
            aggregates.append(expression.root.aggregate)
    return aggregates


def parse_select(text, n, group_attrs):
    """Read S: grouping attributes, aggregates or expressions over them."""
    items = []
    for item in split_list(text or ""):
        try:
            expression = parse_expression(item, n)
            translate(expression, ExprContext("select", group_attrs))  # type check only
        except PhiError as exc:
            raise PhiError(f"SELECT ATTRIBUTE(S): {exc}") from None
        items.append(SelectItem(item, expression))
    if not items:
        raise PhiError("SELECT ATTRIBUTE(S) is empty. List at least one attribute or aggregate.")
    return items


def parse_predicates(text, n, group_attrs, warnings):
    """Read the such-that predicates into {variable number: Expression}.

    Predicates may be on separate lines or separated by ';' (or ','). Each
    one must name its grouping variable through i.column. Several predicates
    for the same variable are joined with AND.
    """
    pieces_by_var = {}
    for piece in split_list(text or "", separators="\n;,"):
        if is_empty(piece):
            continue
        try:
            expression = parse_expression(piece, n)
        except PhiError as exc:
            raise PhiError(f"SELECT CONDITION-VECT([σ]): {exc}") from None
        variables = variables_in(expression)
        if not variables:
            raise PhiError(f"SELECT CONDITION-VECT([σ]): the predicate '{piece}' does not say "
                           f"which grouping variable it is for. Write it like 1.state='NY'.")
        if len(variables) > 1:
            numbers = " and ".join(str(var) for var in sorted(variables))
            raise PhiError(f"SELECT CONDITION-VECT([σ]): the predicate '{piece}' uses columns "
                           f"of grouping variables {numbers}. A predicate may only use i.column "
                           f"of its own variable; refer to other variables through their "
                           f"aggregates, e.g. 1_avg_quant.")
        pieces_by_var.setdefault(variables.pop(), []).append(piece)

    predicates = {}
    for var in range(1, n + 1):
        pieces = pieces_by_var.get(var)
        if not pieces:
            warnings.append(f"Grouping variable {var} has no predicate, so it covers every "
                            f"row of its group.")
            continue
        # Several pieces for one variable are joined with AND.
        combined = pieces[0] if len(pieces) == 1 else " and ".join(f"({p})" for p in pieces)
        expression = parse_expression(combined, n)
        try:
            translate_condition(expression, ExprContext("predicate", group_attrs, var))
        except PhiError as exc:
            raise PhiError(f"SELECT CONDITION-VECT([σ]), grouping variable {var}: {exc}") from None
        predicates[var] = expression
    return predicates


def parse_condition(text, n, group_attrs, kind, title):
    """Read a HAVING or WHERE condition. Returns an Expression, or None if it is empty."""
    if is_empty(text):
        return None
    condition = " ".join(text.split("\n"))
    try:
        expression = parse_expression(condition, n)
        translate_condition(expression, ExprContext(kind, group_attrs))
    except PhiError as exc:
        raise PhiError(f"{title}: {exc}") from None
    return expression


def add_missing_aggregates(query):
    """Add aggregates used in S, the predicates or HAVING but missing from F-VECT, with a warning."""
    used = []
    for item in query.select:
        used += aggregates_in(item.expression)
    for var in sorted(query.predicates):
        used += aggregates_in(query.predicates[var])
    if query.having:
        used += aggregates_in(query.having)
    for aggregate in used:
        if aggregate not in query.aggregates:
            query.aggregates.append(aggregate)
            query.warnings.append(f"Aggregate {aggregate.key} is used but was not in F-VECT, "
                                  f"so it was added.")


def build_query(sections):
    """Build a checked PhiQuery from {section key: content text}.

    Works for both file input and interactive input. Raises PhiError with a
    clear message on the first problem found.
    """
    for key in REQUIRED_SECTIONS:
        if key not in sections:
            raise PhiError(f"The section {SECTION_TITLES[key]}: is missing.")

    warnings = []
    n = parse_n(sections["n"])
    group_attrs = parse_group_attrs(sections["V"], warnings)
    if n > 0 and "SIGMA" not in sections:
        raise PhiError(f"n is {n}, so the section {SECTION_TITLES['SIGMA']}: is needed.")

    query = PhiQuery(
        select=parse_select(sections["S"], n, group_attrs),
        n=n,
        group_attrs=group_attrs,
        aggregates=parse_f_vect(sections["F"], n),
        predicates=parse_predicates(sections.get("SIGMA"), n, group_attrs, warnings),
        having=parse_condition(sections.get("G"), n, group_attrs, "having",
                               SECTION_TITLES["G"]),
        where=parse_condition(sections.get("WHERE"), n, group_attrs, "where",
                              SECTION_TITLES["WHERE"]),
        warnings=warnings,
    )
    add_missing_aggregates(query)
    return query


def parse_text(text):
    """Parse a whole Phi input given as one string."""
    return build_query(split_sections(text))


def parse_file(path):
    """Parse a Phi input file. Raises PhiError if the file cannot be read or is invalid."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise PhiError(f"Cannot read the query file '{path}': {exc.strerror}.") from None
    return parse_text(text)
