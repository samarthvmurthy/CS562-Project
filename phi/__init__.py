"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)

Package `phi`: reads an MF/EMF query, checks it, and builds a Python
program that evaluates it. A query moves through the modules in this order:

    esql.py         ESQL query text  -> the six Phi operands (as section texts)
    parser.py       Phi section texts -> PhiQuery (checked operands)
      aggregates.py   reads aggregate names such as 1_sum_quant
      translator.py   reads conditions such as 1.state = 'NY' and writes Python code
    analyzer.py     PhiQuery -> ScanPlan (MF/EMF lookup per variable, scan order)
    codegen.py      PhiQuery + ScanPlan -> text of the generated program

    interactive.py  the question-and-answer input mode (uses esql.py / parser.py)
    schema.py       columns of the sales table and their types
    errors.py       PhiError, raised for any mistake in the user's input
"""
