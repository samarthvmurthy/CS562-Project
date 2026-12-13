"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: generator.py
Purpose: Entry point of the query processing engine. Reads a query, either
         as an ESQL query (select ... group by ...; x, y such that ...) or as
         the six operands of the Phi operator, from a file or interactively.
         It then generates a standalone Python program that evaluates the
         MF/EMF query with the mf-structure scan algorithm, saves it, and can
         run it right away. The file format is detected automatically.

Usage:
    python generator.py queries/q1.txt            generate output/q1_generated.py
    python generator.py queries/q1.txt --run      generate it and run it
    python generator.py queries/q1.txt --out my.py
    python generator.py                           interactive input
"""

import argparse
import os
import subprocess
import sys

from phi.analyzer import analyze, classify
from phi.codegen import generate_program
from phi.errors import PhiError
from phi.esql import parse_any_file
from phi.interactive import InputCancelled, format_query_text, read_query_interactively

# Folder where generated programs are saved by default.
OUTPUT_DIR = "output"


def default_output_path(input_path):
    """Return output/<name>_generated.py for an input file such as queries/<name>.txt."""
    name = os.path.splitext(os.path.basename(input_path))[0] if input_path else "interactive"
    return os.path.join(OUTPUT_DIR, f"{name}_generated.py")


def generate(query, source_name, output_path):
    """Analyze the query, write the generated program to `output_path` and return the path."""
    plan = analyze(query)
    program = generate_program(query, plan, source_name)
    folder = os.path.dirname(output_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(program)
    return output_path


def run_program(path):
    """Run a generated program with the same Python that runs this script; return its exit code."""
    return subprocess.run([sys.executable, path]).returncode


def read_arguments(argv):
    """Read the command line options."""
    parser = argparse.ArgumentParser(description="Generate a Python program for an MF/EMF query.")
    parser.add_argument("input", nargs="?", help="Phi input file (leave out for interactive input)")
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


def read_query(args):
    """Read the query from the file in `args`, or interactively.

    Returns (PhiQuery, source name, EsqlResult or None). In interactive mode
    the user may save the query; the saved file name then names the
    generated program too.
    """
    if args.input is not None:
        query, esql_result = parse_any_file(args.input)
        return query, args.input, esql_result
    query, file_text, esql_result = read_query_interactively()
    saved_path = save_query_file(file_text)
    return query, saved_path or "interactive input", esql_result


def show_derived_operands(esql_result):
    """For an ESQL query, print the Phi operands the engine worked out from it."""
    names = esql_result.variable_names
    print("Read an ESQL query. Phi operands worked out from it:")
    if names:
        pairs = ", ".join(f"{name} = {number}" for number, name in enumerate(names, start=1))
        print(f"  (grouping variables: {pairs})")
    for line in format_query_text(esql_result.sections).splitlines():
        print(f"  {line}")


def main(argv=None):
    """Read the query, generate the program, optionally run it. Returns the exit code."""
    args = read_arguments(argv)
    try:
        query, source_name, esql_result = read_query(args)
        if esql_result is not None:
            show_derived_operands(esql_result)
        for warning in query.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        print(f"Query type: {classify(query, analyze(query))}")
        input_path = None if source_name == "interactive input" else source_name
        output_path = generate(query, source_name, args.out or default_output_path(input_path))
    except InputCancelled:
        print("\nInput cancelled.", file=sys.stderr)
        return 1
    except PhiError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    print(f"Generated {output_path}", flush=True)  # show before the program's own output
    run_now = args.run
    if args.input is None and not run_now:
        # Interactive mode: offer to run the program right away (default yes).
        run_now = ask_line("Run the generated program now? [Y/n] ").lower() in ("", "y", "yes")
    if run_now:
        return run_program(output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
