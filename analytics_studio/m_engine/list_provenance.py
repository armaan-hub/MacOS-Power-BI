"""FIX3a provenance of list values, for Table.FromColumns and the other column makers that need a list's item type.

A list written in the query is a literal (V.List.literal); Table.FromColumns gives such a column the kind any (Power BI
answers, corpus 2 Part B, 2026-12-08). A library producer whose items are literal by construction, or a list-function
step whose input is literal, is marked literal here, so a computed list built from literal input is any too.
Every other list stays unproven (literal False, item_kind None): a list derived from a typed Table.Column (item_kind
set on the bare column only), Record.FieldNames, Table.ColumnNames or any unlisted producer is refused by the caller
(the explicit gap), since Power BI gives those lists other item types (saved answers in tests/test_m_engine_eval.py).
"""

from __future__ import annotations

import dataclasses

from . import values as V

# producers whose items are literal whatever their arguments are
ALWAYS_LITERAL = frozenset({
    "List.Numbers", "List.Dates", "List.DateTimes", "List.Generate", "Text.Split", "Text.ToList",
})
# steps that keep the items of their first list argument: literal when that list is literal
# (List.Accumulate is not here: its result is the seed or the accumulator, not the items of its first list)
FIRST_LIST_LITERAL = frozenset({
    "List.Transform", "List.Select", "List.Sort", "List.Distinct", "List.FirstN", "List.Skip", "List.Reverse",
    "List.RemoveNulls", "List.Buffer", "List.Repeat", "List.Range",
})
# steps over a list of lists: literal when every inner list is literal
ALL_LISTS_LITERAL = frozenset({"List.Zip", "List.Combine"})


def _proven(name: str, bound: list) -> bool:
    if name in ALWAYS_LITERAL:
        return True
    if not bound:
        return False
    first = V.force(bound[0])
    if not isinstance(first, V.List):
        return False
    if name in FIRST_LIST_LITERAL:
        return first.literal
    return all(isinstance(V.force(inner), V.List) and V.force(inner).literal for inner in first.items)


def _marked(name: str, fn: V.Function) -> V.Function:
    inner = fn.invoke

    def invoke(bound: list) -> V.MValue:
        result = inner(bound)
        if isinstance(result, V.List) and not result.literal and result.item_kind is None and _proven(name, bound):
            if name == "List.Zip":  # each zipped item is a list of the input items: literal too
                items = tuple(V.List(tuple(V.force(x) for x in V.force(item).items), None, True) for item in result.items)
                return V.List(items, result.meta, True, None)
            return V.List(result.items, result.meta, True, None)
        return result

    return dataclasses.replace(fn, invoke=invoke)


def mark_producers(table: dict) -> dict:
    """The table with every listed producer wrapped (a new dict; the functions not listed are the same objects)."""
    names = ALWAYS_LITERAL | FIRST_LIST_LITERAL | ALL_LISTS_LITERAL
    return {name: (_marked(name, value) if name in names and isinstance(value, V.Function) else value)
            for name, value in table.items()}
