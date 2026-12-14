"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: generator.py
Purpose: Entry point of the query processing engine. Reads a query, either
         as an ESQL query (select ... group by ...; x, y such that ...) or as
         the six operands of the Phi operator, from a file or interactively.
         It then generates a standalone Python program that evaluates the
         MF/EMF query with the mf-structure scan algorithm, saves it, and can
         run it right away. The input format is detected automatically.

Usage:
    python generator.py queries/q1.txt            generate output/q1_generated.py
    python generator.py queries/q1.txt --run      generate it and run it
    python generator.py queries/q1.txt --out my.py
    python generator.py                           interactive input

Map of this file (what happens, in order, when you run it):
    1. Command line     read_arguments()        input file, --run, --out
    2. Reading a query  read_query()            from a file, or the interactive dialog
                        save_query_file()       offer to save typed input as a file
                        show_derived_operands() print the Phi operands of an ESQL query
    3. Generating       generate()              analyze -> write the program -> save it
    4. Running          run_program()           run the saved program in a new process
    5. main()           ties 1-4 together and turns errors into exit codes

Where the real work is done (the phi/ package):
    phi/esql.py, phi/parser.py   read and check the query       -> PhiQuery
    phi/analyzer.py              MF/EMF lookup and scan order   -> ScanPlan
    phi/codegen.py               write the Python program       -> program text
"""

import argparse
import os
import subprocess
import sys

from phi.analyzer import analyze, classify
from phi.codegen import INTERACTIVE_SOURCE, generate_program
from phi.errors import PhiError
from phi.esql import parse_any_file
from phi.interactive import InputCancelled, format_query_text, read_query_interactively

# Folder where generated programs are saved by default.
OUTPUT_DIR = "output"

# Exit codes of main().
EXIT_OK = 0
EXIT_CANCELLED = 1     # the user ended interactive input
EXIT_BAD_INPUT = 2     # the query has a mistake (PhiError)


# ---------------------------------------------------------------------------
# 1. Command line
# ---------------------------------------------------------------------------

def read_arguments(argv):
    """Read the command line options."""
    parser = argparse.ArgumentParser(description="Generate a Python program for an MF/EMF query.")
    parser.add_argument("input", nargs="?",
                        help="query file, ESQL or Phi format (leave out for interactive input)")
    parser.add_argument("--run", action="store_true", help="run the generated program right away")
    parser.add_argument("--out", help="where to save the generated program "
                                      "(default: output/<input name>_generated.py)")
    return parser.parse_args(argv)


def ask_line(prompt, ask=input):
    """Ask one question; Ctrl-D or Ctrl-C count as an empty answer."""
    try:
        return ask(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


# ---------------------------------------------------------------------------
# 2. Reading the query
# ---------------------------------------------------------------------------

def read_query(args):
    """Read the query from the file in `args`, or interactively.

    Returns (PhiQuery, source name, EsqlResult or None). The source name is
    the input file, or the saved file in interactive mode, or
    INTERACTIVE_SOURCE if the typed query was not saved.
    """
    if args.input is not None:
        query, esql_result = parse_any_file(args.input)  # detects ESQL or Phi
        return query, args.input, esql_result
    query, file_text, esql_result = read_query_interactively()
    saved_path = save_query_file(file_text)
    return query, saved_path or INTERACTIVE_SOURCE, esql_result


def save_query_file(file_text, ask=input):
    """Offer to save interactively typed input as a query file; return its path or None."""
    path = ask_line("\nSave this query as a file? Enter a path such as queries/my_query.txt "
                    "(or press Enter to skip): ", ask)
    if not path:
        return None
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(file_text)
    except OSError as error:
        print(f"Could not save the query to '{path}': {error.strerror}. Continuing without saving.")
        return None
    print(f"Saved {path}")
    return path


def show_derived_operands(esql_result):
    """For an ESQL query, print the Phi operands the engine worked out from it."""
    names = esql_result.variable_names
    print("Read an ESQL query. Phi operands worked out from it:")
    if names:
        pairs = ", ".join(f"{name} = {number}" for number, name in enumerate(names, start=1))
        print(f"  (grouping variables: {pairs})")
    for line in format_query_text(esql_result.sections).splitlines():
        print(f"  {line}")


# ---------------------------------------------------------------------------
# 3. Generating the program
# ---------------------------------------------------------------------------

def default_output_path(input_path):
    """Return output/<name>_generated.py for an input file such as queries/<name>.txt."""
    name = os.path.splitext(os.path.basename(input_path))[0] if input_path else "interactive"
    return os.path.join(OUTPUT_DIR, f"{name}_generated.py")


def generate(query, source_name, output_path, plan=None):
    """Write the program for `query` to `output_path` and return the path.

    `plan` is the ScanPlan from analyze(); it is worked out here if not given.
    """
    if plan is None:
        plan = analyze(query)
    program = generate_program(query, plan, source_name)
    folder = os.path.dirname(output_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(program)
    return output_path


# ---------------------------------------------------------------------------
# 4. Running the program
# ---------------------------------------------------------------------------

def run_program(path):
    """Run a generated program with the same Python that runs this script; return its exit code."""
    return subprocess.run([sys.executable, path]).returncode


# ---------------------------------------------------------------------------
# 5. main
# ---------------------------------------------------------------------------

def main(argv=None):
    """Read the query, generate the program, optionally run it. Returns the exit code."""
    args = read_arguments(argv)
    try:
        query, source_name, esql_result = read_query(args)
        if esql_result is not None:
            show_derived_operands(esql_result)
        for warning in query.warnings:
            print(f"Warning: {warning}", file=sys.stderr)

        plan = analyze(query)
        print(f"Query type: {classify(query, plan)}")
        input_path = None if source_name == INTERACTIVE_SOURCE else source_name
        output_path = generate(query, source_name, args.out or default_output_path(input_path), plan)
    except InputCancelled:
        print("\nInput cancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    except PhiError as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT

    print(f"Generated {output_path}", flush=True)  # flush: show it before the program's output
    run_now = args.run
    if args.input is None and not run_now:
        # Interactive mode: offer to run the program right away (default yes).
        run_now = ask_line("Run the generated program now? [Y/n] ").lower() in ("", "y", "yes")
    if run_now:
        return run_program(output_path)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
