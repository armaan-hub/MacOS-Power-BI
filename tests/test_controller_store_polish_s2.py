"""E2a-2 S2, Part 4: three small items queued from the review of the value-step menu.

1. A status text names a command the way the menu does ("Trim text", "Clean text", "Replace values").
2. Enter in the Replace dialog's "Value to find" field submits the dialog.
3. The grid's quick filter stays on after a step that changes the rows, so the status text says so (behaviour itself is
   unchanged): only when a grid filter is on, and only for the steps that change the rows.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests.store_numeric_step_support import numeric
from tests.store_value_menu_support import (
    FIXTURES,
    HEADERS_V,
    POSITIONS,
    ROWS_V,
    TEXTS,
    Window,
    cells_of,
    child,
    finish,
    make_controller,
    no_blocking_dialogs,
    open_menu,
    qapp,
    record,
    table_rows,
    trigger,
    type_into,
    visible,
    wait_for_job,
)
from tests.store_value_step_support import py_replace, run
from tests.test_controller_store_keep_rows import keep_top, remove_top

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
GRID_FILTER_NOTE = "A grid filter is still on; use Clear filter on the filtered column to see all rows."


# ------------------------------------------------------------------ 1. the menu's capitalisation


@pytest.mark.parametrize("kind,call,menu_key,menu_text,command", [
    ("trim_text", lambda c, sid: c.trimStoreColumn(sid, "qty"), "trim", "Trim text", "Trim text"),
    ("clean_text", lambda c, sid: c.cleanStoreColumn(sid, "qty"), "clean", "Clean text", "Clean text"),
    ("replace_value", lambda c, sid: c.replaceStoreValue(sid, "qty", "1", "2"), "replace", "Replace values…",
     "Replace values"),
])
def test_the_refusal_text_names_the_command_as_the_menu_does(tmp_path: Path, kind, call, menu_key, menu_text, command) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        open_menu(window, 0)
        assert window.in_header(0, f"headerColumnMenu.itemAt({POSITIONS[menu_key]}).text") == menu_text
        assert TEXTS[menu_key] == menu_text
        assert call(controller, sid) is False
        if kind == "clean_text":
            assert controller.statusMessage == "Clean Text requires a text-typed column. Place it before a type conversion."
        elif kind == "trim_text":
            assert controller.statusMessage == (
                f"{command} works on text. Power BI gives an error for every value of column 'qty', which is not a text "
                "column. Change its type to Text first.")
        else:
            assert controller.statusMessage == (
                f"{command} on a column that is not text is coming later. Column 'qty' is not a text column.")
    finally:
        finish(window, controller)


@pytest.mark.parametrize("call,text", [
    (lambda c, sid: c.trimStoreColumn(sid, "name"), "Trim text canceled."),
    (lambda c, sid: c.cleanStoreColumn(sid, "note"), "Clean text canceled."),
    (lambda c, sid: c.replaceStoreValue(sid, "name", "Bob", "Rob"), "Replace values canceled."),
])
def test_the_canceled_text_names_the_command_as_the_menu_does(tmp_path: Path, monkeypatch, call, text) -> None:
    from analytics_studio.store.duck_store import DuckStore

    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        real = DuckStore.create_table_as_select

        def cancelling(self, name, select_sql, *, expected_headers, cancel_event=None):
            controller._project_store.request_cancel()
            return real(self, name, select_sql, expected_headers=expected_headers, cancel_event=cancel_event)

        monkeypatch.setattr(DuckStore, "create_table_as_select", cancelling)
        assert call(controller, sid) is True
        wait_for_job(controller)
        assert controller.statusMessage == text
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 2. Enter in "Value to find"


def test_the_enter_key_in_the_value_to_find_field_submits_the_replace_dialog(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        window.right_click_header(0)
        trigger(window, 0, "replace")
        assert visible(window, "dataViewReplaceValueDialog")
        type_into(window, "dataViewReplaceValueFind", "Bob")
        child(window, "dataViewReplaceValueWith").setProperty("text", "Rob")
        child(window, "dataViewReplaceValueFind").forceActiveFocus()
        window.process()
        QTest.keyClick(window.window, Qt.Key.Key_Return)
        wait_for_job(controller)
        window.process()
        assert visible(window, "dataViewReplaceValueDialog") is False
        assert record(controller)["derived"]["steps"] == [
            {"op": "replace_value", "column": "name", "value": "Bob", "replacement": "Rob"}]
        assert table_rows(controller) == cells_of(py_replace(ROWS_V, "name", "Bob", "Rob"))
    finally:
        finish(window, controller)


# ------------------------------------------------------------------ 3. the grid's quick filter


def _grid_filter(controller, column: str, operator: str, value: str) -> None:
    grid = controller._store_table_model
    grid.setColumnFilter(column, operator, value)
    assert list(grid.activeFilterColumns) == [column]


def _row_steps(controller, sid):
    return {
        "filter": lambda: run(controller, "filterStoreRows", sid, "name", "not_equals", "Dee"),
        "numeric": lambda: numeric(controller, sid, "qty", "greater_than", "10"),
        "duplicates": lambda: run(controller, "removeStoreDuplicates", sid, ["name"]),
        "blank": lambda: run(controller, "removeStoreBlankRows", sid),
        "keep": lambda: keep_top(controller, sid, 8),
        "remove_top": lambda: remove_top(controller, sid, 2),
    }


@pytest.mark.parametrize("step", ["filter", "numeric", "duplicates", "keep", "remove_top"])  # "blank" removes 0 rows here
def test_a_row_changing_step_says_a_grid_filter_is_still_on(tmp_path: Path, step: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _grid_filter(controller, "note", "equals", "a")
        before_filters = controller._store_table_model.columnFilter("note")
        assert _row_steps(controller, sid)[step]() is True, controller.statusMessage
        assert GRID_FILTER_NOTE in controller.statusMessage
        assert controller.statusMessage.index(GRID_FILTER_NOTE) > 0
        assert list(controller._store_table_model.activeFilterColumns) == ["note"], "the behaviour is unchanged"
        assert controller._store_table_model.columnFilter("note") == before_filters
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("step", ["filter", "numeric", "duplicates", "blank", "keep", "remove_top"])
def test_without_a_grid_filter_the_status_text_has_no_such_sentence(tmp_path: Path, step: str) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        assert list(controller._store_table_model.activeFilterColumns) == []
        assert _row_steps(controller, sid)[step]() is True, controller.statusMessage
        assert "grid filter" not in controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("call", [
    lambda c, sid: run(c, "trimStoreColumn", sid, "name"),
    lambda c, sid: run(c, "cleanStoreColumn", sid, "note"),
    lambda c, sid: run(c, "replaceStoreValue", sid, "name", "Bob", "Rob"),
    lambda c, sid: run(c, "renameStoreColumn", sid, "note", "memo"),
])
def test_a_step_that_keeps_every_row_does_not_say_it(tmp_path: Path, call) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _grid_filter(controller, "day", "equals", "2026-01-01")
        assert call(controller, sid) is True, controller.statusMessage
        assert "grid filter" not in controller.statusMessage
    finally:
        controller._close_project_store()


def test_the_sentence_comes_before_the_undo_hint_and_the_cleared_filter_note_is_unchanged(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _grid_filter(controller, "note", "equals", "a")
        assert run(controller, "filterStoreRows", sid, "name", "contains", "n") is True
        text = controller.statusMessage
        assert text.startswith("Filtered rows where 'name' contains 'n'; removed 6 rows; 4 rows left. " + GRID_FILTER_NOTE)
    finally:
        controller._close_project_store()


def test_removing_the_filtered_column_clears_its_filter_and_the_sentence_is_not_needed(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        _grid_filter(controller, "note", "equals", "a")
        assert run(controller, "removeStoreColumn", sid, "note") is True
        assert "grid filter" not in controller.statusMessage
        assert "The filter on 'note' was cleared." in controller.statusMessage
    finally:
        controller._close_project_store()
