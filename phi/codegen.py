"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/codegen.py
Purpose: Write the Python program that evaluates one MF/EMF query with the
         mf-structure scan algorithm (Algorithm 3.1 of the EMF paper).

The generated program:
  - reads DB settings from .env and runs only SELECT * FROM sales;
  - scan 0 applies WHERE, creates one mf-structure entry per group and
    computes the whole-group (F0) aggregates;
  - then runs one scan per level of the scan plan to compute the
    aggregates of the grouping variables;
  - applies HAVING, projects onto S and prints a table.

Map of this file:
    1. Fixed code           AGGREGATE_HELPERS, CONNECT_AND_PRINT: copied as text
                            into every generated program
    2. CodeWriter           collects the program's lines and handles indentation
    3. Aggregate code       the fields and update lines of one aggregate
                            (avg is kept as a running sum and count)
    4. ProgramGenerator     one write_...() method per part of the program:
                              write_header            docstring, operands, scan plan, imports
                              write_fixed_helpers     Part 1  helper functions
                              write_scan_rows         Part 2  SELECT * FROM sales + WHERE
                              write_group_functions   Part 3  group_key(), new_entry()
                              write_scan_0            Part 4  groups and F0 aggregates
                              write_scan              Part 5  one scan_N() per level
                              write_having            Part 6  apply_having()
                              write_project           Part 7  project()
                              write_main              Part 8  run_query(), main()
                            A plain select (no grouping) has only four parts:
                              helpers, scan_rows(), write_select_rows (Part 3,
                              select_rows()) and run_query(), main() (Part 4)
    5. generate_program()   entry point: builds the text and checks it compiles
"""

from contextlib import contextmanager

from phi.analyzer import LOOKUP_EMF, LOOKUP_MF
from phi.errors import PhiError
from phi.translator import RUNTIME_HELPERS, ExprContext, translate, translate_condition

# Source name used when the query was typed in and not saved to a file.
INTERACTIVE_SOURCE = "interactive input"

# ---------------------------------------------------------------------------
# 1. Fixed code copied into every generated program
# ---------------------------------------------------------------------------

# Helper functions for updating aggregates, copied into every generated program.
# They ignore NULL values like SQL aggregates do.
AGGREGATE_HELPERS = '''
def add_value(total, value):
    """Update a running sum: NULL values are skipped, and the first value starts the sum."""
    if value is None:
        return total
    return value if total is None else total + value


def count_value(count, value):
    """Update a running count: count only non-NULL values, like SQL count(column)."""
    return count if value is None else count + 1


def larger(current, value):
    """Update a running max: keep the larger of the two, skipping NULL."""
    if value is None:
        return current
    return value if current is None or value > current else current


def smaller(current, value):
    """Update a running min: keep the smaller of the two, skipping NULL."""
    if value is None:
        return current
    return value if current is None or value < current else current


def average(total, count):
    """Return total / count, or NULL (None) if no values were counted."""
    return None if count == 0 else total / count
'''

# Fixed functions for connecting and printing.
CONNECT_AND_PRINT = '''
def connect():
    """Open a connection to PostgreSQL using the DB_* settings in the .env file.

    .env is searched for upward from this program's folder and from the
    current folder, so the program works wherever it is saved or run from.
    """
    load_dotenv()
    load_dotenv(find_dotenv(usecwd=True))
    return psycopg2.connect(dbname=os.getenv("DB_NAME"),
                            user=os.getenv("DB_USER"),
                            password=os.getenv("DB_PASSWORD"),
                            host=os.getenv("DB_HOST", "localhost"),
                            port=os.getenv("DB_PORT", "5432"))


def sort_key(value):
    """Sort key that puts NULL (None) values last instead of failing to compare them."""
    return (value is None, value)


def print_output(rows):
    """Print the result table: text left-aligned, numbers right-aligned, NULL shown as NULL."""
    print(tabulate(rows, headers=OUTPUT_HEADERS, tablefmt="psql", colalign=OUTPUT_ALIGN,
                   stralign="left", numalign="right", floatfmt=".4f", missingval="NULL"))
    print(f"({len(rows)} rows)")
'''


# ---------------------------------------------------------------------------
# 2. CodeWriter
# ---------------------------------------------------------------------------

class CodeWriter:
    """Collects lines of generated code and keeps track of indentation."""

    INDENT = "    "

    def __init__(self):
        """Start with no lines at indentation level 0."""
        self.lines = []
        self.level = 0

    def line(self, text=""):
        """Add one line at the current indentation (blank lines stay empty)."""
        self.lines.append(self.INDENT * self.level + text if text else "")

    def comment(self, text=""):
        """Add a # comment line at the current indentation (just "#" if `text` is empty)."""
        self.line(f"# {text}" if text else "#")

    def banner(self, title):
        """Add a boxed title that starts a new part of the program."""
        rule = "# " + "=" * 75
        self.line()
        self.line(rule)
        self.line(f"# {title}")
        self.line(rule)

    def raw(self, block):
        """Add a block of fixed code (already indented) as is."""
        for text in block.strip("\n").splitlines():
            self.lines.append(self.INDENT * self.level + text if text else "")

    def docstring(self, text):
        """Add a one-line docstring."""
        self.line(f'"""{text}"""')

    @contextmanager
    def block(self, header):
        """Write `header` (e.g. 'for row in rows:') and indent everything written inside the with."""
        self.line(header)
        self.level += 1
        try:
            yield
        finally:
            self.level -= 1

    def text(self):
        """Return the whole program as one string."""
        return "\n".join(self.lines) + "\n"


# ---------------------------------------------------------------------------
# 3. Code for one aggregate
# ---------------------------------------------------------------------------

def one_line(text):
    """Squash user text onto one line so it is safe inside a # comment."""
    return " ".join(str(text).split())


def avg_parts(aggregate):
    """Hidden field names that hold the running sum and count of an avg aggregate."""
    return f"{aggregate.key}__sum", f"{aggregate.key}__count"


def empty_fields(aggregate):
    """Return [(field name, initial value code, comment)] for one aggregate in a new entry."""
    if aggregate.func == "avg":
        sum_field, count_field = avg_parts(aggregate)
        return [(aggregate.key, "None", "avg = sum / count, set after its scan"),
                (sum_field, "None", f"running sum for {aggregate.key}"),
                (count_field, "0", f"running count for {aggregate.key}")]
    if aggregate.func == "count":
        return [(aggregate.key, "0", "")]
    return [(aggregate.key, "None", "NULL until a row is found")]


def update_lines(aggregate):
    """Return the lines that add the current row to one aggregate of `entry`."""
    value = f"row['{aggregate.column}']"
    key = aggregate.key
    if aggregate.func == "sum":
        return [f"entry['{key}'] = add_value(entry['{key}'], {value})"]
    if aggregate.func == "count":
        return [f"entry['{key}'] = count_value(entry['{key}'], {value})"]
    if aggregate.func == "max":
        return [f"entry['{key}'] = larger(entry['{key}'], {value})"]
    if aggregate.func == "min":
        return [f"entry['{key}'] = smaller(entry['{key}'], {value})"]
    sum_field, count_field = avg_parts(aggregate)
    return [f"entry['{sum_field}'] = add_value(entry['{sum_field}'], {value})",
            f"entry['{count_field}'] = count_value(entry['{count_field}'], {value})"]


# ---------------------------------------------------------------------------
# 4. ProgramGenerator: writes the program part by part
# ---------------------------------------------------------------------------

class ProgramGenerator:
    """Builds the text of the generated program for one query and its scan plan.

    generate() calls the write_...() methods in the order the parts appear
    in the program; each method writes one part.
    """

    def __init__(self, query, plan, source_name):
        """Keep the parsed query, its scan plan and the input file name (for comments)."""
        self.query = query
        self.plan = plan
        self.source_name = source_name
        self.writer = CodeWriter()

    # ----- small helpers -----

    def aggregates_of(self, var):
        """Aggregates of one grouping variable (0 = the whole group)."""
        return [aggregate for aggregate in self.query.aggregates if aggregate.var == var]

    def predicate_code(self, var):
        """Python condition for grouping variable `var`, or None if it has no predicate."""
        predicate = self.query.predicates.get(var)
        if predicate is None:
            return None
        return translate_condition(predicate, ExprContext("predicate", self.query.group_attrs, var))

    def predicate_text(self, var):
        """The predicate of `var` as the user typed it, for comments."""
        predicate = self.query.predicates.get(var)
        return one_line(predicate.text) if predicate else "no predicate: every row of the group"

    def select_context(self):
        """Context of the S items: a plain select reads `row`, a grouping query reads `entry`."""
        return ExprContext("row" if self.query.plain else "select", self.query.group_attrs)

    def column_alignment(self):
        """Return 'right' for each number column of S and 'left' for text and date columns."""
        context = self.select_context()
        return ["right" if translate(item.expression, context).type == "num" else "left"
                for item in self.query.select]

    def write_updates(self, aggregates):
        """Write the update lines for a list of aggregates of `entry` from `row`."""
        for aggregate in aggregates:
            for text in update_lines(aggregate):
                self.writer.line(text)

    def write_finish_averages(self, var, entries_name="mf_structure.values()"):
        """After a scan, compute avg = sum / count for the avg aggregates of `var`."""
        averages = [a for a in self.aggregates_of(var) if a.func == "avg"]
        if not averages:
            return
        w = self.writer
        w.line()
        w.comment(f"Turn the running sums and counts of variable {var} into averages.")
        with w.block(f"for entry in {entries_name}:"):
            for aggregate in averages:
                sum_field, count_field = avg_parts(aggregate)
                w.line(f"entry['{aggregate.key}'] = average(entry['{sum_field}'], "
                       f"entry['{count_field}'])")

    # ----- sections of the program -----

    def write_header(self):
        """Program header: who wrote the engine, what the query is, and the scan plan."""
        w = self.writer
        query = self.query
        w.line('"""')
        w.line("CS 562 Project: MF/EMF Query Processing Engine")
        w.line("Authors: Samarth Venkatesh Murthy (CWID: 20038506)")
        where_from = ("the query typed in interactively" if self.source_name == INTERACTIVE_SOURCE
                      else f"the query in {self.source_name}")
        if query.plain:
            w.line(f"Purpose: Evaluate {where_from}, a plain select")
            w.line("         (no grouping), with one scan of sales. Only SELECT * FROM sales")
            w.line("         is sent to PostgreSQL; WHERE and the projection happen in Python.")
        else:
            w.line(f"Purpose: Evaluate {where_from} with the mf-structure")
            w.line("         scan algorithm. Only SELECT * FROM sales is sent to PostgreSQL;")
            w.line("         all filtering and aggregation happens in Python.")
        w.line()
        w.line("THIS FILE WAS GENERATED BY generator.py. DO NOT EDIT IT BY HAND.")
        w.line('"""')
        w.line()
        w.comment("Phi operands of the query:")
        w.comment(f"  S (select)          : {one_line(', '.join(item.text for item in query.select))}")
        w.comment(f"  n (grouping vars)   : {query.n}")
        no_groups = "(none: plain select, no grouping)" if query.plain else "(none: one group)"
        w.comment(f"  V (grouping attrs)  : {', '.join(query.group_attrs) or no_groups}")
        w.comment(f"  F (aggregates)      : {', '.join(a.key for a in query.aggregates) or '(none)'}")
        for var in range(1, query.n + 1):
            w.comment(f"  sigma {var:<14}: {self.predicate_text(var)}")
        w.comment(f"  G (having)          : {one_line(query.having.text) if query.having else 'NONE'}")
        w.comment(f"  WHERE               : {one_line(query.where.text) if query.where else 'NONE'}")
        w.comment()
        if query.plain:
            self.write_plain_overview()
        else:
            self.write_grouping_overview()
        w.line()
        w.line("import datetime")
        w.line("import os")
        w.line("import sys")
        w.line()
        w.line("import psycopg2")
        w.line("import psycopg2.extras")
        w.line("from dotenv import find_dotenv, load_dotenv")
        w.line("from tabulate import tabulate")
        w.line()
        w.comment("Column headers of the output, in the order of S.")
        w.line(f"OUTPUT_HEADERS = {[item.text for item in query.select]!r}")
        w.comment("Alignment of each column: numbers right, text and dates left. It is set")
        w.comment("from the column types so a column that is all NULL still lines up right.")
        w.line(f"OUTPUT_ALIGN = {self.column_alignment()!r}")
        w.line()

    def write_plain_overview(self):
        """Header comments of a plain select: its one scan and its four parts."""
        w = self.writer
        w.comment("Scan plan:")
        w.comment("  one scan: apply WHERE and output the S columns of every row that passes")
        w.comment("  (no grouping, so there is no mf-structure)")
        w.comment()
        w.comment("How this program works (run_query() in Part 4 runs the steps in order):")
        w.comment("  Part 1  helper functions: NULL-safe logic, DB, printing")
        w.comment("  Part 2  scan_rows()     the only SQL query, SELECT * FROM sales, plus WHERE")
        w.comment("  Part 3  select_rows()   build one output row per sales row, in the order of S")
        w.comment("  Part 4  run_query(), main()   run everything and print the table")

    def write_grouping_overview(self):
        """Header comments of a grouping (MF/EMF) query: the scan plan and the eight parts."""
        w = self.writer
        w.comment("Scan plan:")
        for text in self.plan.describe():
            w.comment(f"  {text}")
        w.comment()
        w.comment("How this program works (run_query() in Part 8 runs the steps in order):")
        w.comment("  Part 1  helper functions: NULL-safe logic, aggregate updates, DB, printing")
        w.comment("  Part 2  scan_rows()     the only SQL query, SELECT * FROM sales, plus WHERE")
        w.comment("  Part 3  group_key(), new_entry()   the key and the fields of the mf-structure")
        w.comment("  Part 4  scan_0()        create one entry per group, compute F0 aggregates")
        scans = len(self.plan.levels)
        if scans:
            names = ", ".join(f"scan_{number}()" for number in range(1, scans + 1))
            w.comment(f"  Part 5  {names}   compute the aggregates of the grouping variables")
        else:
            w.comment("  Part 5  (no scans needed: there are no grouping variable aggregates)")
        w.comment("  Part 6  apply_having()  keep the groups that satisfy HAVING")
        w.comment("  Part 7  project()       build the output rows in the order of S")
        w.comment("  Part 8  run_query(), main()   run everything and print the table")

    def write_fixed_helpers(self):
        """Part 1: copy the fixed helper functions into the program."""
        w = self.writer
        w.banner("Part 1a. Helpers for NULL-safe conditions (SQL three-valued logic)")
        w.line()
        w.raw(RUNTIME_HELPERS)
        w.line()
        if not self.query.plain:  # a plain select computes no aggregates
            w.banner("Part 1b. Helpers for updating aggregates (NULL values are skipped)")
            w.line()
            w.raw(AGGREGATE_HELPERS)
            w.line()
        w.banner(f"Part 1{'b' if self.query.plain else 'c'}. Database connection and output")
        w.line()
        w.raw(CONNECT_AND_PRINT)
        w.line()

    def write_scan_rows(self):
        """Part 2: scan_rows(), the only database access, plus the WHERE filter."""
        w = self.writer
        w.banner("Part 2. Reading the rows of sales (the only SQL query) and applying WHERE")
        w.line()
        with w.block("def scan_rows(connection):"):
            w.docstring("Read every row of sales with a cursor and yield the rows that pass WHERE.")
            with w.block("with connection.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:"):
                w.line('cursor.execute("SELECT * FROM sales")  # the only SQL the program runs')
                with w.block("for row in cursor:"):
                    if self.query.where:
                        where_code = translate_condition(
                            self.query.where, ExprContext("where", self.query.group_attrs))
                        w.comment(f"WHERE {one_line(self.query.where.text)}")
                        with w.block(f"if {where_code}:"):
                            w.line("yield row")
                    else:
                        w.line("yield row  # no WHERE: every row is used")
        w.line()

    def write_group_functions(self):
        """Part 3: group_key() and new_entry(), the shape of the mf-structure."""
        w = self.writer
        attrs = self.query.group_attrs
        w.banner("Part 3. The mf-structure: a dict from group key to entry (a dict of fields)")
        w.line()
        with w.block("def group_key(row):"):
            w.docstring("Return the values of the grouping attributes of a row; this is the mf-structure key.")
            # A tuple of the grouping attribute values; ("Bloom",) needs its trailing comma.
            key_items = "".join(f"row['{attr}'], " for attr in attrs)
            w.line(f"return ({key_items.rstrip(', ')}{',' if len(attrs) == 1 else ''})")
        w.line()
        w.line()
        with w.block("def new_entry(row):"):
            w.docstring("Create the mf-structure entry for the group of `row`, with every aggregate empty.")
            with w.block("return {"):
                if attrs:
                    w.comment("grouping attributes (V)")
                for attr in attrs:
                    w.line(f"'{attr}': row['{attr}'],")
                for var in range(0, self.query.n + 1):
                    aggregates = self.aggregates_of(var)
                    if not aggregates:
                        continue
                    if var == 0:
                        w.comment("whole-group aggregates (F0)")
                    else:
                        w.comment(f"aggregates of grouping variable {var} ({self.predicate_text(var)})")
                    for aggregate in aggregates:
                        for field_name, initial, note in empty_fields(aggregate):
                            suffix = f"  # {note}" if note else ""
                            w.line(f"'{field_name}': {initial},{suffix}")
            w.line("}")
        w.line()

    def write_scan_0(self):
        """Part 4: scan_0(), build the groups and compute F0 aggregates."""
        w = self.writer
        w.banner("Part 4. Scan 0: find the groups")
        w.line()
        with w.block("def scan_0(connection):"):
            w.docstring("Scan 0: create one entry per group and compute the whole-group (F0) aggregates.")
            w.line("mf_structure = {}  # group key -> entry")
            with w.block("for row in scan_rows(connection):"):
                w.line("key = group_key(row)")
                with w.block("if key not in mf_structure:"):
                    w.line("mf_structure[key] = new_entry(row)  # first row of a new group")
                f0 = self.aggregates_of(0)
                if f0:
                    w.line("entry = mf_structure[key]")
                    w.comment("update the whole-group aggregates")
                    self.write_updates(f0)
            self.write_finish_averages(0)
            w.line("return mf_structure")
        w.line()

    def write_variable_update(self, var):
        """Write, inside a scan loop over rows, the update of grouping variable `var`."""
        w = self.writer
        aggregates = self.aggregates_of(var)
        condition = self.predicate_code(var)

        if self.plan.lookup[var] == LOOKUP_MF:
            # MF: the row can only belong to its own group, found with one dictionary lookup.
            w.comment(f"grouping variable {var} (MF): {self.predicate_text(var)}")
            with w.block("if entry is not None:" if condition is None
                         else f"if entry is not None and {condition}:"):
                self.write_updates(aggregates)
        else:
            # EMF: the row may count for any group, so test the predicate against every entry.
            w.comment(f"grouping variable {var} (EMF): {self.predicate_text(var)}")
            w.comment("the row may belong to any group, so check every entry")
            with w.block("for entry in mf_structure.values():"):
                with w.block(f"if {condition}:"):
                    self.write_updates(aggregates)

    def write_scan(self, number, variables):
        """scan_N(): one pass over sales computing the aggregates of `variables`.

        MF variables are written first and share one lookup of the row's own
        group; each EMF variable then loops over all entries. Writing them in
        this order keeps the EMF loops from changing `entry` under the MF code.
        """
        w = self.writer
        names = ", ".join(str(var) for var in variables)
        mf_vars = [var for var in variables if self.plan.lookup[var] == LOOKUP_MF]
        emf_vars = [var for var in variables if self.plan.lookup[var] == LOOKUP_EMF]
        variable_words = f"grouping variable{'s' if len(variables) > 1 else ''} {names}"
        w.banner(f"Part 5. Scan {number}: aggregates of {variable_words}")
        w.line()
        with w.block(f"def scan_{number}(connection, mf_structure):"):
            w.docstring(f"Scan {number}: compute the aggregates of {variable_words}.")
            with w.block("for row in scan_rows(connection):"):
                if mf_vars:
                    w.comment("the row's own group (used by the MF variables)")
                    w.line("entry = mf_structure.get(group_key(row))")
                for var in mf_vars + emf_vars:
                    self.write_variable_update(var)
            for var in variables:
                self.write_finish_averages(var)
        w.line()

    def write_having(self):
        """Part 6: apply_having(), keep the groups that satisfy G."""
        w = self.writer
        w.banner("Part 6. HAVING")
        w.line()
        with w.block("def apply_having(mf_structure):"):
            w.docstring("Return the entries that satisfy HAVING (unknown counts as false).")
            if self.query.having is None:
                w.line("return list(mf_structure.values())  # no HAVING: keep every group")
            else:
                having_code = translate_condition(self.query.having,
                                                  ExprContext("having", self.query.group_attrs))
                w.comment(f"HAVING {one_line(self.query.having.text)}")
                w.line("return [entry for entry in mf_structure.values()")
                w.line(f"        if {having_code}]")
        w.line()

    def write_project(self):
        """Part 7: project(), turn entries into output rows in the order of S."""
        w = self.writer
        w.banner("Part 7. Projection onto S")
        w.line()
        with w.block("def project(entries):"):
            w.docstring("Build one output row per entry with the values of S, sorted by the grouping attributes.")
            attrs = self.query.group_attrs
            if attrs:
                key_items = ", ".join(f"sort_key(entry['{attr}'])" for attr in attrs)
                w.line(f"entries = sorted(entries, key=lambda entry: ({key_items},))")
            w.line("rows = []")
            with w.block("for entry in entries:"):
                with w.block("rows.append(["):
                    for item in self.query.select:
                        code = translate(item.expression, self.select_context()).code
                        w.line(f"{code},  # {one_line(item.text)}")
                w.line("])")
            w.line("return rows")
        w.line()

    def write_select_rows(self):
        """Part 3 of a plain select: select_rows(), one output row per sales row that passes WHERE."""
        w = self.writer
        w.banner("Part 3. Projection onto S (plain select: one output row per sales row)")
        w.line()
        with w.block("def select_rows(connection):"):
            w.docstring("Build one output row with the values of S for every row that passes WHERE.")
            w.line("rows = []")
            with w.block("for row in scan_rows(connection):"):
                with w.block("rows.append(["):
                    for item in self.query.select:
                        code = translate(item.expression, self.select_context()).code
                        w.line(f"{code},  # {one_line(item.text)}")
                w.line("])")
            w.line("return rows")
        w.line()

    def write_main(self):
        """Last part: run_query() and main(), run all scans in order and print the result."""
        w = self.writer
        w.banner(f"Part {4 if self.query.plain else 8}. Running the query")
        w.line()
        with w.block("def run_query():"):
            w.docstring("Run the whole query and return the output rows (used by main and by compare.py).")
            w.line("connection = connect()")
            with w.block("try:"):
                if self.query.plain:
                    w.line("return select_rows(connection)")
                else:
                    w.line("mf_structure = scan_0(connection)")
                    for number, variables in enumerate(self.plan.levels, start=1):
                        w.line(f"scan_{number}(connection, mf_structure)")
                    w.line("return project(apply_having(mf_structure))")
            with w.block("finally:"):
                w.line("connection.close()")
        w.line()
        w.line()
        with w.block("def main():"):
            w.docstring("Print the query result, or a short error message if the database cannot be used.")
            with w.block("try:"):
                w.line("rows = run_query()")
            with w.block("except psycopg2.Error as error:"):
                w.line('print(f"Database error: {error}".strip(), file=sys.stderr)')
                w.line("sys.exit(1)")
            w.line("print_output(rows)")
        w.line()
        w.line()
        with w.block('if __name__ == "__main__":'):
            w.line("main()")

    def generate(self):
        """Build and return the whole program text."""
        self.write_header()
        self.write_fixed_helpers()
        self.write_scan_rows()
        if self.query.plain:
            self.write_select_rows()
            self.write_main()
            return self.writer.text()
        self.write_group_functions()
        self.write_scan_0()
        for number, variables in enumerate(self.plan.levels, start=1):
            self.write_scan(number, variables)
        self.write_having()
        self.write_project()
        self.write_main()
        return self.writer.text()


# ---------------------------------------------------------------------------
# 5. Entry point
# ---------------------------------------------------------------------------

def generate_program(query, plan, source_name=INTERACTIVE_SOURCE):
    """Return the source code of the program that evaluates `query` with `plan`.

    The code is compiled once here so a bug in the generator is caught
    before the program is saved or run.
    """
    program = ProgramGenerator(query, plan, source_name).generate()
    try:
        compile(program, "<generated program>", "exec")
    except SyntaxError as exc:
        raise PhiError(f"Internal error: the generated program does not compile ({exc}).") from None
    return program
