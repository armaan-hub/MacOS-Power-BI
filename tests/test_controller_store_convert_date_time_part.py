"""Slice F1, updated in slice F2-2 (controller): a convert to DATE of a column with a time-part cell is refused by the
clean-only gate sentence (the engine fails the cell, so the plan writes an error cell and the gate refuses the column).

The job reads the facts and refuses: nothing is written (no table, no log entry, no type change). Date-only columns
convert, DATETIME still converts the time-part cells, and a refusal does not block a later clean convert.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    assert_unchanged,
    convert,
    engine_text_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    snapshot,
    store_cells,
    wait_for_job,
)

USED_FIXTURES = (qapp, no_blocking_dialogs)
TIME_PART_CELLS = [
    "2026-01-05 10:00",
    "2026-01-05 10:00:00",
    "2026-01-05T10:00:00",
    "2026-01-05 10:00:00.123",
    "2026-01-05T10:00:00.123",
    "2026-01-05 10:00:00.123456",
    "2026-01-05T10:00:00.123456",
    "2026-01-05 10:00:00.000",
]
HEADERS = ["id", "day", "clean"]


def _step(column: str, type_name: str) -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _rows(days: list[str], cleans: list[str] | None = None) -> list[list[Any]]:
    cleans = cleans or ["2026-01-05"] * len(days)
    return [[f"r{i}", day, clean] for i, (day, clean) in enumerate(zip(days, cleans))]


def _make(tmp_path: Path, rows: list[list[Any]]) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS, rows)


def _refused_in_the_job(controller: StudioController, sid: str, column: str, type_name: str, text: str) -> None:
    """The command starts, the job reads the facts and refuses: nothing is written."""
    before = snapshot(controller)
    undo_before = dict(controller._store_undo)
    assert controller.convertStoreColumnType(sid, column, type_name) is True
    wait_for_job(controller)
    assert controller.statusMessage == text, controller.statusMessage
    assert_unchanged(controller, before)
    assert controller._store_undo == undo_before
    assert "derived" not in record(controller)


STATUS_WITH_NULLS = (
    "Changed the type of 'day' to Date; {lost} of {total} values could not be converted and are now empty "
    "(forms that depend on a regional setting, such as 1.000,50 or 05/01/2026, are not converted yet); {rows} left."
)


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_date_convert_of_a_time_part_form_writes_null_with_the_status_suffix(tmp_path: Path, cell: str) -> None:
    # Plan 13.11 (option B): the engine's error cell is written as NULL; the gate no longer refuses it.
    # P1: one convertible cell is added so the column is not all-unconvertible (the refusal of a column where nothing converts)
    controller, sid = _make(tmp_path, _rows([cell, "2026-01-06"]))
    try:
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        assert controller.statusMessage == STATUS_WITH_NULLS.format(lost=1, total=2, rows="2 rows")
        assert table_rows(controller) == [["r0", None, "2026-01-05"], ["r1", "2026-01-06", "2026-01-05"]]
        assert controller._active_store_candidate.model_types["day"] == "date"
        assert record(controller)["derived"]["steps"] == [_step("day", "date")]
    finally:
        controller._close_project_store()


def test_a_date_only_column_converts_and_equals_the_engine(tmp_path: Path) -> None:
    rows = _rows(["2026-01-05", " 2026-01-06 ", "0001-01-01", "9999-12-31"])
    controller, sid = _make(tmp_path, rows)
    try:
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        assert store_cells(controller) == engine_text_rows(rows, [_step("day", "date")], HEADERS)
        assert controller.statusMessage == "Changed the type of 'day' to Date; 4 rows left."
        assert record(controller)["derived"]["steps"] == [_step("day", "date")]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_mixed_column_with_one_time_part_cell_keeps_the_other_cells_and_writes_one_null(tmp_path: Path, cell: str) -> None:
    controller, sid = _make(tmp_path, _rows(["2026-01-05", cell, "2026-01-07"]))
    try:
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        assert table_rows(controller) == [["r0", "2026-01-05", "2026-01-05"], ["r1", None, "2026-01-05"],
                                          ["r2", "2026-01-07", "2026-01-05"]]
        assert controller.statusMessage == STATUS_WITH_NULLS.format(lost=1, total=3, rows="3 rows")
    finally:
        controller._close_project_store()


def test_after_an_unconvertible_cell_a_clean_date_column_converts_without_the_suffix(tmp_path: Path) -> None:
    rows = _rows(["2026-01-05 10:00:00", "2026-01-06"], ["2026-01-05", "2026-01-06"])
    controller, sid = _make(tmp_path, rows)
    try:
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        assert convert(controller, sid, "clean", "date") is True, controller.statusMessage
        assert controller.statusMessage == "Changed the type of 'clean' to Date; 2 rows left."
        assert record(controller)["derived"]["steps"] == [_step("day", "date"), _step("clean", "date")]
        # the unconvertible day cell is NULL (kept apart from text), and the clean column equals its cells
        assert table_rows(controller) == [["r0", None, "2026-01-05"], ["r1", "2026-01-06", "2026-01-06"]]
    finally:
        controller._close_project_store()


def test_the_one_digit_month_control_writes_null_with_the_status_suffix(tmp_path: Path) -> None:
    # P1: one convertible cell is added (see the test above)
    controller, sid = _make(tmp_path, _rows(["2026-1-5 10:00", "2026-01-06"]))
    try:
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        assert table_rows(controller) == [["r0", None, "2026-01-05"], ["r1", "2026-01-06", "2026-01-05"]]
        assert controller.statusMessage == STATUS_WITH_NULLS.format(lost=1, total=2, rows="2 rows")
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("cell", TIME_PART_CELLS)
def test_a_time_part_column_converts_to_datetime_and_equals_the_engine(tmp_path: Path, cell: str) -> None:
    rows = _rows([cell, "2026-01-06"])
    controller, sid = _make(tmp_path, rows)
    try:
        assert convert(controller, sid, "day", "datetime") is True, controller.statusMessage
        assert store_cells(controller) == engine_text_rows(rows, [_step("day", "datetime")], HEADERS)
    finally:
        controller._close_project_store()
