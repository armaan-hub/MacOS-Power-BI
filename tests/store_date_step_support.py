"""Shared data and helpers for the date filter tests through the controller (E2a-2 slice S5b).

The six date filters run on a real StudioController over a real imported CSV store project. The reference for every
answer is the in-memory engine itself (``apply_transformations`` on the same source rows and steps): its rows, or its own
error. The plan, the facts and the store are never asked what the answer should be.
"""

from __future__ import annotations

import copy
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
    "DATE_OPERATORS", "DATE_PHRASES", "as_date", "FIXTURES", "HEADERS_D", "NAMED_REFUSALS", "ROWS_D", "VALUE_OPERATORS",
    "assert_unchanged", "cells_of", "date_filter", "derived_name", "engine_outcome", "export_rows", "file_hash",
    "filter_step", "make_controller", "no_blocking_dialogs", "qapp", "raw_name", "record", "run", "set_measure",
    "slow_ctas", "snapshot", "store_cells", "table_rows", "tables", "wait_for_job", "write_csv",
]

VALUE_OPERATORS = ["date_before", "date_after", "date_on_or_after", "date_on_or_before"]
DATE_OPERATORS = VALUE_OPERATORS + ["is_earliest", "is_latest"]
DATE_PHRASES = {
    "date_before": "is before", "date_after": "is after", "date_on_or_after": "is on or after",
    "date_on_or_before": "is on or before", "is_earliest": "is earliest", "is_latest": "is latest",
}
# The three named refusals the store may give where the engine succeeds (never where the engine differs).
NAMED_REFUSALS = (
    "The column holds dates in a form the store cannot compare exactly yet.",
    "The column holds dates in a form the store cannot pick the earliest or latest of exactly yet.",
    "The column holds too many dates in unusual forms for the store to check yet.",
)

# id (text); day (dates: ties, an empty cell, padding spaces, an invalid calendar day, year 1 and 9999); stamp
# (datetimes with a space or T, seconds or not, a plain date); fine (fractions of 3 and 6 digits, ties to the microsecond);
# tie (the earliest and the latest each appear three times, an empty cell); num (whole numbers: no date at all);
# word (text); aware (every non-empty cell has an offset or Z: time-zone-aware); mixed (naive and aware cells);
# odd (five compact dates and a week date: the engine reads them, the store cannot yet); bad (nothing parses). The app
# types id, word and bad as text; every other column is typed number, date or datetime (a text-typed column is refused
# for a date filter by the engine's type rule, so the tests that need the store path on one use ``as_date``).
HEADERS_D = ["id", "day", "stamp", "fine", "tie", "num", "word", "aware", "mixed", "odd", "bad"]
ROWS_D: list[list[Any]] = [
    ["r01", "2026-01-05", "2026-01-05 10:00", "2026-01-05 10:00:00.250", "2026-02-01", "5", "alpha",
     "2026-01-05T10:00:00+04:00", "2026-01-05 08:00", "2026-01-05", "x"],
    ["r02", "2026-01-01", "2026-01-05T09:30:15", "2026-01-05 10:00:00.250000", "2026-03-01", "10", "beta",
     "2026-01-05T11:00:00Z", "2026-01-05T10:00:00+00:00", "20260105", "not a date"],
    ["r03", "2026-02-02", "2026-01-04 23:59:59", "2026-01-05T10:00:00.123", "2026-01-15", "3", "gamma",
     "2026-01-06T00:00:00-05:00", "2026-01-06 12:00", "2026-W01-1", "13/01/2026"],
    ["r04", "", "", "", "2026-03-01", "", "delta", "", "", "", ""],
    ["r05", "2026-01-10", "2026-01-05 10:00:00", "2026-01-05 10:00:00.000001", "2026-01-15", "7", "epsilon",
     "2026-01-04T09:00:00+01:00", "2026-01-04 09:00", "20260107", "2026"],
    ["r06", " 2026-01-03 ", "2026-01-05 00:00", "2026-01-05 10:00:00.999999", "2026-02-20", "1", "zeta",
     "2026-01-05T10:00:00+04:00", "2026-01-05T10:00:00Z", "20260108", "tomorrow"],
    ["r07", "2026-01-05", "2026-01-06 00:00:01", "2026-01-05 10:00:00.123456", "", "2", "eta",
     "2026-01-03T23:00:00-02:00", "2026-01-03", "20260109", "x"],
    ["r08", "2025-12-31", "2026-01-05", "2026-01-05 10:00:00.123", "2026-03-01", "20", "theta",
     "2026-01-07T01:00:00+04:00", "2026-01-07 01:00", "20260110", "-"],
    ["r09", "2026-01-05", "2026-01-05 10:00:01", "2026-01-04 23:59:59.999", "2026-01-15", "30", "iota",
     "2026-01-02T12:00:00Z", "2026-01-02T12:00:00+03:00", "2026-01-11", "q"],
    ["r10", "2026-06-30", "2026-01-02 12:00", "2026-01-05 10:00:00.250", "2026-02-02", "4", "kappa",
     "2026-01-05T10:00:00+04:00", "2026-01-02 12:00", "2026-01-12", "x"],
    ["r11", "0001-01-01", "2026-01-05 10:00", "2026-01-06 00:00:00.000", "2026-02-03", "6", "lambda",
     "2026-01-01T00:00:00Z", "2026-01-01", "2026-01-13", "!"],
    ["r12", "9999-12-31", "2026-01-05 23:59", "2026-01-05 10:00:00.250000", "2026-02-04", "8", "mu",
     "2026-12-31T23:59:59-08:00", "2026-12-31 23:59", "2026-01-14", "?"],
]


def cells_of(rows: list[list[Any]], headers: list[str] | None = None) -> list[list[str]]:
    """The text cells of the rows, in the column order ``headers`` (default: every column)."""
    order = headers or HEADERS_D
    return [[str(row[HEADERS_D.index(h)]) for h in order] for row in rows]


def filter_step(column: str, operator: str, value: str = "") -> dict[str, str]:
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


def engine_outcome(rows: list[list[Any]], steps: list[dict[str, Any]], headers: list[str] | None = None) -> tuple[str, Any]:
    """What the in-memory engine gives for ``steps`` on the source rows: ("ok", text cells) or ("error", exception)."""
    base = headers or HEADERS_D
    candidate = ImportCandidate("csv", list(base), [{h: str(v) for h, v in zip(base, row)} for row in rows], {}, [])
    try:
        result = apply_transformations(candidate, copy.deepcopy(steps))
    except Exception as exc:  # the engine's own error is the reference, whatever its type
        return "error", exc
    return "ok", [["" if row.get(h) is None else str(row.get(h)) for h in result.headers] for row in result.rows]


def store_cells(controller: Any) -> list[list[str]]:
    """Every cell of the open table in stored order, the empty text for a null."""
    return [["" if v is None else str(v) for v in row] for row in table_rows(controller)]


def date_filter(controller: Any, source_id: str, column: str, operator: str, value: str = "") -> bool:
    """Run Filter rows with a date operator and wait for the job when it started."""
    return run(controller, "filterStoreRows", source_id, column, operator, value)


def as_date(controller: Any, *columns: str) -> None:
    """Give columns the model type "date" (the app types a column with an invalid or unreadable cell as text, and the
    engine's type rule refuses a date filter on a text column before any job). The tests that need the store path on such
    a column (cells the engine drops, a column with nothing readable) set the type here, as a typed-column slice will."""
    for column in columns:
        controller._active_store_candidate.model_types[column] = "date"
