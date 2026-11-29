"""Shared data and helpers for the value-step command tests (E2a-1 part B1).

The six commands (Filter rows, Remove duplicates, Remove blank rows, Trim Text, Clean Text, Replace Values) run on a real
StudioController over a real imported CSV store project. The expected cells here are computed in plain Python from the
source rows, never from the plan or the store, so a wrong cell in the store shows as an AssertionError.
"""

from __future__ import annotations

import unicodedata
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
    "COMMANDS", "COMMAND_IDS", "FIXTURES", "HEADERS_V", "ROWS_V", "assert_unchanged", "cells_of", "derived_name",
    "export_rows", "file_hash", "make_controller", "no_blocking_dialogs", "py_clean", "py_dedupe", "py_filter",
    "py_replace", "py_trim", "qapp", "raw_name", "record", "run", "set_measure", "slow_ctas", "snapshot",
    "table_rows", "tables", "wait_for_job", "write_csv", "qty_total",
]

# text, whole number, date, text. Case variants, padding, a control character, exact duplicates and an empty cell.
HEADERS_V = ["name", "qty", "day", "note"]
ROWS_V: list[list[Any]] = [
    [" Ann", 10, "2026-01-01", "a"],
    ["Ann", 10, "2026-01-01", "a"],
    ["ann", 20, "2026-01-02", "b"],
    ["Bob", 30, "2026-01-03", "bad\x01x"],
    ["Bob", 30, "2026-01-03", "bad\x01x"],
    ["Ann", 10, "2026-01-01", "a"],
    ["Cy ", 40, "2026-01-04", "c"],
    ["", 50, "2026-01-05", ""],
    ["Dee", 60, "2026-01-06", "d"],
    ["Bob ", 30, "2026-01-03", "x"],
]


def _text(row: list[Any]) -> list[str]:
    return [str(v) for v in row]


def py_filter(rows: list[list[Any]], column: str, operator: str, value: str) -> list[list[Any]]:
    """The rows a text filter keeps (case sensitive, no trimming; a CSV cell is never null, so is_null keeps nothing)."""
    index = HEADERS_V.index(column)
    tests: dict[str, Callable[[str], bool]] = {
        "equals": lambda s: s == value,
        "not_equals": lambda s: s != value,
        "contains": lambda s: value in s,
        "does_not_contain": lambda s: value not in s,
        "begins_with": lambda s: s.startswith(value),
        "does_not_begin_with": lambda s: not s.startswith(value),
        "ends_with": lambda s: s.endswith(value),
        "does_not_end_with": lambda s: not s.endswith(value),
        "is_blank": lambda s: s == "",
        "is_not_blank": lambda s: s != "",
        "is_null": lambda s: False,
        "is_not_null": lambda s: True,
    }
    return [row for row in rows if tests[operator](str(row[index]))]


def py_dedupe(rows: list[list[Any]], columns: list[str] | None = None) -> list[list[Any]]:
    """The first row of every distinct key (case, spacing and the empty text all count)."""
    indexes = [HEADERS_V.index(c) for c in columns] if columns else list(range(len(HEADERS_V)))
    seen: set[tuple[str, ...]] = set()
    kept = []
    for row in rows:
        key = tuple(str(row[i]) for i in indexes)
        if key not in seen:
            seen.add(key)
            kept.append(row)
    return kept


def _map_column(rows: list[list[Any]], column: str, change: Callable[[str], str]) -> list[list[Any]]:
    index = HEADERS_V.index(column)
    return [[change(str(v)) if i == index else v for i, v in enumerate(row)] for row in rows]


def py_trim(rows: list[list[Any]], column: str) -> list[list[Any]]:
    return _map_column(rows, column, lambda s: s.strip())


def py_clean(rows: list[list[Any]], column: str) -> list[list[Any]]:
    return _map_column(rows, column, lambda s: "".join(c for c in s if unicodedata.category(c) != "Cc"))


def py_replace(rows: list[list[Any]], column: str, search: str, replacement: str) -> list[list[Any]]:
    return _map_column(rows, column, lambda s: replacement if s == search else s)


def cells_of(rows: list[list[Any]], headers: list[str] | None = None) -> list[list[str]]:
    """The text cells of the rows, in the column order ``headers`` (default: every column)."""
    order = headers or HEADERS_V
    return [[str(row[HEADERS_V.index(h)]) for h in order] for row in rows]


def qty_total(rows: list[list[Any]]) -> str:
    """What SUM(qty) shows for these rows: the sum, or the blank mark when there are no rows (SUM of nothing is blank)."""
    return str(sum(int(r[1]) for r in rows)) if rows else "—"


# One entry per command on the default table: how to run it, the step it records, the rows it leaves, the texts.
COMMANDS: dict[str, dict[str, Any]] = {
    "filter": {
        "run": lambda c, sid: run(c, "filterStoreRows", sid, "name", "contains", "n"),
        "start": lambda c, sid: c.filterStoreRows(sid, "name", "contains", "n"),
        "again": lambda c, sid: c.filterStoreRows(sid, "name", "contains", "A"),
        "step": {"op": "filter_rows", "column": "name", "operator": "contains", "value": "n"},
        "rows": py_filter(ROWS_V, "name", "contains", "n"),
        "name": "Filter rows",
        "status": "Filtered rows where 'name' contains 'n'; removed 6 rows; 4 rows left.",
        "canceled": "Filter rows canceled.",
        "failed": "Could not filter the rows. The table was not changed.",
        "failed_prefix": "Could not filter the rows",
        "disk": "Not enough free disk space to filter the rows.",
    },
    "duplicates": {
        "run": lambda c, sid: run(c, "removeStoreDuplicates", sid, []),
        "start": lambda c, sid: c.removeStoreDuplicates(sid, []),
        "again": lambda c, sid: c.removeStoreDuplicates(sid, ["name"]),
        "step": {"op": "remove_duplicates"},
        "rows": py_dedupe(ROWS_V),
        "name": "Remove duplicates",
        "status": "Removed 2 duplicate rows; 8 rows left.",
        "canceled": "Remove duplicates canceled.",
        "failed": "Could not remove the duplicate rows. The table was not changed.",
        "failed_prefix": "Could not remove the duplicate rows",
        "disk": "Not enough free disk space to remove the duplicate rows.",
    },
    "blank": {
        "run": lambda c, sid: run(c, "removeStoreBlankRows", sid),
        "start": lambda c, sid: c.removeStoreBlankRows(sid),
        "again": lambda c, sid: c.removeStoreBlankRows(sid),
        "step": {"op": "remove_blank_rows"},
        "rows": ROWS_V,  # the source has no all-empty row (the import drops them): nothing is removed
        "name": "Remove blank rows",
        "status": "Removed 0 blank rows; 10 rows left.",
        "canceled": "Remove blank rows canceled.",
        "failed": "Could not remove the blank rows. The table was not changed.",
        "failed_prefix": "Could not remove the blank rows",
        "disk": "Not enough free disk space to remove the blank rows.",
    },
    "trim": {
        "run": lambda c, sid: run(c, "trimStoreColumn", sid, "name"),
        "start": lambda c, sid: c.trimStoreColumn(sid, "name"),
        "again": lambda c, sid: c.trimStoreColumn(sid, "note"),
        "step": {"op": "trim_text", "column": "name"},
        "rows": py_trim(ROWS_V, "name"),
        "name": "Trim Text",
        "status": "Trimmed spaces in column 'name': 4 columns, 10 rows.",
        "canceled": "Trim Text canceled.",
        "failed": "Could not trim the column. The table was not changed.",
        "failed_prefix": "Could not trim the column",
        "disk": "Not enough free disk space to trim the column.",
    },
    "clean": {
        "run": lambda c, sid: run(c, "cleanStoreColumn", sid, "note"),
        "start": lambda c, sid: c.cleanStoreColumn(sid, "note"),
        "again": lambda c, sid: c.cleanStoreColumn(sid, "name"),
        "step": {"op": "clean_text", "column": "note"},
        "rows": py_clean(ROWS_V, "note"),
        "name": "Clean Text",
        "status": "Cleaned column 'note': 4 columns, 10 rows.",
        "canceled": "Clean Text canceled.",
        "failed": "Could not clean the column. The table was not changed.",
        "failed_prefix": "Could not clean the column",
        "disk": "Not enough free disk space to clean the column.",
    },
    "replace": {
        "run": lambda c, sid: run(c, "replaceStoreValue", sid, "name", "Bob", "Rob"),
        "start": lambda c, sid: c.replaceStoreValue(sid, "name", "Bob", "Rob"),
        "again": lambda c, sid: c.replaceStoreValue(sid, "name", "Ann", "Anne"),
        "step": {"op": "replace_value", "column": "name", "value": "Bob", "replacement": "Rob"},
        "rows": py_replace(ROWS_V, "name", "Bob", "Rob"),
        "name": "Replace Values",
        "status": "Replaced 'Bob' with 'Rob' in column 'name': 4 columns, 10 rows.",
        "canceled": "Replace Values canceled.",
        "failed": "Could not replace the values. The table was not changed.",
        "failed_prefix": "Could not replace the values",
        "disk": "Not enough free disk space to replace the values.",
    },
}
COMMAND_IDS = list(COMMANDS)
