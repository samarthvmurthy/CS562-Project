"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: test_generator.py
Purpose: End-to-end tests over every queries/qN.txt:
           1. the generator succeeds and the generated program runs on its
              own (as a separate process) without error;
           2. its result matches the equivalent standard SQL in qN.sql.
         The ESQL versions in queries/esql/ are compared with the same qN.sql.
"""

import glob
import os
import subprocess
import sys

import pytest

from compare import all_esql_paths, all_query_names, compare_query
from generator import main as generator

QUERY_FILES = sorted(glob.glob("queries/q*.txt"))


@pytest.mark.parametrize("query_file", QUERY_FILES)
def test_generated_program_runs(query_file, tmp_path):
    """The generator succeeds and the generated program runs standalone with exit code 0."""
    output_path = str(tmp_path / (os.path.basename(query_file) + ".py"))
    assert generator([query_file, "--out", output_path]) == 0
    result = subprocess.run([sys.executable, output_path], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "rows)" in result.stdout


@pytest.mark.parametrize("name", all_query_names() + all_esql_paths())
def test_matches_sql(name):
    """The generated program's rows equal the SQL query's rows (sorted, numbers rounded)."""
    matches, report = compare_query(name)
    assert matches, report


def test_every_query_has_sql():
    """Each Phi query file has an SQL version to compare with."""
    names = {os.path.splitext(os.path.basename(path))[0] for path in QUERY_FILES}
    assert names == set(all_query_names())
