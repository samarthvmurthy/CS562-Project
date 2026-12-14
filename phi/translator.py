"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/translator.py
Purpose: Turn the user's conditions and expressions (WHERE, the such-that
         predicates, HAVING and SELECT items) into Python code that runs
         inside the generated program.

How it works (no eval of user text anywhere):
  1. tokenize()       splits the text into tokens.
  2. ExpressionParser builds a small syntax tree, checking every name
                      against the sales schema and the aggregate rules.
  3. translate()      type-checks the tree and writes Python code over
                      `row` (the current sales tuple) and `entry` (the
                      mf-structure entry of a group).

NULL handling: aggregates other than count can be NULL (None) when no rows
matched. Any part of an expression that touches such a value is written with
the helpers in RUNTIME_HELPERS, which follow SQL rules: a comparison with
NULL is unknown, and unknown is treated as false at the end. Division by zero
also gives NULL. This way the generated program never crashes on NULLs.
Parts with no nullable values are written as plain, readable Python.

Examples, for the predicate of grouping variable 1:
    1.state = 'NY' and 1.quant > 100
      -> row['state'] == 'NY' and row['quant'] > 100
    1.state = 'NY' and 1.quant > avg_quant         (avg_quant can be NULL)
      -> sql_and(row['state'] == 'NY', compare(row['quant'], '>', entry['0_avg_quant']))

Map of this file:
    1. Tokens               tokenize()                text -> list of Token
    2. Syntax tree nodes    Literal, ColumnRef, AggregateRef, Comparison, ...
    3. Parser               ExpressionParser, parse_expression()   tokens -> tree
    4. Tree helpers         walk(), aggregates_in(), variables_in(), conjuncts()
                            (used by parser.py and analyzer.py to inspect a tree)
    5. Translation          ExprContext, Translator, translate(), translate_condition()
                            tree -> Python code, with type and name checks
    6. Runtime helpers      RUNTIME_HELPERS: compare, arith, sql_and, sql_or, sql_not,
                            copied as text into every generated program
"""

import datetime
import re
from dataclasses import dataclass

from phi.aggregates import AGGREGATE_FUNCTIONS, Aggregate, make_aggregate, parse_aggregate
from phi.errors import PhiError
from phi.schema import SALES_COLUMNS, TYPE_NAMES, column_list

# ---------------------------------------------------------------------------
# 1. Tokens
# ---------------------------------------------------------------------------

# Order matters: "1.state" must be read as a variable column before the
# number rule sees "1", and "1_sum_quant" must be read as a name.
TOKEN_RULES = [
    ("STRING", r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\""),
    ("VARCOL", r"\d+\.[A-Za-z_]\w*"),
    ("NAME", r"\d+_[A-Za-z]\w*|[A-Za-z_]\w*"),
    ("NUMBER", r"\d+(?:\.\d+)?|\.\d+"),
    ("OP", r"<=|>=|<>|!=|==|=|<|>|\+|-|\*|/|%|\(|\)|,"),
    ("SPACE", r"\s+"),
]
TOKEN_REGEX = re.compile("|".join(f"(?P<{kind}>{pattern})" for kind, pattern in TOKEN_RULES))

# Words with a special meaning inside expressions.
KEYWORDS = {"and", "or", "not", "is", "null", "between", "in"}

# User comparison operator -> Python operator.
COMPARISON_OPERATORS = {"=": "==", "==": "==", "<>": "!=", "!=": "!=",
                        "<": "<", "<=": "<=", ">": ">", ">=": ">="}


@dataclass
class Token:
    """One token of an expression: its kind, its text and where it sits in the source."""

    kind: str
    text: str
    start: int
    end: int


def error_at(text, position, message):
    """Build an error message that shows the expression with a ^ under the bad spot."""
    return f"{message}\n    {text}\n    {' ' * position}^"


def tokenize(text):
    """Split an expression into a list of Tokens, ending with an END token.

    Raises PhiError on a character that cannot start any token.
    """
    tokens = []
    position = 0
    while position < len(text):
        match = TOKEN_REGEX.match(text, position)
        if not match:
            char = text[position]
            if char in "'\"":
                message = "This text value is missing its closing quote"
            else:
                message = f"Unexpected character '{char}'"
            raise PhiError(error_at(text, position, message))
        if match.lastgroup != "SPACE":  # spaces only separate tokens
            tokens.append(Token(match.lastgroup, match.group(), match.start(), match.end()))
        position = match.end()
    tokens.append(Token("END", "", len(text), len(text)))
    return tokens


# ---------------------------------------------------------------------------
# 2. Syntax tree nodes. Every node remembers its start/end in the source text so
# error messages can quote exactly what the user typed.
# ---------------------------------------------------------------------------

@dataclass
class Node:
    """Base class of all syntax tree nodes."""

    start: int
    end: int


@dataclass
class Literal(Node):
    """A number or a quoted text value."""

    value: object
    type: str  # "num" or "str"


@dataclass
class ColumnRef(Node):
    """A sales column: `1.state` (var=1) or a bare `cust` (var=None)."""

    column: str
    var: object  # int or None


@dataclass
class AggregateRef(Node):
    """A use of an aggregate such as 1_sum_quant."""

    aggregate: Aggregate


@dataclass
class Negate(Node):
    """Unary minus: -x."""

    operand: Node


@dataclass
class Arithmetic(Node):
    """Arithmetic on numbers: + - * / %."""

    op: str
    left: Node
    right: Node


@dataclass
class Comparison(Node):
    """A comparison; `op` is already the Python operator (==, !=, <, ...)."""

    op: str
    left: Node
    right: Node


@dataclass
class Not(Node):
    """Logical NOT."""

    operand: Node


@dataclass
class Logical(Node):
    """Logical AND / OR; `op` is "and" or "or"."""

    op: str
    left: Node
    right: Node


@dataclass
class IsNull(Node):
    """x IS NULL / x IS NOT NULL."""

    operand: Node
    negated: bool


@dataclass
class Expression:
    """A parsed expression: the source text plus the root of its syntax tree."""

    text: str
    root: Node


# ---------------------------------------------------------------------------
# 3. Parser (recursive descent). Precedence, lowest first:
#   OR < AND < NOT < comparison / IS NULL / BETWEEN / IN < + - < * / % < unary -
# ---------------------------------------------------------------------------

class ExpressionParser:
    """Builds a syntax tree from the tokens of one expression."""

    def __init__(self, text, n=None):
        """Prepare to parse `text`; `n` (number of grouping variables) is used for range checks."""
        self.text = text
        self.n = n
        self.tokens = tokenize(text)
        self.index = 0

    # ----- small token helpers -----

    def peek(self, offset=0):
        """Return the token `offset` places ahead without consuming it."""
        return self.tokens[min(self.index + offset, len(self.tokens) - 1)]

    def advance(self):
        """Consume and return the current token."""
        token = self.tokens[self.index]
        self.index += 1
        return token

    @staticmethod
    def is_keyword(token, word):
        """True if `token` is the keyword `word` (any letter case)."""
        return token.kind == "NAME" and token.text.lower() == word

    @staticmethod
    def is_op(token, *ops):
        """True if `token` is one of the given operator symbols."""
        return token.kind == "OP" and token.text in ops

    def accept_keyword(self, word):
        """Consume the current token if it is keyword `word`; return it or None."""
        if self.is_keyword(self.peek(), word):
            return self.advance()
        return None

    def expect_op(self, op, message):
        """Consume operator `op` or raise PhiError with `message`."""
        if self.is_op(self.peek(), op):
            return self.advance()
        raise self.error(self.peek(), message)

    def error(self, token, message):
        """Make a PhiError pointing at `token`."""
        if token.kind == "END":
            message += " (the expression ended too early)"
        return PhiError(error_at(self.text, token.start, message))

    # ----- grammar rules -----

    def parse(self):
        """Parse the whole text and return the root node."""
        if self.peek().kind == "END":
            raise PhiError("The expression is empty.")
        node = self.parse_or()
        if self.peek().kind != "END":
            raise self.error(self.peek(), f"Unexpected '{self.peek().text}'")
        return node

    def parse_or(self):
        """or_expr := and_expr (OR and_expr)*"""
        node = self.parse_and()
        while self.accept_keyword("or"):
            right = self.parse_and()
            node = Logical(node.start, right.end, "or", node, right)
        return node

    def parse_and(self):
        """and_expr := not_expr (AND not_expr)*"""
        node = self.parse_not()
        while self.accept_keyword("and"):
            right = self.parse_not()
            node = Logical(node.start, right.end, "and", node, right)
        return node

    def parse_not(self):
        """not_expr := NOT not_expr | comparison"""
        token = self.accept_keyword("not")
        if token:
            operand = self.parse_not()
            return Not(token.start, operand.end, operand)
        return self.parse_comparison()

    def parse_comparison(self):
        """comparison := additive [ op additive | IS [NOT] NULL | [NOT] BETWEEN a AND b | [NOT] IN (list) ]"""
        left = self.parse_additive()
        token = self.peek()

        # a = b, a <> b, a < b, ...
        if token.kind == "OP" and token.text in COMPARISON_OPERATORS:
            self.advance()
            right = self.parse_additive()
            if self.peek().kind == "OP" and self.peek().text in COMPARISON_OPERATORS:
                raise self.error(self.peek(), "Chained comparisons like a < b < c are not "
                                              "supported; write a < b and b < c")
            return Comparison(left.start, right.end, COMPARISON_OPERATORS[token.text], left, right)

        # a IS NULL, a IS NOT NULL
        if self.accept_keyword("is"):
            negated = self.accept_keyword("not") is not None
            null_token = self.peek()
            if not self.accept_keyword("null"):
                raise self.error(null_token, "Expected NULL after IS")
            return IsNull(left.start, null_token.end, left, negated)

        # Optional NOT in front of BETWEEN / IN.
        negated = False
        if self.is_keyword(token, "not") and (self.is_keyword(self.peek(1), "between")
                                              or self.is_keyword(self.peek(1), "in")):
            self.advance()
            negated = True

        # a BETWEEN low AND high  ->  a >= low and a <= high
        if self.accept_keyword("between"):
            low = self.parse_additive()
            if not self.accept_keyword("and"):
                raise self.error(self.peek(), "Expected AND inside BETWEEN")
            high = self.parse_additive()
            node = Logical(left.start, high.end, "and",
                           Comparison(left.start, low.end, ">=", left, low),
                           Comparison(left.start, high.end, "<=", left, high))
            return Not(left.start, high.end, node) if negated else node

        # a IN (x, y, z)  ->  a = x or a = y or a = z
        if self.accept_keyword("in"):
            self.expect_op("(", "Expected '(' after IN")
            items = [self.parse_additive()]
            while self.is_op(self.peek(), ","):
                self.advance()
                items.append(self.parse_additive())
            close = self.expect_op(")", "Expected ')' to close the IN list")
            node = Comparison(left.start, items[0].end, "==", left, items[0])
            for item in items[1:]:
                node = Logical(left.start, item.end, "or", node,
                               Comparison(left.start, item.end, "==", left, item))
            node.end = close.end
            return Not(left.start, close.end, node) if negated else node

        if negated:  # "not" was consumed but nothing valid followed
            raise self.error(self.peek(), "Expected BETWEEN or IN after NOT")
        return left

    def parse_additive(self):
        """additive := multiplicative (('+' | '-') multiplicative)*"""
        node = self.parse_multiplicative()
        while self.is_op(self.peek(), "+", "-"):
            op = self.advance().text
            right = self.parse_multiplicative()
            node = Arithmetic(node.start, right.end, op, node, right)
        return node

    def parse_multiplicative(self):
        """multiplicative := unary (('*' | '/' | '%') unary)*"""
        node = self.parse_unary()
        while self.is_op(self.peek(), "*", "/", "%"):
            op = self.advance().text
            right = self.parse_unary()
            node = Arithmetic(node.start, right.end, op, node, right)
        return node

    def parse_unary(self):
        """unary := '-' unary | '+' unary | primary"""
        if self.is_op(self.peek(), "-"):
            token = self.advance()
            operand = self.parse_unary()
            return Negate(token.start, operand.end, operand)
        if self.is_op(self.peek(), "+"):
            self.advance()
            return self.parse_unary()
        return self.parse_primary()

    def parse_primary(self):
        """primary := number | 'text' | i.column | name | func(arg) | '(' or_expr ')'"""
        token = self.peek()

        if token.kind == "NUMBER":
            self.advance()
            value = float(token.text) if "." in token.text else int(token.text)
            return Literal(token.start, token.end, value, "num")

        if token.kind == "STRING":
            self.advance()
            quote = token.text[0]
            value = token.text[1:-1].replace(quote * 2, quote)  # '' inside means one quote
            return Literal(token.start, token.end, value, "str")

        if token.kind == "VARCOL":
            self.advance()
            var_text, column = token.text.split(".", 1)
            return self.make_column(token, column.lower(), int(var_text))

        if token.kind == "NAME":
            word = token.text.lower()
            if word in KEYWORDS:
                raise self.error(token, f"Unexpected keyword '{token.text}'")
            if self.is_op(self.peek(1), "("):
                return self.parse_function_call()
            self.advance()
            try:
                aggregate = parse_aggregate(word, self.n)
            except PhiError as exc:
                raise PhiError(error_at(self.text, token.start, str(exc))) from None
            if aggregate:
                return AggregateRef(token.start, token.end, aggregate)
            if word in SALES_COLUMNS:
                return ColumnRef(token.start, token.end, word, None)
            raise self.error(token, f"Unknown name '{token.text}'. Use a column of sales "
                                    f"({column_list()}), i.column for a grouping variable, "
                                    f"or an aggregate like 1_sum_quant")

        if self.is_op(token, "("):
            self.advance()
            inner = self.parse_or()
            self.expect_op(")", "Expected ')'")
            return inner

        raise self.error(token, "Expected a value here" if token.kind == "END"
                         else f"Unexpected '{token.text}'")

    def parse_function_call(self):
        """Aggregate written as a call: sum(1.quant), avg(quant). A bare column means the whole group."""
        name_token = self.advance()
        func = name_token.text.lower()
        self.advance()  # the "("
        if func not in AGGREGATE_FUNCTIONS:
            raise self.error(name_token, f"Unknown function '{name_token.text}'. Aggregates are: "
                                         f"{', '.join(AGGREGATE_FUNCTIONS)}")
        argument = self.peek()
        if argument.kind == "VARCOL":
            var_text, column = argument.text.split(".", 1)
            var = int(var_text)
        elif argument.kind == "NAME":
            var, column = 0, argument.text
        else:
            raise self.error(argument, f"{func}() needs a column such as quant or 1.quant")
        self.advance()
        close = self.expect_op(")", "Expected ')'")
        original = self.text[name_token.start:close.end]
        try:
            aggregate = make_aggregate(var, func, column.lower(), self.n, original)
        except PhiError as exc:
            raise PhiError(error_at(self.text, name_token.start, str(exc))) from None
        return AggregateRef(name_token.start, close.end, aggregate)

    def make_column(self, token, column, var):
        """Build a ColumnRef for i.column after checking the column and the variable number."""
        if column not in SALES_COLUMNS:
            raise self.error(token, f"Unknown column '{column}'. Columns of sales are: {column_list()}")
        if var < 1:
            raise self.error(token, f"'{token.text}': grouping variables are numbered from 1. "
                                    f"Put conditions on all rows in the WHERE section instead")
        if self.n is not None and var > self.n:
            raise self.error(token, f"'{token.text}' uses grouping variable {var}, but the "
                                    f"number of grouping variables (n) is {self.n}")
        return ColumnRef(token.start, token.end, column, var)


def parse_expression(text, n=None):
    """Parse one expression or condition and return an Expression.

    `n` is the number of grouping variables, used to reject e.g. 4.state when n = 3.
    Raises PhiError with a pointer to the problem on bad input.
    """
    parser = ExpressionParser(text, n)
    return Expression(text, parser.parse())


# ---------------------------------------------------------------------------
# 4. Tree walking helpers (used by the parser and the analyzer)
# ---------------------------------------------------------------------------

def child_nodes(node):
    """Return the direct children of a node."""
    if isinstance(node, (Arithmetic, Comparison, Logical)):
        return [node.left, node.right]
    if isinstance(node, (Negate, Not, IsNull)):
        return [node.operand]
    return []


def walk(node):
    """Yield `node` and every node below it."""
    yield node
    for child in child_nodes(node):
        yield from walk(child)


def aggregates_in(expression):
    """Return the aggregates used in an Expression, in order of first use, without repeats."""
    found = []
    for node in walk(expression.root):
        if isinstance(node, AggregateRef) and node.aggregate not in found:
            found.append(node.aggregate)
    return found


def variables_in(expression):
    """Return the set of grouping variable numbers used as i.column in an Expression."""
    return {node.var for node in walk(expression.root)
            if isinstance(node, ColumnRef) and node.var is not None}


def bare_columns_in(expression):
    """Return the set of columns used without a variable prefix (e.g. `cust`, not `1.cust`)."""
    return {node.column for node in walk(expression.root)
            if isinstance(node, ColumnRef) and node.var is None}


def conjuncts(node):
    """Split a condition on its top-level ANDs: a and (b or c) and d -> [a, (b or c), d]."""
    if isinstance(node, Logical) and node.op == "and":
        return conjuncts(node.left) + conjuncts(node.right)
    return [node]


# ---------------------------------------------------------------------------
# 5. Translation to Python code
# ---------------------------------------------------------------------------

# Where an expression appears; this decides which names are allowed.
CONTEXT_NAMES = {
    "where": "WHERE",
    "predicate": "a such-that predicate",
    "having": "HAVING",
    "select": "SELECT",
    "row": "SELECT",
}

# Kinds whose bare columns are read from the sales row itself, not from a group:
#   "where" - WHERE is applied to each row before grouping
#   "row"   - the SELECT items of a plain select (no grouping at all)
ROW_KINDS = ("where", "row")


@dataclass
class ExprContext:
    """Where an expression is used.

    kind:        "where", "predicate", "having", "select", or "row" (the SELECT
                 items of a plain select, which read each sales row directly)
    group_attrs: the grouping attributes V
    var:         for kind "predicate", the grouping variable it defines
    """

    kind: str
    group_attrs: list
    var: object = None


@dataclass
class Translated:
    """Result of translating a node: Python code, its simple type, and whether it can be NULL."""

    code: str
    type: str
    nullable: bool


class Translator:
    """Type-checks a syntax tree and writes the matching Python code."""

    def __init__(self, expression, context):
        """Remember the expression (for error messages) and its context."""
        self.expression = expression
        self.context = context

    def error(self, node, message):
        """Make a PhiError that points at `node` in the source text."""
        return PhiError(error_at(self.expression.text, node.start, message))

    def source(self, node):
        """Return the text the user typed for `node`."""
        return self.expression.text[node.start:node.end]

    def describe(self, node, translated):
        """Describe a value for error messages, e.g. "'state' (text)"."""
        return f"'{self.source(node)}' ({TYPE_NAMES[translated.type]})"

    def translate(self, node):
        """Translate any node by calling the method for its class.

        For example a Comparison node goes to translate_comparison().
        """
        method = getattr(self, "translate_" + type(node).__name__.lower())
        return method(node)

    def translate_literal(self, node):
        """Numbers and text values are written as Python literals."""
        return Translated(repr(node.value), node.type, False)

    def translate_columnref(self, node):
        """i.col reads the current row; a bare grouping attribute reads the mf-structure entry."""
        kind = self.context.kind
        column_type = SALES_COLUMNS[node.column]

        if node.var is not None:  # 1.state
            if kind != "predicate":
                raise self.error(node, f"{CONTEXT_NAMES[kind]} cannot use '{self.source(node)}'. "
                                       f"i.column is only allowed in the such-that predicates")
            if node.var != self.context.var:
                raise self.error(node, f"The predicate of grouping variable {self.context.var} "
                                       f"cannot use '{self.source(node)}'. To use variable "
                                       f"{node.var}, use one of its aggregates, e.g. "
                                       f"{node.var}_sum_quant")
            return Translated(f"row['{node.column}']", column_type, False)

        if kind in ROW_KINDS:  # WHERE and plain selects look at the raw row
            return Translated(f"row['{node.column}']", column_type, False)

        if node.column in self.context.group_attrs:  # grouping attribute of the group
            return Translated(f"entry['{node.column}']", column_type, False)

        if kind == "predicate":
            raise self.error(node, f"'{node.column}' is not a grouping attribute, so write "
                                   f"{self.context.var}.{node.column} to use the column of the row")
        listed = ", ".join(self.context.group_attrs) or "none"
        raise self.error(node, f"'{node.column}' is not a grouping attribute. MF/EMF queries are "
                               f"grouping queries, so a column in {CONTEXT_NAMES[kind]} must be one "
                               f"of the grouping attributes V (the group by list; now: {listed}) "
                               f"or be inside an aggregate such as max_{node.column}. To list rows "
                               f"without grouping, use n = 0, no V and no aggregates in SELECT")

    def translate_aggregateref(self, node):
        """Aggregates are read from the mf-structure entry of the group."""
        aggregate = node.aggregate
        if self.context.kind == "row":  # the parser never makes a plain select with aggregates
            raise self.error(node, f"A plain select cannot use the aggregate '{self.source(node)}'")
        if self.context.kind == "where":
            raise self.error(node, f"WHERE is applied to single rows before grouping, so it "
                                   f"cannot use the aggregate '{self.source(node)}'. Use HAVING")
        if self.context.kind == "predicate" and aggregate.var == self.context.var:
            raise self.error(node, f"The predicate of grouping variable {aggregate.var} cannot "
                                   f"use its own aggregate '{self.source(node)}'")
        return Translated(f"entry['{aggregate.key}']", aggregate.result_type, aggregate.nullable)

    def translate_negate(self, node):
        """Unary minus on a number."""
        operand = self.translate(node.operand)
        if operand.type != "num":
            raise self.error(node, f"Cannot negate {self.describe(node.operand, operand)}")
        if operand.nullable:
            return Translated(f"arith(0, '-', {operand.code})", "num", True)
        return Translated(f"-{operand.code}", "num", False)

    def translate_arithmetic(self, node):
        """+ - * / % on numbers. / and % always use arith() so dividing by zero gives NULL."""
        left = self.translate(node.left)
        right = self.translate(node.right)
        for side, translated in ((node.left, left), (node.right, right)):
            if translated.type != "num":
                raise self.error(side, f"'{node.op}' needs numbers, but got "
                                       f"{self.describe(side, translated)}")
        if node.op in ("/", "%") or left.nullable or right.nullable:
            return Translated(f"arith({left.code}, '{node.op}', {right.code})", "num", True)
        return Translated(f"({left.code} {node.op} {right.code})", "num", False)

    def coerce_literal(self, literal_node, other_type):
        """Turn a text literal into the type it is compared with, if possible.

        '2017-03-01' next to a date becomes a datetime.date, and '2016' next to
        a number becomes 2016. Returns a Translated, or None if no conversion applies.
        """
        if not (isinstance(literal_node, Literal) and literal_node.type == "str"):
            return None
        if other_type == "date":
            try:
                datetime.date.fromisoformat(literal_node.value)
            except ValueError:
                raise self.error(literal_node, f"'{literal_node.value}' is not a valid date. "
                                               f"Use the form YYYY-MM-DD") from None
            return Translated(f"datetime.date.fromisoformat({literal_node.value!r})", "date", False)
        if other_type == "num" and re.fullmatch(r"-?\d+(\.\d+)?", literal_node.value.strip()):
            return Translated(literal_node.value.strip(), "num", False)
        return None

    def translate_comparison(self, node):
        """Comparisons between two values of the same type."""
        left = self.translate(node.left)
        right = self.translate(node.right)
        # Let text literals adapt to the other side (dates, numbers in quotes).
        if left.type != right.type:
            left = self.coerce_literal(node.left, right.type) or left
            right = self.coerce_literal(node.right, left.type) or right
        if "bool" in (left.type, right.type):
            raise self.error(node, "Cannot compare conditions with each other; "
                                   "use and / or / not")
        if left.type != right.type:
            raise self.error(node, f"Cannot compare {self.describe(node.left, left)} with "
                                   f"{self.describe(node.right, right)}")
        if left.nullable or right.nullable:
            return Translated(f"compare({left.code}, '{node.op}', {right.code})", "bool", True)
        return Translated(f"{left.code} {node.op} {right.code}", "bool", False)

    def require_condition(self, node, translated):
        """Raise PhiError unless `translated` is a true/false condition."""
        if translated.type != "bool":
            raise self.error(node, f"Expected a condition (like quant > 10), but "
                                   f"'{self.source(node)}' is a {TYPE_NAMES[translated.type]}")

    def translate_not(self, node):
        """Logical NOT, three-valued if the operand can be unknown."""
        operand = self.translate(node.operand)
        self.require_condition(node.operand, operand)
        if operand.nullable:
            return Translated(f"sql_not({operand.code})", "bool", True)
        return Translated(f"not ({operand.code})", "bool", False)

    def translate_logical(self, node):
        """Logical AND / OR, three-valued if either side can be unknown."""
        left = self.translate(node.left)
        right = self.translate(node.right)
        self.require_condition(node.left, left)
        self.require_condition(node.right, right)
        if left.nullable or right.nullable:
            return Translated(f"sql_{node.op}({left.code}, {right.code})", "bool", True)
        return Translated(f"({left.code} {node.op} {right.code})", "bool", False)

    def translate_isnull(self, node):
        """IS NULL / IS NOT NULL; the result itself is never unknown."""
        operand = self.translate(node.operand)
        check = "is not None" if node.negated else "is None"
        return Translated(f"{operand.code} {check}", "bool", False)


def strip_outer_parens(code):
    """Remove one pair of parentheses around the whole code, if they match each other."""
    if not (code.startswith("(") and code.endswith(")")):
        return code
    depth = 0
    in_string = None
    for position, char in enumerate(code):
        if in_string:
            if char == in_string:
                in_string = None
        elif char in "'\"":
            in_string = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and position != len(code) - 1:
                return code  # the first "(" closes before the end
    return code[1:-1]


def translate(expression, context):
    """Translate an Expression used as a value (SELECT items). Returns a Translated."""
    translated = Translator(expression, context).translate(expression.root)
    translated.code = strip_outer_parens(translated.code)
    return translated


def translate_condition(expression, context):
    """Translate an Expression that must be a condition (WHERE, predicates, HAVING).

    Returns the Python code as a string. The code gives True, False or None
    (unknown); the generated program keeps a row or group only when it is True.
    """
    translator = Translator(expression, context)
    translated = translator.translate(expression.root)
    translator.require_condition(expression.root, translated)
    return strip_outer_parens(translated.code)


# ---------------------------------------------------------------------------
# 6. Runtime helpers, copied into every generated program. The translated code
# above calls them, so they must stay in sync with translate().
# ---------------------------------------------------------------------------

RUNTIME_HELPERS = '''
def compare(left, op, right):
    """Compare two values the SQL way: if either is NULL (None) the result is unknown (None)."""
    if left is None or right is None:
        return None
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    return left >= right


def arith(left, op, right):
    """Do arithmetic the SQL way: NULL in gives NULL out. Dividing by zero also gives NULL."""
    if left is None or right is None:
        return None
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if right == 0:
        return None  # avoid a crash on division or modulo by zero
    if op == "/":
        return left / right
    return left % right


def sql_and(left, right):
    """Three-valued AND: False if either side is False, else unknown (None) if either is unknown."""
    if left is False or right is False:
        return False
    if left is None or right is None:
        return None
    return True


def sql_or(left, right):
    """Three-valued OR: True if either side is True, else unknown (None) if either is unknown."""
    if left is True or right is True:
        return True
    if left is None or right is None:
        return None
    return False


def sql_not(value):
    """Three-valued NOT: unknown (None) stays unknown."""
    if value is None:
        return None
    return not value
'''
