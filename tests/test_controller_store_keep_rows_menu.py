"""E1a-3: the grid header menu entries "Keep only this column", "Keep top rows..." and "Remove top rows...".

They show only where "Remove column" shows (a CSV table held in the large-data store) and are hidden for an in-memory
table and a Parquet store table. Triggering them runs the real controller commands in the real window.
"""

from __future__ import annotations

from pathlib import Path

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_column_step_support import (
    FIXTURES,
    HEADERS,
    ROWS,
    expected_cells,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    table_rows,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

ITEMS = ["Remove column", "Rename column…", "Duplicate column…", "Move left", "Move right",
         "Keep only this column", "Keep top rows…", "Remove top rows…"]


def item(window: Window, index: int, position: int, what: str):
    return window.in_header(index, f"headerColumnMenu.itemAt({position}).{what}")


def _trigger(window: Window, index: int, position: int) -> None:
    window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({position}).triggered(); return true }})()")
    window.process()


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


def test_the_new_entries_are_hidden_for_an_in_memory_table(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        for position in (5, 6, 7):
            assert item(window, 0, position, "text") == ITEMS[position]
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
        before = controller._project["data_sources"][0]
        _trigger(window, 0, 5)
        assert controller.statusMessage == "Keep columns is available only for large-data tables imported from CSV."
        assert controller._project["data_sources"][0] is before
        assert "derived" not in (before.get("store") or {})
        assert window.child("dataViewRowCountDialog").property("visible") is False
    finally:
        window.close()
        controller._close_project_store()


def test_the_new_entries_are_hidden_for_a_parquet_store_table(tmp_path: Path) -> None:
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
        for position in (5, 6, 7):
            assert item(window, 0, position, "visible") is False
            assert item(window, 0, position, "height") == 0
    finally:
        window.close()
        controller._close_project_store()


def test_keep_only_this_column_runs_the_command_for_the_clicked_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        window.right_click_header(2)  # "amount"
        _trigger(window, 2, 5)
        wait_for_job(controller)
        window.process()
        assert controller._active_store_candidate.headers == ["amount"]
        assert controller.statusMessage == "Kept 1 column, removed 3: 1 column, 7 rows."
        assert record(controller)["derived"]["steps"] == [{"op": "keep_columns", "columns": ["amount"]}]
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, ["amount"])
        # The only column left: the entry keeps it (the engine accepts a list that keeps every column), one more step.
        window.right_click_header(0)
        _trigger(window, 0, 5)
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == "Kept 1 column, removed 0: 1 column, 7 rows."
        assert len(record(controller)["derived"]["steps"]) == 2
    finally:
        window.close()
        controller._close_project_store()
