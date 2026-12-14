"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/interactive.py
Purpose: Read a query interactively. The user first chooses how to enter it:
           1. type an ESQL query (select ... group by ...; x, y such that ...),
              which is turned into the Phi operands by phi/esql.py; or
           2. enter the Phi operands one section at a time.
         Every answer is checked with the same code that reads query files;
         on a mistake only that part is asked again. The input can then be
         saved as a query file.

Map of this file:
    1. InteractiveReader      asks the questions; ask_until_valid() repeats a
                              question until the answer passes its check
         choose_format()        1 = ESQL query, 2 = Phi operands
         read_esql()            reads a typed ESQL query
         read_sections()        reads the Phi operands one section at a time
    2. Entry points           format_query_text() writes sections as a query file;
                              read_query_interactively() runs the whole dialog
"""

from phi.errors import PhiError
from phi.esql import parse_esql
from phi.parser import (ALL_COLUMNS, SECTION_ORDER, SECTION_TITLES, build_query, clean_text,
                        is_empty, parse_condition, parse_f_vect, parse_group_attrs, parse_n,
                        parse_select, split_list)
from phi.translator import ExprContext, parse_expression, translate_condition, variables_in

# Example answer shown with each prompt (from the spec example).
EXAMPLES = {
    "S": "cust, 1_sum_quant, 2_sum_quant, 3_sum_quant",
    "n": "3",
    "V": "cust",
    "F": "1_sum_quant, 1_avg_quant, 2_sum_quant, 3_sum_quant, 3_avg_quant",
    "G": "1_sum_quant > 2 * 2_sum_quant or 1_avg_quant > 3_avg_quant   (or NONE)",
    "WHERE": "year = 2016   (or NONE)",
}


class InputCancelled(Exception):
    """Raised when the user ends the input (Ctrl-D or Ctrl-C)."""


# ---------------------------------------------------------------------------
# 1. The question-and-answer dialog
# ---------------------------------------------------------------------------

class InteractiveReader:
    """Asks for each section and checks it. `ask` and `say` can be replaced in tests."""

    def __init__(self, ask=input, say=print):
        """`ask(prompt)` returns one line typed by the user; `say(text)` shows a message."""
        self.ask_function = ask
        self.say = say

    def ask(self, prompt):
        """Ask for one line; curly quotes and long dashes are fixed. Ctrl-D/Ctrl-C cancel."""
        try:
            return clean_text(self.ask_function(prompt)).strip()
        except (EOFError, KeyboardInterrupt):
            raise InputCancelled() from None

    def ask_until_valid(self, prompt, check):
        """Ask until `check(answer)` does not raise PhiError; return the answer and check's result."""
        while True:
            answer = self.ask(prompt)
            try:
                return answer, check(answer)
            except PhiError as error:
                self.say(f"  Error: {error}")
                self.say("  Please try again.")

    def ask_section(self, key, check):
        """Show a section title with its example, then ask for it until it is valid."""
        self.say(f"\n{SECTION_TITLES[key]}:")
        self.say(f"  e.g. {EXAMPLES[key]}")
        return self.ask_until_valid("> ", check)

    # ----- checks for single sections -----

    @staticmethod
    def check_select_syntax(text):
        """Check S on its own: every item must be a valid expression (names are checked later)."""
        items = split_list(text)
        if not items:
            raise PhiError("SELECT ATTRIBUTE(S) is empty. List at least one attribute or aggregate.")
        for item in items:
            if item != ALL_COLUMNS:  # * is checked once n and V are known
                parse_expression(item)

    @staticmethod
    def check_predicate(text, var, n, group_attrs):
        """Check the predicate of grouping variable `var`; NONE or empty means no predicate."""
        if is_empty(text):
            return None
        expression = parse_expression(text, n)
        if variables_in(expression) != {var}:
            raise PhiError(f"The predicate of grouping variable {var} must use {var}.column "
                           f"(like {var}.state='NY') and no other variable's columns.")
        translate_condition(expression, ExprContext("predicate", group_attrs, var))
        return expression

    # ----- choosing the input format -----

    def choose_format(self):
        """Ask whether the user will type an ESQL query (1) or the Phi operands (2)."""
        self.say("How do you want to enter the query?")
        self.say("  1. Type a query (ESQL), e.g. select cust, sum(x.quant) from sales "
                 "group by cust; x such that x.state = 'NY'")
        self.say("  2. Enter the Phi operands one section at a time (S, n, V, F-VECT, σ, G)")

        def check_choice(answer):
            """Accept 1/2 (or the words query/phi)."""
            choice = {"1": 1, "query": 1, "esql": 1, "2": 2, "phi": 2}.get(answer.lower())
            if choice is None:
                raise PhiError("Please type 1 or 2.")
            return choice

        _, choice = self.ask_until_valid("> ", check_choice)
        return choice

    # ----- typing an ESQL query -----

    def read_query_lines(self):
        """Read the lines of one query, until an empty line or a line ending with ';'."""
        lines = []
        while True:
            line = self.ask("  " if lines else "> ")
            if not line and lines:
                break
            if line:
                lines.append(line)
            if line.endswith(";"):
                break
        return "\n".join(lines)

    def read_esql(self):
        """Ask for an ESQL query until it is valid; return (EsqlResult, query text)."""
        self.say("\nType the query. End it with ';' or an empty line.")
        self.say("  e.g. select cust, sum(x.quant), sum(y.quant) from sales")
        self.say("       group by cust; x, y such that x.state = 'NY', y.state = 'NJ'")
        while True:
            text = self.read_query_lines()
            try:
                return parse_esql(text), text
            except PhiError as error:
                self.say(f"  Error: {error}")
                self.say("  Please type the whole query again.")

    # ----- entering the Phi operands -----

    def read_sections(self):
        """Ask for every section in the spec order and return {section key: text}."""
        self.say("Enter the operands of the Phi operator. Type NONE for an empty section.")
        sections = {}

        sections["S"], _ = self.ask_section("S", self.check_select_syntax)
        sections["n"], n = self.ask_section("n", parse_n)
        sections["V"], group_attrs = self.ask_section("V", lambda text: parse_group_attrs(text, []))

        # S can only be fully checked now that n and V are known.
        while True:
            try:
                parse_select(sections["S"], n, group_attrs)
                break
            except PhiError as error:
                self.say(f"  Error: {error}")
                self.say("  Please enter SELECT ATTRIBUTE(S) again.")
                sections["S"], _ = self.ask_section("S", self.check_select_syntax)

        sections["F"], _ = self.ask_section("F", lambda text: parse_f_vect(text, n))

        # One predicate per grouping variable.
        predicates = []
        if n > 0:
            self.say(f"\n{SECTION_TITLES['SIGMA']}:")
            self.say("  One predicate per grouping variable, e.g. 1.state='NY' "
                     "(or NONE for every row of the group)")
        for var in range(1, n + 1):
            text, _ = self.ask_until_valid(
                f"  variable {var}> ",
                lambda answer, var=var: self.check_predicate(answer, var, n, group_attrs))
            if not is_empty(text):
                predicates.append(text)
        sections["SIGMA"] = "\n".join(predicates)

        sections["G"], _ = self.ask_section(
            "G", lambda text: parse_condition(text, n, group_attrs, "having", SECTION_TITLES["G"]))
        sections["WHERE"], _ = self.ask_section(
            "WHERE", lambda text: parse_condition(text, n, group_attrs, "where", "WHERE"))
        return sections


# ---------------------------------------------------------------------------
# 2. Entry points
# ---------------------------------------------------------------------------

def format_query_text(sections):
    """Write the sections in the spec's file format, so they can be saved and read back later."""
    lines = []
    for key in SECTION_ORDER:
        lines.append(f"{SECTION_TITLES[key]}:")
        content = sections.get(key, "")
        lines.append(content if not is_empty(content) else "NONE")
    return "\n".join(lines) + "\n"


def read_query_interactively(ask=input, say=print):
    """Run the whole dialog. Raises InputCancelled if the user quits.

    Returns (PhiQuery, file text, EsqlResult or None): the file text is what
    to write if the user saves the query (the query itself, or the Phi
    sections in the spec format); the EsqlResult is None for Phi input.
    """
    reader = InteractiveReader(ask, say)
    if reader.choose_format() == 1:
        result, text = reader.read_esql()
        return result.query, text.rstrip().rstrip(";") + ";\n", result
    sections = reader.read_sections()
    return build_query(sections), format_query_text(sections), None
