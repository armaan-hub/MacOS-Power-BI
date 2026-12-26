"""E1c-1: the grid header menu entry "Undo last step".

It shows only where the other store steps show (a CSV table held in the large-data store) and only while an undo is
available, with the step it takes back in its text. Triggering it runs the real controller command in the real window.
"""

from __future__ import annotations

from pathlib import Path

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_undo_support import (
    FIXTURES,
    HEADERS,
    ROWS,
    expected_cells,
    keep_top,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    remove,
    table_rows,
    wait_for_job,
)
from tests.store_column_step_support import write_csv
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

UNDO_POSITION = 19  # UX21.A2 adds Fill down, Fill up; after the 8 column and row steps, the 7 value steps (Filter, Remove duplicates x2, Remove blank, Trim, Clean, Replace), Sort rows and Convert to text


def _item(window: Window, index: int, what: str):
    return window.in_header(index, f"headerColumnMenu.itemAt({UNDO_POSITION}).{what}")


def _open_menu(window: Window, index: int) -> None:
    window.right_click_header(index)
    window.wait_header(index, "headerColumnMenu.opened", True)


def test_the_undo_entry_is_hidden_until_a_step_is_made_then_shows_the_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        _open_menu(window, 1)
        assert window.wait_until(lambda: _item(window, 1, "text") == "Undo last step")
        assert _item(window, 1, "visible") is False and _item(window, 1, "height") == 0
        window.in_header(1, "(function() { headerColumnMenu.close(); return true })()")
        window.process()

        assert keep_top(controller, sid, 3) is True
        window.process()
        _open_menu(window, 1)
        assert window.wait_until(lambda: _item(window, 1, "text") == "Undo last step: Kept the top 3 rows")
        window.wait_header(1, f"headerColumnMenu.itemAt({UNDO_POSITION}).height > 0", True)
        assert _item(window, 1, "visible") is True
        # The other entries keep their place and text.
        assert window.in_header(1, "headerColumnMenu.itemAt(0).text") == "Remove column"
        assert window.in_header(1, "headerColumnMenu.itemAt(7).text") == "Remove top rows…"
    finally:
        window.close()
        controller._close_project_store()


def test_triggering_the_undo_entry_takes_the_step_back_and_hides_it_again(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        assert remove(controller, sid, "region") is True
        window.process()
        _open_menu(window, 0)
        window.wait_header(0, f"headerColumnMenu.itemAt({UNDO_POSITION}).height > 0", True)
        window.in_header(0, f"(function() {{ headerColumnMenu.itemAt({UNDO_POSITION}).triggered(); return true }})()")
        window.process()
        assert controller.statusMessage == "Undid the last step: Removed column 'region'."
        assert controller._active_store_candidate.headers == HEADERS
        assert "derived" not in record(controller)
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, HEADERS)
        assert window.wait_until(lambda: _item(window, 0, "visible") is False)
        assert _item(window, 0, "height") == 0
        assert window.wait_until(lambda: _item(window, 0, "text") == "Undo last step")
    finally:
        window.close()
        controller._close_project_store()


def test_the_undo_entry_is_hidden_after_a_save(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        assert remove(controller, sid, "region") is True
        window.process()
        _open_menu(window, 0)
        window.wait_header(0, f"headerColumnMenu.itemAt({UNDO_POSITION}).height > 0", True)
        assert _item(window, 0, "visible") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        window.process()
        assert controller.canUndoStoreStep is False
        assert window.wait_until(lambda: _item(window, 0, "visible") is False)
        assert _item(window, 0, "height") == 0
    finally:
        window.close()
        controller._close_project_store()


def test_the_undo_entry_is_hidden_for_an_in_memory_table(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert _item(window, 0, "visible") is False and _item(window, 0, "height") == 0
        assert controller.canUndoStoreStep is False
    finally:
        window.close()
        controller._close_project_store()


def test_the_undo_entry_is_hidden_for_a_parquet_store_table(tmp_path: Path) -> None:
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
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert _item(window, 0, "visible") is False and _item(window, 0, "height") == 0
        assert controller.canUndoStoreStep is False
    finally:
        window.close()
        controller._close_project_store()
