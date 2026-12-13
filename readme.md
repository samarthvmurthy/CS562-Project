# CS 562 Project: MF/EMF Query Processing Engine

**Author:** Samarth Venkatesh Murthy (CWID: 20038506)
**Course:** CS 562 Database Management Systems II, Stevens Institute of Technology, Fall 2026

## What it does

Ad-hoc OLAP queries written in standard SQL often need many joins, sub-queries and
group-bys. MF and EMF queries (Chatziantoniou and Ross) express the same questions
with *grouping variables* and a *such that* clause, and the Phi operator captures them.

This engine takes the six operands of the Phi operator as input and **generates a
standalone Python program** that answers the query over the `sales` table in
PostgreSQL using the mf-structure scan algorithm (Algorithm 3.1 of the EMF paper).

The generated program only runs `SELECT * FROM sales` and reads the rows with a
cursor. All filtering (including WHERE) and all aggregates (`sum`, `count`, `avg`,
`min`, `max`) are computed in Python.

```
queries/q3.txt ──► generator.py ──► output/q3_generated.py ──► result table
 (Phi operands)    parse, check,      standalone program:
                   plan, generate     SELECT * FROM sales + scans in Python
```

## Setup

Tested with Python 3.15 and PostgreSQL 17 on macOS.

1. **Python packages** (from the project folder):
   ```
   python3 -m venv env
   env/bin/pip install -r requirements.txt
   ```
   This installs `psycopg2-binary`, `python-dotenv`, `tabulate` and `pytest`.

2. **Database and `sales` table.** Create a database, then create the table and load the
   professor's data (`load_sales_10000_table.sql`, included in the submission's `docs` folder):
   ```
   createdb cs562
   psql -d cs562 -c "create table sales (cust varchar(20), prod varchar(20), day integer,
                     month integer, year integer, state char(2), quant integer, date date)"
   psql -d cs562 -q -f docs/load_sales_10000_table.sql
   psql -d cs562 -c "select count(*) from sales"      # should print 10000
   ```

3. **Connection settings.** Create a file named `.env` in the project folder with your values:
   ```
   DB_USER=your_user
   DB_PASSWORD=your_password
   DB_NAME=cs562
   DB_HOST=localhost
   DB_PORT=5432
   ```
   (The names start with `DB_` because `USER` is already an OS variable on Mac and Linux.)

## How to run

Run these from the project folder with the virtual environment's Python
(`env/bin/python`, or `python` after `source env/bin/activate`).

| Command | What it does |
|---|---|
| `python generator.py queries/q3.txt` | Generate `output/q3_generated.py` |
| `python generator.py queries/q3.txt --run` | Generate it and run it right away |
| `python generator.py queries/q3.txt --out my_query.py` | Save the program somewhere else |
| `python output/q3_generated.py` | Run a generated program on its own |
| `python sql.py queries/q3.sql` | Run the equivalent standard SQL, same table format |
| `python compare.py q3` | Generate, run and compare with the SQL (add `--show` to print both tables) |
| `python compare.py --all` | Compare every query in `queries/` |
| `python -m pytest` | Run all unit tests and the end-to-end comparison of every query |

Warnings (for example an aggregate missing from F-VECT that was added for you) are
printed before the program is generated. Invalid input stops with a clear message
that names the section and points at the problem:

```
Error: SELECT CONDITION-VECT([σ]): Unknown column 'stat'. Columns of sales are: cust, prod, day, month, year, state, quant, date
    1.stat = 'NY'
    ^
```

## Input format

The input lists the Phi operands, one section per header (the format from the
project spec). This is the spec example (`queries/q3.txt`):

```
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
```

| Section | Meaning | Notes |
|---|---|---|
| `SELECT ATTRIBUTE(S)` | S: output columns | Grouping attributes, aggregates, or expressions of them (e.g. `1_sum_quant / 2_sum_quant`). The text is used as the column header. |
| `NUMBER OF GROUPING VARIABLES(n)` | n | `0` gives a plain group-by. |
| `GROUPING ATTRIBUTES(V)` | V: group-by columns | May be empty (one group for the whole table). |
| `F-VECT([F])` | F: aggregates to compute | Aggregates used elsewhere but missing here are added with a warning. |
| `SELECT CONDITION-VECT([σ])` | One predicate per grouping variable | One per line, or separated by `;`. |
| `HAVING_CONDITION(G)` | G | Optional; `NONE` or empty means no HAVING. |
| `WHERE` | Filter applied to rows before grouping | Optional; `NONE` or empty means no WHERE. |

Other details:
- **Aggregate names.** `1_sum_quant` (spec style) and `sum_1_quant` (handout style) are the same aggregate.
  Whole-group aggregates are written `sum_quant` or `0_sum_quant`. `sum(1.quant)` and `avg(quant)` also work.
- **In predicates:**
  - `1.state` is a column of the row being scanned;
  - a bare grouping attribute such as `cust` is the value of the current group;
  - aggregates of other grouping variables can be used, e.g. `2.quant > avg_1_quant`.
- **Operators:** `and`, `or`, `not`, parentheses, `+ - * / %`, `= <> != < <= > >=`,
  `BETWEEN ... AND ...`, `IN (...)`, `IS NULL` and `IS NOT NULL`, in any letter case.
- **Text and dates:** text values go in quotes (`'NY'`). Dates are written as text, e.g.
  `1.date >= '2018-01-01'`. Curly quotes pasted from a PDF are fixed automatically.
- **Comments and other layout:** lines starting with `#` are comments. The handout layout
  (numbered comment headers such as `# 5. PRED-LIST`) is also accepted (see `queries/q4.txt`).

## How the generated program works

1. **mf-structure:** a dictionary keyed by the values of the grouping attributes. Each
   entry holds the grouping attributes and one field per aggregate. `avg` keeps a
   running sum and count and is divided at the end of its scan.
2. **Scan 0:** applies WHERE, creates one entry per group and computes the whole-group (F0) aggregates.
3. **One scan per level of the scan plan.** For each grouping variable:
   - **MF:** if its predicate uses no grouping attribute, or says `i.a = a` for every
     grouping attribute, a row only updates its own group (one dictionary lookup).
   - **EMF:** otherwise the row is tested against every entry (for example `1.month < month`).
   - **Dependencies:** a variable whose predicate uses another variable's aggregate runs
     in a later scan. Independent variables share one scan (paper Section 4.2).
4. **HAVING, projection and output:** a table with text left-aligned and numbers
   right-aligned, sorted by the grouping attributes.

The scan plan is written as a comment at the top of each generated program.

**NULLs follow SQL rules.** An aggregate with no matching rows is NULL (count is 0).
Any comparison with NULL is unknown, and unknown counts as false in HAVING and in the predicates.
The generated program never crashes on NULLs.

## Demo queries

Each query has a Phi file (`queries/qN.txt`) and the equivalent standard SQL
(`queries/qN.sql`). The SQL versions use outer joins so that groups with no matching
rows still appear. All 10 match (`python compare.py --all`).

| Query | Shows |
|---|---|
| q1 | Plain group-by with WHERE (n = 0): avg and max per customer and product in 2016 |
| q2 | One grouping variable: overall average vs the NY average and count |
| q3 | The spec example: NY/NJ/CT sums with HAVING |
| q4 | The handout example (count NY, sum NJ, max CT), in the handout's input layout |
| q5 | Dependent variable: NJ sales above the customer's NY average (two scans) |
| q6 | EMF trend: average of the months before and after, per product and month |
| q7 | EMF hierarchy: a month's total as a share of the product's year total |
| q8 | Predicate using a whole-group aggregate: sales above the customer's own average |
| q9 | min, max and count with date (`BETWEEN`) and day conditions, plus HAVING |
| q10 | Grouping variables with no matching rows: NULL aggregates and count 0 |

Note: the spec's sample query uses `year=2009`, but this data covers 2016 to 2020, so q1 uses 2016.

## Project layout

```
generator.py        entry point: reads the query, generates the program, can run it
phi/parser.py       reads and checks the Phi sections into a PhiQuery
phi/aggregates.py   aggregate names -> (grouping variable, function, column)
phi/translator.py   conditions and expressions -> Python code (no eval of user text)
phi/analyzer.py     MF vs EMF per variable, dependency levels, scan plan
phi/codegen.py      writes the generated program
phi/schema.py       columns and types of the sales table
phi/errors.py       error type for invalid input
sql.py              runs a standard SQL file for comparison
compare.py          compares a generated program's result with its SQL version
queries/            demo queries: qN.txt (Phi) and qN.sql (standard SQL)
output/             generated programs for the demo queries
tests/              unit tests (parser, aggregates, translator, analyzer, compare)
test_generator.py   end-to-end tests: every query runs and matches its SQL
```

## Limitations

- **Schema:** only the `sales` table is supported. Its schema is written into the
  engine rather than read from the database.
- **Division:** `/` always gives a decimal result, even for two whole numbers, where
  PostgreSQL does integer division. Division by zero gives NULL instead of an error.
- **EMF performance:** EMF variables test each row against every group, with no
  index on part of the key. This is fine for 10,000 rows but slow on very large tables.
- **Scans:** each scan reads the table again from PostgreSQL. Rows are not cached in memory between scans.
- **Empty table:** with no grouping attributes and no rows passing WHERE, the output is
  empty, where SQL would return one row of NULLs.
- **NULLs in the data:** NULL values in `sales` are skipped by the aggregates, like SQL.
  A NULL inside a row condition (for example `1.quant > 5` on a NULL quant) is not fully
  supported. The provided data has no NULLs.
- **Unsupported syntax:** `LIKE`, `CASE` and `count(*)` are not supported. Use `count(quant)` instead of `count(*)`.
