# CS 562 Project: MF/EMF Query Processing Engine

**Author:** Samarth Venkatesh Murthy (CWID: 20038506)
**Course:** CS 562 Database Management Systems II, Stevens Institute of Technology, Fall 2026

## What it does

Ad-hoc OLAP queries written in standard SQL often need many joins, sub-queries and
group-bys. MF and EMF queries (Chatziantoniou and Ross) express the same questions
with *grouping variables* and a *such that* clause, and the Phi operator captures them.

This engine takes either an **ESQL query** or the **six operands of the Phi operator**
as input. For a query, it works out the Phi operands itself. It then **generates a
standalone Python program** that answers the query over the `sales` table in
PostgreSQL using the mf-structure scan algorithm (Algorithm 3.1 of the EMF paper).

The generated program only runs `SELECT * FROM sales` and reads the rows with a
cursor. All filtering (including WHERE) and all aggregates (`sum`, `count`, `avg`,
`min`, `max`) are computed in Python.

```
ESQL query ─┐
            ├─► generator.py ──► output/q3_generated.py ──► result table
Phi operands┘   parse, check,     standalone program:
                classify, plan,   SELECT * FROM sales + scans in Python
                generate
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
| `python generator.py queries/q3.txt` | Generate `output/q3_generated.py` (Phi input file) |
| `python generator.py queries/esql/q3_esql.txt` | Same query written in ESQL: shows the Phi operands it worked out, then generates |
| `python generator.py queries/q3.txt --run` | Generate it and run it right away |
| `python generator.py queries/q3.txt --out my_query.py` | Save the program somewhere else |
| `python generator.py` | Interactive input (see below) |
| `python output/q3_generated.py` | Run a generated program on its own |
| `python sql.py queries/q3.sql` | Run the equivalent standard SQL, same table format |
| `python compare.py q3` | Generate, run and compare with the SQL (add `--show` to print both tables) |
| `python compare.py queries/esql/q3_esql.txt` | Compare the ESQL version of q3 with `q3.sql` |
| `python compare.py --all` | Compare every query in `queries/` and `queries/esql/` |
| `python -m pytest` | Run all unit tests and the end-to-end comparison of every query |

The generator tells the two input formats apart by itself: a file whose first line starts
with `select` (and is not the `SELECT ATTRIBUTE(S):` header) is read as an ESQL query.
Before generating, it prints how it classified the query: a plain select, a plain group-by, an MF query
(each grouping variable stays within its own group) or an EMF query. It also prints the
number of scans.

Warnings (for example an aggregate missing from F-VECT that was added for you) are
printed before the program is generated. Invalid input stops with a clear message
that names the section and points at the problem:

```
Error: SELECT CONDITION-VECT([σ]): Unknown column 'stat'. Columns of sales are: cust, prod, day, month, year, state, quant, date
    1.stat = 'NY'
    ^
```

### Interactive input

Run `python generator.py` with no file. It first asks how you want to enter the query:

```
How do you want to enter the query?
  1. Type a query (ESQL), e.g. select cust, sum(x.quant) from sales group by cust; x such that x.state = 'NY'
  2. Enter the Phi operands one section at a time (S, n, V, F-VECT, σ, G)
```

- **1. Query.** Type the ESQL query over one or more lines and end it with `;` or an
  empty line. If it has a mistake, the error is shown and you type the query again.
- **2. Phi operands.** It asks for each section in order, with an example: S, n, V,
  F-VECT, then one predicate per grouping variable, then HAVING and WHERE. Type `NONE`
  for an empty section.

- **Checking:** each answer is checked right away. On a mistake the error is shown and
  only that section is asked again. S is checked again after V, because only then is it
  known which bare columns are grouping attributes.
- **Saving:** at the end you can save the input as a query file (for example
  `queries/my_query.txt`): the query itself, or the Phi sections in the spec format.
  You can then re-run it with
  `python generator.py queries/my_query.txt --run`.
- **Running:** the program is saved to `output/<file name>_generated.py`, or to
  `output/interactive_generated.py` if not saved, and you are asked whether to run it now.
- **Quitting:** Ctrl-D or Ctrl-C quits.

```
SELECT ATTRIBUTE(S):
  e.g. cust, 1_sum_quant, 2_sum_quant, 3_sum_quant
> cust, 1_sum_quant, 2_sum_quant
NUMBER OF GROUPING VARIABLES(n):
  e.g. 3
> 2
...
SELECT CONDITION-VECT([σ]):
  One predicate per grouping variable, e.g. 1.state='NY' (or NONE for every row of the group)
  variable 1> state='NY'
  Error: The predicate of grouping variable 1 must use 1.column (like 1.state='NY') and no other variable's columns.
  Please try again.
  variable 1> 1.state='NY'
```

## Input format 1: ESQL query

The extended SQL of MF/EMF queries. This is the spec example (`queries/esql/q3_esql.txt`):

```
select cust, sum(x.quant), sum(y.quant), sum(z.quant)
from sales
group by cust: x, y, z
such that x.state = 'NY' and y.state = 'NJ' and z.state = 'CT'
having sum(x.quant) > 2 * sum(y.quant) or avg(x.quant) > avg(z.quant);
```

How the engine turns it into Phi operands:

| Part of the query | Becomes |
|---|---|
| `select` list | S (the text as typed is used for the column headers) |
| `group by cust` part before `;` or `:` | V |
| names after `;` or `:` (`x, y, z`) | grouping variables 1, 2, 3 in that order, so n = 3 |
| `such that` | one predicate per grouping variable |
| aggregates used anywhere | F-VECT |
| `having` / `where` | G / WHERE |

Rules:
- **Clauses:** `from` must be `sales`. The clauses go in the order select, from, where,
  group by, such that, having. Without `;` or `:` in the group by, it is a plain group-by (n = 0).
  GROUP BY may be left out. With no aggregates in select it is then a plain select
  (`select * from sales where state = 'NY'`); with aggregates it is one group over all rows.
- **Aggregates:** written as `sum(x.quant)`. An aggregate over the whole group is written
  without a variable: `avg(quant)`.
- **Such that conditions:** they may be separated by commas (handout style) or joined with
  `and` (spec style). Each part goes to the grouping variable whose columns it uses. A part
  may use the columns of only one variable, but it can use aggregates of others, e.g.
  `y.quant > avg(x.quant)`. An `or` between different variables is not allowed; write one
  condition per variable instead.
- **Comments:** lines starting with `--` or `#` are comments, and a final `;` is optional.

## Input format 2: Phi operands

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
| `SELECT ATTRIBUTE(S)` | S: output columns | Grouping attributes, aggregates, or expressions of them (e.g. `1_sum_quant / 2_sum_quant`). The text is used as the column header. `*` (all columns) is only allowed in a plain select. |
| `NUMBER OF GROUPING VARIABLES(n)` | n | `0` gives a plain group-by, or a plain select if V is empty and S has no aggregates. |
| `GROUPING ATTRIBUTES(V)` | V: group-by columns | May be empty (one group for the whole table). |
| `F-VECT([F])` | F: aggregates to compute | Aggregates used elsewhere but missing here are added with a warning. |
| `SELECT CONDITION-VECT([σ])` | One predicate per grouping variable | One per line, or separated by `;`. |
| `HAVING_CONDITION(G)` | G | Optional; `NONE` or empty means no HAVING. |
| `WHERE` | Filter applied to rows before grouping | Optional; `NONE` or empty means no WHERE. |

Other details:
- **Plain select.** With n = 0, V empty and no aggregates in S, the query is not a grouping
  query. The program outputs the S columns of every row that passes WHERE, one output row per
  sales row, as SQL's `select ... from sales where ...` does. S may then use `*` and expressions
  over any column (e.g. `quant * 2`). HAVING is an error and F-VECT is ignored (with a warning).
  See `queries/q11.txt`.
- **Bare columns in grouping queries.** In any other query, a column in S or HAVING must be
  a grouping attribute (in V) or be inside an aggregate. Otherwise the error explains this.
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

A **plain select** needs no mf-structure. Its program has one scan that applies WHERE and
builds one output row per sales row, in table order like SQL (Parts 1 to 4 instead of 1 to 8).

**NULLs follow SQL rules.** An aggregate with no matching rows is NULL (count is 0).
Any comparison with NULL is unknown, and unknown counts as false in HAVING and in the predicates.
The generated program never crashes on NULLs.

## Demo queries

Each query has a Phi file (`queries/qN.txt`), the same query in ESQL
(`queries/esql/qN_esql.txt`) and the equivalent standard SQL (`queries/qN.sql`). The SQL
versions use outer joins so that groups with no matching rows still appear. All 22
query files (11 Phi + 11 ESQL) match their SQL (`python compare.py --all`).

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
| q11 | Plain select, no grouping: `select * from sales where state='NY' and year=2016` (521 rows) |

Note: the spec's sample query uses `year=2009`, but this data covers 2016 to 2020, so q1 uses 2016.

## Project layout

```
generator.py        entry point: reads the query, generates the program, can run it
phi/esql.py         reads an ESQL query and works out the Phi operands
phi/parser.py       reads and checks the Phi sections into a PhiQuery
phi/interactive.py  interactive input: type a query, or the Phi sections one by one
phi/aggregates.py   aggregate names -> (grouping variable, function, column)
phi/translator.py   conditions and expressions -> Python code (no eval of user text)
phi/analyzer.py     MF vs EMF per variable, dependency levels, scan plan, query type
phi/codegen.py      writes the generated program
phi/schema.py       columns and types of the sales table
phi/errors.py       error type for invalid input
sql.py              runs a standard SQL file for comparison
compare.py          compares a generated program's result with its SQL version
queries/            demo queries: qN.txt (Phi) and qN.sql (standard SQL)
queries/esql/       the same demo queries written in ESQL (qN_esql.txt)
output/             generated programs (created by generator.py, not kept in git)
tests/              unit tests (parser, esql, aggregates, translator, analyzer, compare, interactive)
test_generator.py   end-to-end tests: every query runs and matches its SQL
```

Each source file starts with a **Map of this file** in its docstring. The map lists
the file's numbered parts, and the same numbers mark the parts in the code. A
generated program has a similar map ("How this program works", Parts 1 to 8, or 1 to 4
for a plain select).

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
- **ESQL input:** only single-table ESQL over `sales` is read (no joins or sub-queries).
  Standard SQL with joins and sub-queries is not converted.
