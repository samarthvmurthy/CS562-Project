"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: compare.py
Purpose: Show that a generated program gives the same answer as standard SQL.
         For each query it generates the program from queries/qN.txt, runs
         it, runs queries/qN.sql in PostgreSQL, and compares the two results
         after sorting the rows and rounding numbers to 4 decimal places.

Usage:
    python compare.py q3              compare one query
    python compare.py q3 q5 q6        compare several
    python compare.py queries/esql/q3_esql.txt
                                      compare the ESQL version of q3 with q3.sql
    python compare.py --all           compare every query, in both formats
    python compare.py q3 --show       also print both result tables

Map of this file:
    1. Finding queries     query_paths(), all_query_names(), all_esql_paths()
    2. Normalizing         normalize_value(), normalize_rows(): round numbers, sort rows
    3. Comparing           run_generated_program(), compare_query()
    4. main                command line, one MATCH / DIFFERENT line per query
"""

import argparse
import decimal
import glob
import importlib.util
import os
import re
import sys

import psycopg2
from tabulate import tabulate

from generator import default_output_path, generate
from phi.errors import PhiError
from phi.esql import parse_any_file
from sql import run_sql_file

# ---------------------------------------------------------------------------
# 1. Finding the query files
# ---------------------------------------------------------------------------

# Folder that holds the qN.txt / qN.sql pairs.
QUERY_DIR = "queries"

# Folder with the same queries written as ESQL (qN_esql.txt); they are
# compared with the matching queries/qN.sql.
ESQL_DIR = os.path.join(QUERY_DIR, "esql")
ESQL_SUFFIX = "_esql"


def query_paths(name):
    """Return the (query file, SQL file) paths for a query name or file.

    'q3' or 'queries/q3.txt' -> (queries/q3.txt, queries/q3.sql)
    'queries/esql/q3_esql.txt' -> (that file, queries/q3.sql)
    """
    base = os.path.splitext(os.path.basename(name))[0]
    if os.path.isfile(name) and name.endswith(".txt"):
        sql_base = base[:-len(ESQL_SUFFIX)] if base.endswith(ESQL_SUFFIX) else base
        return name, os.path.join(QUERY_DIR, f"{sql_base}.sql")
    return os.path.join(QUERY_DIR, f"{base}.txt"), os.path.join(QUERY_DIR, f"{base}.sql")


def natural_key(text):
    """Sort key that puts q10 after q9."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def all_query_names():
    """Return the names (q1, q2, ...) of all queries that have both a .txt and a .sql file."""
    names = []
    for path in glob.glob(os.path.join(QUERY_DIR, "*.txt")):
        name = os.path.splitext(os.path.basename(path))[0]
        if os.path.exists(os.path.join(QUERY_DIR, f"{name}.sql")):
            names.append(name)
    return sorted(names, key=natural_key)


def all_esql_paths():
    """Return the ESQL query files (queries/esql/qN_esql.txt) that have a matching qN.sql."""
    paths = [path for path in glob.glob(os.path.join(ESQL_DIR, f"*{ESQL_SUFFIX}.txt"))
             if os.path.exists(query_paths(path)[1])]
    return sorted(paths, key=natural_key)


# ---------------------------------------------------------------------------
# 2. Normalizing results so equal answers compare equal
# ---------------------------------------------------------------------------

# Numbers are rounded to this many decimal places before comparing,
# so 460.65 (Python float) and 460.6500000000 (PostgreSQL numeric) match.
DECIMAL_PLACES = 4


def normalize_value(value):
    """Make equal values look equal: numbers become floats rounded to DECIMAL_PLACES."""
    if isinstance(value, bool):  # bool is a kind of int in Python; keep it as is
        return value
    if isinstance(value, (int, float, decimal.Decimal)):
        return round(float(value), DECIMAL_PLACES)
    return value


def normalize_rows(rows):
    """Normalize every value and sort the rows (NULLs sort last), so row order does not matter."""
    normalized = [[normalize_value(value) for value in row] for row in rows]
    return sorted(normalized, key=lambda row: [(value is None, value) for value in row])


# ---------------------------------------------------------------------------
# 3. Running both sides and comparing
# ---------------------------------------------------------------------------

def run_generated_program(program_path):
    """Load a generated program as a module; return its OUTPUT_HEADERS and the rows of run_query().

    Importing does not print anything: main() only runs under __main__.
    """
    module_name = "generated_" + os.path.splitext(os.path.basename(program_path))[0]
    spec = importlib.util.spec_from_file_location(module_name, program_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.OUTPUT_HEADERS, module.run_query()


def compare_query(name, show=False):
    """Generate, run and compare one query. Returns (matches: bool, report text)."""
    phi_path, sql_path = query_paths(name)
    query, _ = parse_any_file(phi_path)  # Phi operands or an ESQL query
    program_path = generate(query, phi_path, default_output_path(phi_path))

    generated_headers, generated_rows = run_generated_program(program_path)
    sql_headers, sql_rows = run_sql_file(sql_path)
    mine = normalize_rows(generated_rows)
    theirs = normalize_rows(sql_rows)

    lines = []
    if show:
        lines.append(f"Generated program ({program_path}):")
        lines.append(tabulate(generated_rows, headers=generated_headers, tablefmt="psql",
                              floatfmt=".4f", missingval="NULL"))
        lines.append(f"SQL ({sql_path}):")
        lines.append(tabulate(sql_rows, headers=sql_headers, tablefmt="psql",
                              floatfmt=".4f", missingval="NULL"))

    if len(generated_headers) != len(sql_headers):
        lines.append(f"{name}: DIFFERENT - the generated program has {len(generated_headers)} "
                     f"columns but the SQL has {len(sql_headers)}")
        return False, "\n".join(lines)
    if mine == theirs:
        lines.append(f"{name}: MATCH ({len(mine)} rows)")
        return True, "\n".join(lines)

    # Show which rows are only on one side.
    only_mine = [row for row in mine if row not in theirs]
    only_theirs = [row for row in theirs if row not in mine]
    lines.append(f"{name}: DIFFERENT - generated {len(mine)} rows, SQL {len(theirs)} rows")
    for row in only_mine[:10]:
        lines.append(f"  only in generated: {row}")
    for row in only_theirs[:10]:
        lines.append(f"  only in SQL:       {row}")
    return False, "\n".join(lines)


# ---------------------------------------------------------------------------
# 4. main
# ---------------------------------------------------------------------------

def read_arguments(argv):
    """Read the command line options."""
    parser = argparse.ArgumentParser(description="Compare generated programs with standard SQL.")
    parser.add_argument("queries", nargs="*", help="query names such as q3 (or file paths)")
    parser.add_argument("--all", action="store_true",
                        help="compare every query in queries/ and queries/esql/")
    parser.add_argument("--show", action="store_true", help="also print both result tables")
    return parser.parse_args(argv)


def main(argv=None):
    """Compare the requested queries and print one line per query. Returns the exit code."""
    args = read_arguments(argv)
    names = all_query_names() + all_esql_paths() if args.all else args.queries
    if not names:
        print("Give query names (e.g. q3) or --all.", file=sys.stderr)
        return 2

    all_match = True
    for name in names:
        try:
            matches, report = compare_query(name, args.show)
        except (PhiError, OSError, psycopg2.Error) as error:
            matches, report = False, f"{name}: ERROR - {error}".strip()
        all_match = all_match and matches
        print(report)
    print("All queries match." if all_match else "Some queries do NOT match.")
    return 0 if all_match else 1


if __name__ == "__main__":
    sys.exit(main())
