"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: generator.py
Purpose: Entry point of the query processing engine. Reads the six operands
         of the Phi operator (from a file or interactively), generates a
         standalone Python program that evaluates the MF/EMF query with the
         mf-structure scan algorithm, saves it, and can run it right away.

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

from phi.analyzer import analyze
from phi.codegen import generate_program
from phi.errors import PhiError
from phi.parser import parse_file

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


def main(argv=None):
    """Read the query, generate the program, optionally run it. Returns the exit code."""
    args = read_arguments(argv)
    try:
        if args.input is None:
            raise PhiError("Interactive input is not written yet. Give a query file, "
                           "e.g. python generator.py queries/q1.txt --run")
        query = parse_file(args.input)
        for warning in query.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        output_path = generate(query, args.input, args.out or default_output_path(args.input))
    except PhiError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    print(f"Generated {output_path}", flush=True)  # show before the program's own output
    if args.run:
        return run_program(output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
