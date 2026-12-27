"""UX22.A4 OI-317: Trim and Clean on a large number / date / true-false column stay refused (no cell, no step),
Trim says what to do, and Trim after a change to Text gives the plain-Python result."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tests.store_value_menu_support import (
    FIXTURES, Window, cells_of, click, finish, make_controller, no_blocking_dialogs, qapp, record, table_rows,
    text_of, trigger, type_into, wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
HEADERS = ["name", "qty", "day", "flag"]
ROWS = [[f" n{i} ", str(i * 3), f"2026-01-{i % 9 + 1:02d}", "true" if i % 2 else "false"] for i in range(12)]


def _trim_text(column):
    return (f"Trim text works on text. Power BI gives an error for every value of column {column!r}, which is not a "
            "text column. Change its type to Text first.")


@pytest.mark.parametrize("column", ["qty", "day", "flag"])
def test_refused_at_the_menu_and_the_dialog_with_no_cell_changed_and_no_step(tmp_path: Path, column: str) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS, ROWS)
    index = HEADERS.index(column)
    window = Window(controller)
    try:
        before = table_rows(controller)
        for key, want in (("trim", _trim_text(column)), ("clean", "Clean Text requires a text-typed column")):
            window.right_click_header(index)
            trigger(window, index, key)
            window.process()
            assert controller.statusMessage.startswith(want), controller.statusMessage
        assert "derived" not in record(controller) and table_rows(controller) == before
        assert controller._large_import_job is None
    finally:
        finish(window, controller)


@pytest.mark.parametrize("column", ["qty", "day", "flag"])
def test_trim_after_a_change_to_text(tmp_path: Path, column: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS, ROWS)
    try:
        assert controller.convertStoreColumnType(sid, column, "text"), controller.statusMessage
        wait_for_job(controller)
        assert controller.trimStoreColumn(sid, column), controller.statusMessage
        wait_for_job(controller)
        index = HEADERS.index(column)
        def cell(v):
            if column != "day":
                return str(v).strip()
            day = date.fromisoformat(v)  # Text of a date is the en-US text (saved answer c0537)
            return f"{day.month}/{day.day}/{day.year}"

        want = [[cell(v) if n == index else v for n, v in enumerate(row)] for row in ROWS]
        assert table_rows(controller) == want
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("column,search,new,cell", [
    ("qty", "3", "1", "1"), ("day", "2026-01-02", "2026-03-04", "2026-03-04"), ("flag", "false", "true", "TRUE"),
])
def test_replace_on_a_typed_column_replaces_the_values(tmp_path: Path, column: str, search, new, cell) -> None:
    """Plan section 36.4 (UX25.A2 OI-627): lifted; the expected rows are plain Python."""
    controller, _sid = make_controller(tmp_path, HEADERS, ROWS)
    index = HEADERS.index(column)
    window = Window(controller)
    try:
        window.right_click_header(index)
        trigger(window, index, "replace")
        type_into(window, "dataViewReplaceValueFind", search)
        type_into(window, "dataViewReplaceValueWith", new)
        click(window, "dataViewReplaceValueOk")
        wait_for_job(controller)
        window.process()
        want = [[cell if n == index and v.lower() == search.lower() else v for n, v in enumerate(row)] for row in ROWS]
        got = [[str(v).upper() if column == "flag" and n == index else v for n, v in enumerate(row)]
               for row in table_rows(controller)]
        if column == "flag":
            want = [[v.upper() if n == index else v for n, v in enumerate(row)] for row in want]
        assert got == want
    finally:
        finish(window, controller)
