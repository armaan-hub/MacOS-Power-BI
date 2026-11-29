"""Shared helpers for the "Undo last step" tests (E1c-1).

The helpers run the real StudioController on a real imported CSV store project. Nothing here replaces a rule of the
code under test; ``full_state`` reads the same places a user or the next command would read.
"""

from __future__ import annotations

import json
from typing import Any

from analytics_studio.controller import StudioController
from tests.store_column_step_support import (
    FIXTURES,
    HEADERS,
    ROWS,
    assert_unchanged,
    derived_name,
    duplicate,
    expected_cells,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    remove,
    rename,
    set_measure,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_columns, keep_top, remove_top, reopen

__all__ = [
    "FIXTURES", "GRID_ROWS", "HEADERS", "OPS", "ROWS", "assert_unchanged", "derived_name", "duplicate", "expected_cells",
    "full_state", "keep_columns", "keep_top", "make_controller", "move", "no_blocking_dialogs", "qapp", "raw_name",
    "record", "remove", "remove_top", "rename", "reopen", "set_measure", "snapshot", "table_rows", "tables",
    "wait_for_job", "grid_view_state", "undo", "UNDO_NONE",
]

GRID_ROWS = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 2001)]  # 2,000 rows: pages of 500
UNDO_NONE = "There is no step to undo."

# The seven store steps: name -> (run the step, the step dict recorded in store.derived.steps)
OPS: dict[str, Any] = {
    "remove_column": lambda c, s: remove(c, s, "region"),
    "rename_column": lambda c, s: rename(c, s, "region", "area"),
    "duplicate_column": lambda c, s: duplicate(c, s, "region", "area"),
    "reorder_columns": lambda c, s: move(c, s, "amount", "left"),
    "keep_columns": lambda c, s: keep_columns(c, s, ["id", "qty"]),
    "keep_top_rows": lambda c, s: keep_top(c, s, 1900),
    "remove_top_rows": lambda c, s: remove_top(c, s, 5),
}


def undo(controller: StudioController, source_id: str) -> bool:
    """Run the undo command (it runs on the UI thread and has no job to wait for)."""
    return controller.undoLastStoreStep(source_id)


def grid_view_state(controller: StudioController) -> dict[str, Any]:
    grid = controller._store_table_model
    return {
        "page": grid.currentPage,
        "pages": grid.pageCount,
        "total": grid._total_rows,
        "filtered": grid._filtered_rows,
        "sort": (grid.sortColumn, grid._sort_direction),
        "filters": {name: grid.columnFilter(name) for name in HEADERS + ["area"]},
        "first_rows": [dict(r) for r in grid._rows[:3]],
        "headers": list(grid._headers),
        "table": grid._table_name,
    }


def full_state(controller: StudioController) -> dict[str, Any]:
    """Everything an undo must give back: project (bookkeeping, steps, store record), candidate (headers, row count,
    types, stats), live headers, measures, dirty flag, the grid (page, filter, sort, rows) and every cell."""
    candidate = controller._active_store_candidate
    return {
        "project": json.dumps(controller._project, sort_keys=True, default=str),
        "candidate": candidate,
        "table": candidate.store_table,
        "cand_headers": list(candidate.headers),
        "row_count": candidate.row_count,
        "model_types": dict(candidate.model_types),
        "physical": list(candidate.physical_types),
        "stats": repr(candidate.stats),
        "headers": list(controller._headers),
        "measures": dict(controller._measure_values),
        "dirty": controller._dirty,
        "grid": grid_view_state(controller),
        "cells": table_rows(controller),
        "loaded": candidate is controller._loaded_candidates.get(candidate.source_id),
        "raw": candidate is controller._raw_candidates.get(candidate.source_id),
        "query": candidate is controller._query_candidates.get(candidate.source_id),
    }
