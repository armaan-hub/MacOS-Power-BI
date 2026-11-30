"""Shared data and helpers for the convert-to-text tests through the controller (E2b-1).

The convert runs on a real StudioController over a real imported CSV store project. The reference for every answer is
the in-memory engine itself (``apply_transformations`` on the same source rows and steps): its rows, or its own error.
The plan and the store are never asked what the answer should be.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.store_date_step_support import (
    FIXTURES,
    assert_unchanged,
    derived_name,
    engine_outcome,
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
    store_cells,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)

__all__ = [
    "ALREADY_TEXT", "CAP_TEXT", "CHANGED_TEXT", "FIXTURES", "HEADERS_C", "ROWS_C", "TYPED", "assert_unchanged",
    "cells_of", "convert", "derived_name", "engine_outcome", "export_rows", "file_hash", "make_controller",
    "model_table", "no_blocking_dialogs", "qapp", "raw_name", "record", "run", "saved_types", "set_measure",
    "slow_ctas", "snapshot", "step", "store_cells", "table_rows", "tables", "wait_for_job", "write_csv",
]

# id (text); amount (whole numbers, with spaces, a plus sign and an empty cell: the app types it number); day (dates);
# price (decimals); word (text with padding, a spaces-only cell and an empty cell); flag (booleans, mixed case).
HEADERS_C = ["id", "amount", "day", "price", "word", "flag"]
ROWS_C: list[list[Any]] = [
    ["r01", " 10 ", "2026-01-05", "1.50", "pear ", "true"],
    ["r02", "+5", "2026-01-01", "2.00", " Apple", "False"],
    ["r03", "7", "2026-02-02", "0.50", "kiwi", "TRUE"],
    ["r04", "", "2026-03-03", "", "fig", "false"],
    ["r05", "3", "2026-01-10", "3.25", "", "true"],
    ["r06", "12", "2026-01-05", "10", "date", "false"],
    ["r07", " 5", "2026-02-20", "7.5", "plum", "true"],
    ["r08", "8", "2026-03-01", "8", "  ", "true"],
    ["r09", "-2", "2026-01-15", "2.25", "lime", "false"],
    ["r10", "30", "2026-06-30", "4", "nut", "true"],
]
# The model type the app gives each column of the table above (the tests assert it before they rely on it).
TYPED = {"id": "text", "amount": "whole_number", "day": "date", "price": "decimal_number", "word": "text",
         "flag": "boolean"}
ALREADY_TEXT = "Column {column!r} is already text."
CHANGED_TEXT = "Changed the type of {column!r} to Text; {rows} rows left."
CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")


def step(column: str, type_name: str = "text") -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


def convert(controller: Any, source_id: str, column: str, type_name: str = "text") -> bool:
    """Run the convert command and wait for the job when it started."""
    return run(controller, "convertStoreColumnType", source_id, column, type_name)


def cells_of(rows: list[list[Any]], headers: list[str] | None = None) -> list[list[str]]:
    order = headers or HEADERS_C
    return [[str(row[HEADERS_C.index(h)]) for h in order] for row in rows]


def model_table(project: dict[str, Any]) -> dict[str, Any]:
    return project["model"]["tables"][0]


def saved_types(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """The two places a saved file keeps the model types of the one store table: (store record, model table)."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    return dict(saved["data_sources"][0]["store"]["column_types"]), dict(model_table(saved)["column_types"])
