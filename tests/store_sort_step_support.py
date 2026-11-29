"""Shared data and helpers for the sort step tests through the controller (E2a-2 slice S4).

The sort runs on a real StudioController over a real imported CSV store project. The reference for every order is
the in-memory engine itself (``apply_transformations`` on the same source rows and steps), plus plain-Python orders for
the cases that name one; the plan, the facts and the store are never asked what the answer should be.
"""

from __future__ import annotations

import copy
from decimal import Decimal
from typing import Any

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import apply_transformations
from tests.store_column_step_support import (
    FIXTURES,
    assert_unchanged,
    derived_name,
    export_rows,
    file_hash,
    make_controller,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    set_measure,
    slow_ctas,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)

__all__ = [
    "FIXTURES", "HEADERS_S", "ROWS_S", "assert_unchanged", "cells_of", "derived_name", "engine_cells", "export_rows",
    "file_hash", "make_controller", "no_blocking_dialogs", "py_numeric_order", "qapp", "raw_name", "record", "run",
    "set_measure", "slow_ctas", "snapshot", "sort", "store_cells", "table_rows", "tables", "wait_for_job", "write_csv",
]

# id (text, unique), amount (numbers: ties in different forms, empties), word (text: case, accents, an astral
# character, punctuation, digits first, a cell of spaces, empties), code (numbers plus one word: a text column),
# day (ISO dates).
HEADERS_S = ["id", "amount", "word", "code", "day"]
ROWS_S: list[list[Any]] = [
    ["r01", "10", "pear", "3", "2026-03-01"],
    ["r02", "5", "Pear", "1", "2026-01-02"],
    ["r03", "5.0", "apple", "two", "2026-02-03"],
    ["r04", "05", "Äpfel", "2", "2026-01-04"],
    ["r05", "+5", "éclair", "", "2026-02-05"],
    ["r06", "-0", "zebra", "10", "2026-03-06"],
    ["r07", "0", "", "1", "2026-01-07"],
    ["r08", "", "\U0001F600smile", "4", "2026-02-08"],
    ["r09", "0.0", "   ", "5", "2026-03-09"],
    ["r10", ".5", "Apple", "6", "2026-01-10"],
    ["r11", "5.", "9lives", "7", "2026-02-11"],
    ["r12", "-3.25", "apple", "8", "2026-03-12"],
]


def sort(column: str, direction: str) -> dict[str, str]:
    return {"op": "sort_rows", "column": column, "direction": direction}


def cells_of(rows: list[list[Any]], headers: list[str] | None = None, source: list[str] | None = None) -> list[list[str]]:
    """The text cells of the rows, in the column order ``headers`` (default: every column)."""
    base = source or HEADERS_S
    order = headers or base
    return [[str(row[base.index(h)]) for h in order] for row in rows]


def engine_cells(rows: list[list[Any]], steps: list[dict[str, Any]], headers: list[str] | None = None) -> list[list[str]]:
    """What the in-memory engine gives for ``steps`` on the source rows (text cells, the empty text for a null)."""
    base = headers or HEADERS_S
    candidate = ImportCandidate("csv", list(base), [{h: str(v) for h, v in zip(base, row)} for row in rows], {}, [])
    result = apply_transformations(candidate, copy.deepcopy(steps))
    return [["" if row.get(h) is None else str(row.get(h)) for h in result.headers] for row in result.rows]


def store_cells(controller: Any) -> list[list[str]]:
    """Every cell of the open table in stored order, the empty text for a null."""
    return [["" if v is None else str(v) for v in row] for row in table_rows(controller)]


def py_numeric_order(rows: list[list[Any]], column: str, direction: str, headers: list[str] | None = None) -> list[list[Any]]:
    """The numeric order the engine documents: empty cells last in both directions in their own order, equal numbers
    keep their order in both directions (written independently with Decimal and a stable sort)."""
    base = headers or HEADERS_S
    index = base.index(column)
    full = [r for r in rows if str(r[index]) != ""]
    empty = [r for r in rows if str(r[index]) == ""]
    ordered = sorted(full, key=lambda r: Decimal(str(r[index]).strip()), reverse=direction == "desc")
    return ordered + empty
