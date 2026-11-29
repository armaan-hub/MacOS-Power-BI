"""E1a-2: the grid header menu entries "Rename column...", "Duplicate column...", "Move left" and "Move right".

The entries show only where "Remove column" shows (a CSV table held in the large-data store) and are hidden for an
in-memory table and a Parquet store table. Triggering them runs the real controller commands in the real window.
"""

from __future__ import annotations

from pathlib import Path

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_column_step_support import (
    FIXTURES,
    ROWS,
    expected_cells,
    HEADERS,
    make_controller,
    no_blocking_dialogs,
    qapp,
    table_rows,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

ITEMS = ["Remove column", "Rename column…", "Duplicate column…", "Move left", "Move right"]


def item(window: Window, index: int, position: int, what: str):
    return window.in_header(index, f"headerColumnMenu.itemAt({position}).{what}")


def test_the_new_entries_show_with_remove_column_for_a_store_csv_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        window.right_click_header(1)
        window.wait_header(1, "headerColumnMenu.opened", True)
        window.wait_header(1, f"headerColumnMenu.itemAt({len(ITEMS) - 1}).height > 0", True)
        for position, text in enumerate(ITEMS):
            assert item(window, 1, position, "text") == text
            assert item(window, 1, position, "visible") is True
            assert item(window, 1, position, "height") > 0
    finally:
        window.close()
        controller._close_project_store()


def test_the_entries_are_hidden_for_an_in_memory_table(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        for position, text in enumerate(ITEMS):
            assert item(window, 0, position, "text") == text
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
        before = controller._project["data_sources"][0]
        for position in (1, 3, 4):
            window.in_header(0, f"(function() {{ headerColumnMenu.itemAt({position}).triggered(); return true }})()")
            window.process()
        assert controller._project["data_sources"][0] is before
        assert "derived" not in (before.get("store") or {})
        assert controller.statusMessage == "Move column is available only for large-data tables imported from CSV."
    finally:
        window.close()
        controller._close_project_store()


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
        for position in range(len(ITEMS)):
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
    finally:
        window.close()
        controller._close_project_store()


def _trigger(window: Window, index: int, position: int) -> None:
    window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({position}).triggered(); return true }})()")
    window.process()


def test_move_left_and_move_right_run_the_commands(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        window.right_click_header(2)  # "amount"
        _trigger(window, 2, 3)
        wait_for_job(controller)
        window.process()
        assert controller._active_store_candidate.headers == ["id", "amount", "region", "qty"]
        assert controller.statusMessage == "Moved column 'amount' left: 4 columns, 7 rows."
        window.right_click_header(0)  # "id"
        _trigger(window, 0, 4)
        wait_for_job(controller)
        window.process()
        assert controller._active_store_candidate.headers == ["amount", "id", "region", "qty"]
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, ["amount", "id", "region", "qty"])
        # At the edge the command refuses by name and changes nothing.
        window.right_click_header(0)
        _trigger(window, 0, 3)
        assert controller.statusMessage == "Column 'amount' is already the first column."
        assert controller._active_store_candidate.headers == ["amount", "id", "region", "qty"]
    finally:
        window.close()
        controller._close_project_store()


def _ask_for_a_name(window: Window, controller: StudioController, index: int, position: int, name: str, mode: str) -> None:
    window.right_click_header(index)
    _trigger(window, index, position)
    dialog = window.child("dataViewNewNameDialog")
    field = window.child("dataViewNewNameField")
    assert dialog is not None and field is not None, "the name dialog must exist"
    assert dialog.property("visible") is True
    assert dialog.property("mode") == mode
    assert dialog.property("columnName") == HEADERS[index]
    field.setProperty("text", name)
    window.in_header(index, "(function() { dataNewNameDialog.submit(); return true })()")
    wait_for_job(controller)
    window.process()


def test_rename_and_duplicate_ask_for_the_new_name_and_run_the_commands(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        _ask_for_a_name(window, controller, 2, 1, "total", "rename")
        assert controller._active_store_candidate.headers == ["id", "region", "total", "qty"]
        assert controller.statusMessage == "Renamed column 'amount' to 'total': 4 columns, 7 rows."
        _ask_for_a_name(window, controller, 1, 2, "area", "duplicate")
        assert controller._active_store_candidate.headers == ["id", "region", "total", "qty", "area"]
        assert controller.statusMessage == "Duplicated column 'region' as 'area': 5 columns, 7 rows."
        assert controller._project["data_sources"][0]["store"]["derived"]["steps"] == [
            {"op": "rename_column", "column": "amount", "new_name": "total"},
            {"op": "duplicate_column", "column": "region", "new_name": "area"}]
    finally:
        window.close()
        controller._close_project_store()


def test_a_bad_name_typed_into_the_dialog_is_refused_by_name(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        window.right_click_header(1)
        _trigger(window, 1, 1)
        window.child("dataViewNewNameField").setProperty("text", "id")
        window.in_header(1, "(function() { dataNewNameDialog.submit(); return true })()")
        window.process()
        assert controller.statusMessage == "Column 'id' already exists."
        assert controller._active_store_candidate.headers == HEADERS
        assert controller._large_import_job is None
    finally:
        window.close()
        controller._close_project_store()
