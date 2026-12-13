"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/schema.py
Purpose: Hard-coded schema of the sales table, used to check column names
         and to type-check expressions before any code is generated.
"""

# Column name -> simple type used by the type checker.
#   "str"  = text (varchar / char)
#   "num"  = integer
#   "date" = date
SALES_COLUMNS = {
    "cust": "str",
    "prod": "str",
    "day": "num",
    "month": "num",
    "year": "num",
    "state": "str",
    "quant": "num",
    "date": "date",
}

# Friendly names for the simple types, used in error messages.
TYPE_NAMES = {
    "str": "text",
    "num": "number",
    "date": "date",
    "bool": "true/false condition",
}


def column_list():
    """Return the sales column names as one comma separated string for error messages."""
    return ", ".join(SALES_COLUMNS)
