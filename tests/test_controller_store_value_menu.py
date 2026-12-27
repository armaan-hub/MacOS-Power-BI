"""E2a-1 part B2: the grid header menu entries of the six value steps (Filter rows, Remove duplicates, Remove blank
rows, Trim text, Clean text, Replace values) in the real window.

They show only where "Remove column" shows (a CSV table held in the large-data store), run the real controller
commands for the clicked column and keep "Undo last step" last. The two dialogs are tested in
tests/test_controller_store_value_dialogs.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_value_menu_support import (
    FIXTURES,
    HEADERS_V,
    NAMES,
    POSITIONS,
    ROWS_V,
    TEXTS,
    Window,
    cells_of,
    child,
    count_rows,
    finish,
    item,
    make_controller,
    no_blocking_dialogs,
    no_modal_window_left,
    open_menu,
    qapp,
    record,
    set_measure,
    status_bar_shows,
    table_rows,
    trigger,
    wait_for_job,
    write_csv,
)
from tests.store_value_step_support import py_clean, py_dedupe, py_trim, qty_total

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

OLD_ITEMS = ["Remove column", "Rename column…", "Duplicate column…", "Move left", "Move right",
             "Keep only this column", "Keep top rows…", "Remove top rows…"]
NEW_ITEMS = [TEXTS[k] for k in ("filter", "duplicates", "duplicates_by_column", "blank", "trim", "clean", "replace", "sort")]
CLEAN_REFUSAL = "Clean Text requires a text-typed column. Place it before a type conversion."
TRIM_REFUSAL = ("Trim text works on text. Power BI gives an error for every value of column 'qty', which is not a text "
                "column. Change its type to Text first.")


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Count", "COUNTROWS(sales) + 0")
    set_measure(controller, "Qty Total", "SUM(sales[qty])")


def _after_wait(window: Window, controller: StudioController) -> None:
    wait_for_job(controller)
    window.process()


# ------------------------------------------------------------------------------------------ where the entries show


def test_the_entries_show_after_remove_top_rows_with_undo_last_in_the_menu_of_a_store_csv_table(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        open_menu(window, 1)
        for position, text in enumerate(OLD_ITEMS + NEW_ITEMS):
            assert item(window, 1, position, "text") == text
            assert item(window, 1, position, "visible") is True
            assert item(window, 1, position, "height") > 0
        for key in NAMES:
            assert item(window, 1, POSITIONS[key], "objectName") == f"dataColumn{NAMES[key]}_1"
        # Undo stays last; with no step made it is hidden.
        assert item(window, 1, POSITIONS["undo"], "text") == "Undo last step"
        assert item(window, 1, POSITIONS["undo"], "visible") is False
        assert window.in_header(1, "headerColumnMenu.count") == len(OLD_ITEMS) + len(NEW_ITEMS) + 4  # UX21.A2: Fill down, Fill up before it
    finally:
        finish(window, controller)


def test_the_entries_are_hidden_for_an_in_memory_table_and_refuse_by_name(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        for key in NEW_ITEMS:
            position = len(OLD_ITEMS) + NEW_ITEMS.index(key)
            assert item(window, 0, position, "text") == key
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
        before = controller._project["data_sources"][0]
        expected = {
            "duplicates": "Remove duplicates is available only for large-data tables imported from CSV.",
            "blank": "Remove blank rows is available only for large-data tables imported from CSV.",
            "trim": "Trim text is available only for large-data tables imported from CSV.",
            "clean": "Clean text is available only for large-data tables imported from CSV.",
        }
        for key, text in expected.items():
            trigger(window, 0, key, open_first=False)
            assert controller.statusMessage == text
            assert controller._project["data_sources"][0] is before
        assert "derived" not in (before.get("store") or {})
        assert child(window, "dataViewFilterRowsDialog").property("visible") is False
        assert child(window, "dataViewReplaceValueDialog").property("visible") is False
    finally:
        finish(window, controller)


def test_the_entries_are_hidden_for_a_parquet_store_table(tmp_path: Path) -> None:
    import duckdb

    path = tmp_path / "p.parquet"
    connection = duckdb.connect()
    connection.execute(f"COPY (SELECT 1 AS a, 'x' AS b UNION ALL SELECT 2, 'y') TO '{path}' (FORMAT parquet)")
    connection.close()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._import_large(path, {"kind": "parquet", "options": {}}) is True
    wait_for_job(controller)
    window = Window(controller)
    try:
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        for position in range(len(OLD_ITEMS), len(OLD_ITEMS) + len(NEW_ITEMS)):
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ the entries without a dialog


CASES = {
    "duplicates": (1, py_dedupe(ROWS_V), "Removed 2 duplicate rows; 8 rows left.", {"op": "remove_duplicates"}),
    "duplicates_by_column": (3, py_dedupe(ROWS_V, ["note"]), "Removed 3 duplicate rows; 7 rows left.",
                             {"op": "remove_duplicates", "columns": ["note"]}),
    "trim": (0, py_trim(ROWS_V, "name"), "Trimmed spaces in column 'name': 4 columns, 10 rows.",
             {"op": "trim_text", "column": "name"}),
    "clean": (3, py_clean(ROWS_V, "note"), "Cleaned column 'note': 4 columns, 10 rows.",
              {"op": "clean_text", "column": "note"}),
}


@pytest.mark.parametrize("key", list(CASES))
def test_a_dialog_less_entry_runs_its_command_for_the_clicked_column(tmp_path: Path, key: str) -> None:
    index, rows, status, step = CASES[key]
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _measures(controller)
        assert table_rows(controller) == cells_of(ROWS_V)
        window.right_click_header(index)
        trigger(window, index, key)
        _after_wait(window, controller)
        assert controller.statusMessage == status
        assert record(controller)["derived"]["steps"] == [step]
        assert table_rows(controller) == cells_of(rows)
        assert count_rows(controller) == len(rows) == controller.rowCount
        assert controller._measure_values["Count"] == str(len(rows))
        assert controller._measure_values["Qty Total"] == qty_total(rows)
        assert controller.dirty is True
        assert no_modal_window_left(window)
        assert status_bar_shows(window, status)
    finally:
        finish(window, controller)


def test_remove_duplicates_by_this_column_sends_only_the_clicked_column(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        window.right_click_header(2)  # "day"
        trigger(window, 2, "duplicates_by_column")
        _after_wait(window, controller)
        assert record(controller)["derived"]["steps"] == [{"op": "remove_duplicates", "columns": ["day"]}]
        assert table_rows(controller) == cells_of(py_dedupe(ROWS_V, ["day"]))
        assert count_rows(controller) == len(py_dedupe(ROWS_V, ["day"])) == 6
        assert controller.statusMessage == "Removed 4 duplicate rows; 6 rows left."
    finally:
        finish(window, controller)


def test_remove_blank_rows_through_the_menu_after_trimming_two_columns_through_the_menu(tmp_path: Path) -> None:
    headers = ["a", "b"]
    rows = [["x", "y"], [" ", " "], ["z", "w"], ["  ", "\t"]]
    controller, _sid = make_controller(tmp_path, headers, rows)
    window = Window(controller)
    try:
        for index in (0, 1):
            window.right_click_header(index)
            trigger(window, index, "trim")
            _after_wait(window, controller)
        assert controller.statusMessage == "Trimmed spaces in column 'b': 2 columns, 4 rows."
        window.right_click_header(0)
        trigger(window, 0, "blank")
        _after_wait(window, controller)
        assert controller.statusMessage == "Removed 2 blank rows; 2 rows left."
        assert table_rows(controller) == [["x", "y"], ["z", "w"]]
        assert [s["op"] for s in record(controller)["derived"]["steps"]] == ["trim_text", "trim_text", "remove_blank_rows"]
        assert count_rows(controller) == 2
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ refusals reach the user


@pytest.mark.parametrize("key, column, text", [
    ("clean", 1, CLEAN_REFUSAL),
    ("clean", 2, CLEAN_REFUSAL),
    ("trim", 1, TRIM_REFUSAL),
    ("trim", 2, TRIM_REFUSAL.replace("'qty'", "'day'")),
])
def test_a_refusal_of_a_dialog_less_entry_shows_in_the_status_line_of_the_window(
        tmp_path: Path, key: str, column: int, text: str) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        dirty_before = controller.dirty
        window.right_click_header(column)
        trigger(window, column, key)
        window.process()
        assert controller.statusMessage == text
        assert status_bar_shows(window, text), "the refusal must be visible in the real window, not only in statusMessage"
        assert "derived" not in record(controller)
        assert table_rows(controller) == cells_of(ROWS_V)
        assert controller._large_import_job is None
        assert controller.dirty is dirty_before
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ undo stays last and works


@pytest.mark.parametrize("key", ["duplicates", "duplicates_by_column", "blank", "trim", "clean"])
def test_undo_is_still_the_last_entry_and_takes_back_a_dialog_less_step(tmp_path: Path, key: str) -> None:
    index = {"trim": 0, "clean": 3}.get(key, 0)
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _measures(controller)
        window.right_click_header(index)
        trigger(window, index, key)
        _after_wait(window, controller)
        assert "derived" in record(controller)
        changed = table_rows(controller)
        # The entry shows the step and is the last one of the menu.
        window.right_click_header(index)
        window.wait_header(index, f"headerColumnMenu.itemAt({POSITIONS['undo']}).height > 0", True)
        assert str(item(window, index, POSITIONS["undo"], "text")).startswith("Undo last step: ")
        assert item(window, index, POSITIONS["undo"], "visible") is True
        assert window.in_header(index, "headerColumnMenu.count") == POSITIONS["undo"] + 1
        assert item(window, index, POSITIONS["undo"], "objectName") == f"dataColumnUndoLastStep_{index}"
        trigger(window, index, "undo")
        window.process()
        assert table_rows(controller) == cells_of(ROWS_V)
        assert changed != table_rows(controller) or key == "blank"
        assert controller._measure_values["Count"] == str(len(ROWS_V))
        assert controller._measure_values["Qty Total"] == qty_total(ROWS_V)
        assert record(controller).get("derived", {}).get("steps", []) == []
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ state between menus


def test_two_menus_in_a_row_use_their_own_column(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        window.right_click_header(0)
        trigger(window, 0, "trim")
        _after_wait(window, controller)
        window.right_click_header(3)
        trigger(window, 3, "clean")
        _after_wait(window, controller)
        window.right_click_header(3)
        trigger(window, 3, "duplicates_by_column")
        _after_wait(window, controller)
        steps = record(controller)["derived"]["steps"]
        assert steps == [{"op": "trim_text", "column": "name"}, {"op": "clean_text", "column": "note"},
                         {"op": "remove_duplicates", "columns": ["note"]}]
        expected = py_dedupe(py_clean(py_trim(ROWS_V, "name"), "note"), ["note"])
        assert table_rows(controller) == cells_of(expected)
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_the_entries_act_on_the_table_the_grid_shows_not_on_a_store_table_beside_it(tmp_path: Path) -> None:
    controller, store_id = make_controller(tmp_path, HEADERS_V, ROWS_V, stem="sales")
    small = write_csv(tmp_path / "other.csv", ["name", "qty"], [["p ", 1], ["q", 2], ["q", 2]])
    assert controller._commit_import(small, parse_file(small)) is True
    small_id = controller._active_source_id
    assert small_id != store_id and controller._active_store_candidate is None
    window = Window(controller)
    try:
        # The grid shows the in-memory table: the entries are hidden, the commands refuse and the store table stays.
        window.right_click_header(0)
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert item(window, 0, POSITIONS["duplicates"], "visible") is False
        for key, text in (("duplicates", "Remove duplicates"), ("trim", "Trim text"), ("blank", "Remove blank rows")):
            trigger(window, 0, key, open_first=False)
            assert controller.statusMessage == f"{text} is available only for large-data tables imported from CSV."
        sources = {s["id"]: s for s in controller._project["data_sources"]}
        assert "derived" not in sources[store_id]["store"]
        assert sources[store_id]["store"]["row_count"] == len(ROWS_V)
        # Select the store table: the same entries now act on it, and only on it.
        assert controller.selectTable(store_id) is True
        window.process()
        window.right_click_header(0)
        trigger(window, 0, "duplicates")
        _after_wait(window, controller)
        sources = {s["id"]: s for s in controller._project["data_sources"]}
        assert sources[store_id]["store"]["derived"]["steps"] == [{"op": "remove_duplicates"}]
        assert controller._active_store_candidate.row_count == len(py_dedupe(ROWS_V))
        assert controller._active_store_candidate.source_id == store_id
    finally:
        finish(window, controller)
