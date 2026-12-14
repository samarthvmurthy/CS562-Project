"""
CS 562 Project: MF/EMF Query Processing Engine
Authors: Samarth Venkatesh Murthy (CWID: 20038506)
File: phi/analyzer.py
Purpose: Decide how the generated program will scan the sales table:
           - for each grouping variable, whether a row only updates its own
             group (MF, direct dictionary lookup) or may update any group
             (EMF, loop over all entries of the mf-structure);
           - which grouping variables depend on aggregates of others, and
             so which scans they can share (paper Section 4.2).

Map of this file:
    1. ScanPlan           the result: scan levels, MF/EMF per variable, dependencies
    2. MF or EMF          lookup_kind() decides it for one grouping variable
    3. Scan order         find_dependencies() and build_levels() (a topological sort)
    4. Entry points       analyze() builds the ScanPlan; classify() describes the
                          query in one line for the "Query type:" message

Example (queries/q5.txt): variable 2's predicate uses 1_avg_quant, so
variable 1 is computed in scan 1 and variable 2 in scan 2.
"""

from dataclasses import dataclass

from phi.errors import PhiError
from phi.translator import ColumnRef, Comparison, aggregates_in, bare_columns_in, conjuncts

# ---------------------------------------------------------------------------
# 1. The scan plan
# ---------------------------------------------------------------------------

# How a grouping variable finds the entries a row belongs to.
LOOKUP_MF = "mf"    # only the row's own group: mf_structure[group_key(row)]
LOOKUP_EMF = "emf"  # any group whose entry satisfies the predicate


@dataclass
class ScanPlan:
    """How the generated program evaluates the query.

    levels:       levels[k] is the list of grouping variables computed in scan k+1
                  (scan 0 always builds the groups and the F0 aggregates).
    lookup:       grouping variable -> LOOKUP_MF or LOOKUP_EMF
    dependencies: grouping variable -> set of variables whose aggregates its predicate uses
    unused:       grouping variables with no aggregates, so they need no scan
    """

    levels: list
    lookup: dict
    dependencies: dict
    unused: list

    def describe(self):
        """Return the plan as readable lines, used as a comment in the generated program."""
        lines = ["scan 0: apply WHERE, create one entry per group, compute F0 aggregates"]
        for number, variables in enumerate(self.levels, start=1):
            parts = []
            for var in variables:
                how = ("MF, direct lookup" if self.lookup[var] == LOOKUP_MF
                       else "EMF, loop over all groups")
                needs = self.dependencies[var]
                after = f", needs {', '.join(map(str, sorted(needs)))}" if needs else ""
                parts.append(f"variable {var} ({how}{after})")
            lines.append(f"scan {number}: " + "; ".join(parts))
        for var in self.unused:
            lines.append(f"variable {var}: no aggregates, so no scan is needed")
        return lines


# ---------------------------------------------------------------------------
# 2. MF or EMF lookup for one grouping variable
# ---------------------------------------------------------------------------

def is_group_equality(node, var, attribute):
    """True if `node` is `var.attribute = attribute` (either order)."""
    if not (isinstance(node, Comparison) and node.op == "=="):
        return False
    sides = (node.left, node.right)
    has_row_side = any(isinstance(side, ColumnRef) and side.var == var and side.column == attribute
                       for side in sides)
    has_group_side = any(isinstance(side, ColumnRef) and side.var is None and side.column == attribute
                         for side in sides)
    return has_row_side and has_group_side


def lookup_kind(var, predicate, group_attrs):
    """Decide MF or EMF lookup for one grouping variable.

    MF if the predicate uses no bare grouping attribute (it implicitly means
    "rows of this group"), or if at the top level it says i.a = a for every
    grouping attribute a (paper Section 4.1). Otherwise EMF.
    """
    if predicate is None or not bare_columns_in(predicate):
        return LOOKUP_MF
    top_level = conjuncts(predicate.root)
    if group_attrs and all(any(is_group_equality(node, var, attribute) for node in top_level)
                           for attribute in group_attrs):
        return LOOKUP_MF
    return LOOKUP_EMF


# ---------------------------------------------------------------------------
# 3. Dependencies between grouping variables and the scan order
# ---------------------------------------------------------------------------

def find_dependencies(query):
    """Map each grouping variable to the variables (1..n) whose aggregates its predicate uses."""
    dependencies = {}
    for var in range(1, query.n + 1):
        predicate = query.predicates.get(var)
        used = aggregates_in(predicate) if predicate else []
        dependencies[var] = {aggregate.var for aggregate in used if aggregate.var != 0}
    return dependencies


def build_levels(variables, dependencies):
    """Sort grouping variables into levels: each one goes one level after everything it needs.

    Variables on the same level do not depend on each other, so they share one scan.
    Raises PhiError if the dependencies form a cycle.
    """
    level_of = {}
    remaining = set(variables)
    while remaining:
        # Variables whose needs are all placed already can be placed now.
        ready = sorted(var for var in remaining
                       if all(need in level_of for need in dependencies[var] if need in variables))
        if not ready:
            cycle = ", ".join(str(var) for var in sorted(remaining))
            raise PhiError(f"The predicates of grouping variables {cycle} depend on each other's "
                           f"aggregates in a cycle, so there is no order to compute them in.")
        for var in ready:
            needed_levels = [level_of[need] for need in dependencies[var] if need in level_of]
            level_of[var] = 1 + max(needed_levels, default=0)
            remaining.discard(var)

    levels = [[] for _ in range(max(level_of.values(), default=0))]
    for var in sorted(level_of):
        levels[level_of[var] - 1].append(var)
    return levels


# ---------------------------------------------------------------------------
# 4. Entry points
# ---------------------------------------------------------------------------

def analyze(query):
    """Build the ScanPlan for a checked PhiQuery."""
    dependencies = find_dependencies(query)
    # A variable needs a scan only if it has aggregates. Every variable another one
    # depends on has aggregates (the parser adds used aggregates to F-VECT).
    needed = {aggregate.var for aggregate in query.aggregates if aggregate.var != 0}

    lookup = {var: lookup_kind(var, query.predicates.get(var), query.group_attrs)
              for var in range(1, query.n + 1)}
    unused = [var for var in range(1, query.n + 1) if var not in needed]
    levels = build_levels(sorted(needed), dependencies)
    return ScanPlan(levels, lookup, dependencies, unused)


def classify(query, plan):
    """Describe the kind of query in one line, shown as "Query type: ..." by generator.py.

    e.g. "MF query (3 grouping variables, each within its own group), 1 scan after scan 0"
    """
    if query.plain:
        return "plain select (no grouping: one output row per sales row that passes WHERE), 1 scan"
    if query.n == 0:
        kind = "plain group-by query (no grouping variables)"
    elif any(plan.lookup[var] == LOOKUP_EMF for var in range(1, query.n + 1)):
        emf_vars = [str(var) for var in range(1, query.n + 1) if plan.lookup[var] == LOOKUP_EMF]
        # An EMF variable may use rows of other groups, not just its own.
        which = (f"variable {emf_vars[0]} is EMF" if len(emf_vars) == 1
                 else f"variables {', '.join(emf_vars)} are EMF")
        kind = f"EMF query ({query.n} grouping variables; {which})"
    else:
        kind = f"MF query ({query.n} grouping variables, each within its own group)"
    scans = len(plan.levels)
    return f"{kind}, {scans} scan{'s' if scans != 1 else ''} after scan 0"
