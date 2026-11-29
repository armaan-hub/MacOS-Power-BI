"""Shared data and helpers for the numeric filter tests through the controller (E2a-2 part S2).

The four numeric filters run on a real StudioController over a real imported CSV store project. The expected rows are
computed here with Python's Decimal straight from the source cells, never from the plan, the facts or the store, so a
wrong row in the store shows as an AssertionError.
"""

from __future__ import annotations

import operator as _operator
from decimal import Decimal
from typing import Any, Callable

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
    "FIXTURES", "HEADERS_M", "NUMERIC_OPERATORS", "ROWS_M", "assert_unchanged", "cells_of", "derived_name",
    "export_rows", "file_hash", "make_controller", "no_blocking_dialogs", "numeric", "py_numeric", "qapp", "raw_name",
    "record", "run", "set_measure", "slow_ctas", "snapshot", "table_rows", "tables", "total_of", "wait_for_job",
    "write_csv",
]

NUMERIC_OPERATORS = ["greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"]
PHRASES = {
    "greater_than": "is greater than", "greater_than_or_equal": "is greater than or equal to",
    "less_than": "is less than", "less_than_or_equal": "is less than or equal to",
}
_COMPARE: dict[str, Callable[[Decimal, Decimal], bool]] = {
    "greater_than": _operator.gt, "greater_than_or_equal": _operator.ge,
    "less_than": _operator.lt, "less_than_or_equal": _operator.le,
}

# name (text), amount (plain numbers, one empty cell, equal numbers in other forms), when (dates), code (numbers with
# padding spaces: the engine strips them, so every filter value is compared as a number), word (text).
HEADERS_M = ["name", "amount", "when", "code", "word"]
ROWS_M: list[list[Any]] = [
    ["Ann", "10", "2026-01-01", " 5", "alpha"],
    ["Bob", "-3.5", "2026-01-02", "7 ", "beta"],
    ["Cy", "0", "2026-01-03", "12", "gamma"],
    ["Dee", "7", "2026-01-04", "", "delta"],
    ["Eve", "", "2026-01-05", "3", "epsilon"],
    ["Fay", "1.50", "2026-01-06", "100", "zeta"],
    ["Gus", "2", "2026-01-07", " 2.5", "eta"],
    ["Hal", "10.0", "2026-01-08", "0", "theta"],
    ["Ivy", "4.999999999999999999", "2026-01-09", "-1", "iota"],
    ["Jon", "100", "2026-01-10", "8", "kappa"],
    ["Kim", "-0.25", "2026-01-11", "9", "lambda"],
    ["Lee", "5", "2026-01-12", "4", "mu"],
]


def cells_of(rows: list[list[Any]], headers: list[str] | None = None) -> list[list[str]]:
    """The text cells of the rows, in the column order ``headers`` (default: every column)."""
    order = headers or HEADERS_M
    return [[str(row[HEADERS_M.index(h)]) for h in order] for row in rows]


def py_numeric(rows: list[list[Any]], column: str, operator: str, value: str) -> list[list[Any]]:
    """The rows a numeric filter keeps: an empty cell never matches, every other cell is read as a number (spaces
    around it are ignored) and compared exactly. A cell that is no number raises ValueError (the tests that expect
    this check the controller's text separately)."""
    index = HEADERS_M.index(column)
    limit = Decimal(value.strip())
    kept = []
    for row in rows:
        cell = str(row[index])
        if cell == "":
            continue
        if _COMPARE[operator](Decimal(cell.strip()), limit):
            kept.append(row)
    return kept


def total_of(rows: list[list[Any]], column: str = "amount") -> str:
    """What SUM(sales[column]) shows for these rows (the blank mark when nothing is left to add)."""
    index = HEADERS_M.index(column)
    cells = [Decimal(str(r[index]).strip()) for r in rows if str(r[index]) != ""]
    if not cells:
        return "—"
    total = sum(cells, Decimal(0))
    return format(total.normalize(), "f") if total != 0 else "0"


def numeric(controller: Any, source_id: str, column: str, operator: str, value: str) -> bool:
    """Run Filter rows with a numeric operator and wait for the job when it started."""
    return run(controller, "filterStoreRows", source_id, column, operator, value)
