"""Shared data and helpers for the convert-to-five-types tests through the controller (E2b-2b-2).

The convert runs on a real StudioController over a real imported CSV store project. The reference for every answer is
the in-memory engine itself (``apply_transformations`` on the same source rows and steps, cells written with the
engine's own ``cell_to_text``): its rows, or its own error. The plan, the facts and the store are never asked what the
answer should be.

The interruption helpers at the bottom (a user function that tells the test a statement is really running, a query
made slow, a counter of the tables the CREATE TABLE AS SELECT is asked to build) are copies of the ones in
tests/test_controller_store_date_failures.py, kept here so that no existing test file had to change.
"""

from __future__ import annotations

import copy
import threading
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import cell_to_text
from analytics_studio.store.duck_store import DuckStore
from analytics_studio.transformations import apply_transformations
from tests.store_convert_step_support import (
    FIXTURES,
    assert_unchanged,
    derived_name,
    make_controller,
    model_table,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    saved_types,
    set_measure,
    snapshot,
    store_cells,
    tables,
    wait_for_job,
    write_csv,
)

__all__ = [
    "ALREADY_CONVERTED", "BAD_VALUES", "CANCELED", "CHANGED", "DECIMAL_TEXT", "DEDUPE_TEXT", "FIXTURES", "FIVE",
    "HEADERS_K", "NUMERIC_TEXT", "ROWS_K", "assert_unchanged", "cells_text", "convert", "count_ctas",
    "derived_name", "engine_text", "engine_text_error", "engine_text_rows", "make_controller", "model_table",
    "no_blocking_dialogs", "qapp", "raw_name", "record", "register_signal", "run", "saved_types", "set_measure",
    "slow", "snapshot", "store_cells", "tables", "types_everywhere", "wait_for_job", "write_csv",
]

FIVE = ("date", "datetime", "whole_number", "decimal_number", "boolean")
# One column per type; every cell is in a form the store converts exactly (no blank, no junk), with the spellings that
# the conversion rewrites: padding spaces, a plus sign, leading zeros, "-0", a time on a date, a fraction, T or space.
HEADERS_K = ["id", "day", "stamp", "whole", "price", "flag", "word"]
ROWS_K: list[list[Any]] = [
    ["r01", "2026-01-05", "2026-01-05 10:00:30", " 10 ", "1.50", "true", "pear"],
    ["r02", " 2026-01-01", "2026-01-05T23:59:59", "+5", " -3.14", "False", "apple"],
    ["r03", "2026-02-02 10:30:00", "2026-01-05 10:00:30.500", "007", "  -0.5 ", "TRUE", "kiwi"],
    ["r04", "2026-03-03T23:59:59", "2026-02-02", "-0", " +2 ", "false", "fig"],
    ["r05", "2026-01-10", "2026-03-03 00:00:00", "3", "007", "  true ", "plum"],
    ["r06", "0009-06-01", "0009-06-01T23:59:30", "12", "0.00", "FALSE", "lime"],
    ["r07", "2026-06-30", "2026-06-30T12:00:00.123456", " 5", "10", "true", "nut"],
    ["r08", "2026-01-15", "2026-01-10 08:15", "8", "7.5", "false", "date"],
    ["r09", "2026-02-20", "2026-01-15 01:02:03", "-2", "-0.0", "True", "melon"],
    ["r10", "2026-03-01", "2026-02-20 13:14:15", "999999999999999999", "2.25", "false", "cherry"],
]
CHANGED = "Changed the type of {column!r} to {type}; {rows} rows left."
CANCELED = "Convert type canceled."
ALREADY_CONVERTED = "The column was already converted; converting it again is not available for store tables yet."
BAD_VALUES = "Converting a column that holds blank or unconvertible values is not available for store tables yet."
DEDUPE_TEXT = "Removing duplicates on a converted decimal column is not available for store tables yet."
NUMERIC_TEXT = (
    "A number comparison on a converted date, date and time or true/false column is not available for store "
    "tables yet; the engine would report an error for it."
)
DECIMAL_TEXT = DEDUPE_TEXT


def convert(controller: Any, source_id: str, column: str, type_name: str = "text") -> bool:
    """Run the convert command and wait for the job when it started."""
    return run(controller, "convertStoreColumnType", source_id, column, type_name)


def engine_text(rows: list[list[Any]], steps: list[dict[str, Any]], headers: list[str] | None = None) -> tuple[str, Any]:
    """What the in-memory engine gives for ``steps`` on the source rows: ("ok", cells as the engine's own text) or
    ("error", the exception)."""
    base = headers or HEADERS_K
    candidate = ImportCandidate("csv", list(base), [{h: str(v) for h, v in zip(base, row)} for row in rows], {}, [])
    try:
        result = apply_transformations(candidate, copy.deepcopy(steps))
    except Exception as exc:  # the engine's own error is the reference, whatever its type
        return "error", exc
    return "ok", [[cell_to_text(row.get(h)) for h in result.headers] for row in result.rows]


def engine_text_rows(rows: list[list[Any]], steps: list[dict[str, Any]], headers: list[str] | None = None,
                     ) -> list[list[str]]:
    kind, value = engine_text(rows, steps, headers)
    assert kind == "ok", f"the engine raised: {value!r}"
    return value


def engine_text_error(rows: list[list[Any]], steps: list[dict[str, Any]], headers: list[str] | None = None) -> str:
    kind, value = engine_text(rows, steps, headers)
    assert kind == "error", "the engine gave rows where an error was expected"
    return str(value)


def cells_text(rows: list[list[Any]], headers: list[str] | None = None) -> list[list[str]]:
    order = headers or HEADERS_K
    return [[str(row[HEADERS_K.index(h)]) for h in order] for row in rows]


def types_everywhere(controller: StudioController) -> list[dict[str, str]]:
    """The model types as the candidate, the store record and the model table say them."""
    return [
        dict(controller._active_store_candidate.model_types),
        dict(record(controller)["column_types"]),
        dict(model_table(controller._project)["column_types"]),
    ]


# ------------------------------------------------------------------ interruption helpers (copies, see the header)


def register_signal(controller: StudioController, running: threading.Event) -> None:
    """A user function that tells the test a statement is really executing (the technique of the CTAS tests)."""
    import pyarrow as pa

    def signal(values: "pa.Array") -> "pa.Array":
        running.set()
        return values

    controller._project_store.store._check_open().create_function(
        "pbi_signal", signal, ["BIGINT"], "BIGINT", type="arrow")


def slow(sql: str, rows: int = 1_500_000_000) -> str:
    """The query with a sub-query that keeps it busy for far longer than any test waits, unless it is interrupted."""
    return (f"SELECT * FROM ({sql}) q WHERE (SELECT sum(hash(a)::HUGEINT) + sum(pbi_signal(a % 2)) "
            f"FROM range({int(rows)}) r(a)) IS NOT NULL")


def count_ctas(patched: pytest.MonkeyPatch) -> list[str]:
    """Count the tables the CREATE TABLE AS SELECT is asked to build."""
    built: list[str] = []
    real = DuckStore.create_table_as_select

    def counting(self, name, select_sql, **kwargs):
        built.append(name)
        return real(self, name, select_sql, **kwargs)

    patched.setattr(DuckStore, "create_table_as_select", counting)
    return built
