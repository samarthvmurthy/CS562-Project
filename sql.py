"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: sql.py
Purpose: Run a standard SQL query file (e.g. queries/q1.sql) against
         PostgreSQL and print the result in the same table format as the
         generated programs, so the two outputs can be compared.

Usage:
    python sql.py queries/q1.sql
"""

import os
import sys

import psycopg2
import tabulate
from dotenv import load_dotenv


def connect():
    """Open a connection using the DB_* settings in .env (DB_* avoids the OS USER variable)."""
    load_dotenv()
    return psycopg2.connect(dbname=os.getenv("DB_NAME"),
                            user=os.getenv("DB_USER"),
                            password=os.getenv("DB_PASSWORD"),
                            host=os.getenv("DB_HOST", "localhost"),
                            port=os.getenv("DB_PORT", "5432"))


def run_sql_file(path):
    """Run the SQL in `path` and return (column headers, list of rows)."""
    with open(path, encoding="utf-8") as handle:
        sql_text = handle.read()
    connection = connect()
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql_text)
            headers = [column.name for column in cursor.description]
            rows = [list(row) for row in cursor.fetchall()]
    finally:
        connection.close()
    return headers, rows


def query(path):
    """Run a SQL file and return its result as a formatted table string."""
    headers, rows = run_sql_file(path)
    table = tabulate.tabulate(rows, headers=headers, tablefmt="psql", stralign="left",
                              numalign="right", floatfmt=".4f", missingval="NULL")
    return f"{table}\n({len(rows)} rows)"


def main():
    """Run the SQL file named on the command line and print the result."""
    if len(sys.argv) != 2:
        print("Usage: python sql.py <query.sql>", file=sys.stderr)
        sys.exit(2)
    try:
        print(query(sys.argv[1]))
    except (OSError, psycopg2.Error) as error:
        print(f"Error: {error}".strip(), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
