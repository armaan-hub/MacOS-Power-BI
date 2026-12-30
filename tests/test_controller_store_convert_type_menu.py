"""E2b-1: the grid header menu entry "Convert to text (permanent step)" in the real window.

It shows where "Remove column" shows (a CSV table held in the large-data store) and only for a column whose model type is not
text. One click runs the step: the one trigger below is all the test does, so the step started without a dialog. It sits after "Sort rows (permanent step)…" and before "Undo last step".
"""

from __future__ import annotations

from pathlib import Path

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.store_column_step_support import write_csv
from tests.store_convert_step_support import (
    FIXTURES,
    HEADERS_C,
    ROWS_C,
    TYPED,
    cells_of,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    step,
    store_cells,
    wait_for_job,
)
from tests.store_undo_support import undo
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

SORT_POSITION = 15
CONVERT_POSITION = 16
UNDO_POSITION = 19  # UX21.A2: Fill down, Fill up before it
TEXT = "Convert to text (permanent step)"
COLUMNS = {name: index for index, name in enumerate(HEADERS_C)}


def _item(window: Window, index: int, position: int, what: str):
    return window.in_header(index, f"headerColumnMenu.itemAt({position}).{what}")


def _open_menu(window: Window, index: int) -> None:
    window.right_click_header(index)
    window.wait_header(index, "headerColumnMenu.opened", True)


def _close_menu(window: Window, index: int) -> None:
    window.in_header(index, "(function() { headerColumnMenu.close(); return true })()")
    window.process()


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_C)
    assert controller._active_store_candidate.model_types == TYPED
    return controller, sid


def test_the_entry_is_named_and_sits_after_sort_rows_and_before_undo_last_step(tmp_path: Path) -> None:
    controller, _sid = _make(tmp_path)
    window = Window(controller)
    try:
        _open_menu(window, COLUMNS["amount"])
        index = COLUMNS["amount"]
        assert _item(window, index, SORT_POSITION, "text") == "Sort rows (permanent step)…"
        assert _item(window, index, CONVERT_POSITION, "text") == TEXT
        assert _item(window, index, CONVERT_POSITION, "objectName") == f"dataColumnConvertToText_{index}"
        assert _item(window, index, UNDO_POSITION, "text") == "Undo last step"
        assert window.in_header(index, "headerColumnMenu.count") == UNDO_POSITION + 1, "Undo last step stays last"
        assert _item(window, index, CONVERT_POSITION, "visible") is True
        assert _item(window, index, CONVERT_POSITION, "height") > 0
        assert window.in_header(index, "headerColumnMenu.itemAt(0).text") == "Remove column"
    finally:
        window.close()
        controller._close_project_store()


def test_the_entry_shows_for_a_number_date_and_boolean_column_and_is_hidden_for_a_text_column(tmp_path: Path) -> None:
    controller, _sid = _make(tmp_path)
    window = Window(controller)
    try:
        for name, index in COLUMNS.items():
            _open_menu(window, index)
            typed = TYPED[name] != "text"
            assert window.wait_until(lambda: _item(window, index, CONVERT_POSITION, "visible") is typed), name
            if typed:
                assert _item(window, index, CONVERT_POSITION, "height") > 0, name
            else:
                assert _item(window, index, CONVERT_POSITION, "height") == 0, name
            _close_menu(window, index)
    finally:
        window.close()
        controller._close_project_store()


def test_one_click_converts_the_column_with_no_dialog_and_the_entry_then_hides_for_it(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    index = COLUMNS["amount"]
    try:
        _open_menu(window, index)
        window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({CONVERT_POSITION}).triggered(); return true }})()")
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == f"Changed the type of 'amount' to Text; {len(ROWS_C)} rows left."
        assert record(controller)["derived"]["steps"] == [{**step("amount"), "cells": "pbi_decimal"}]  # UX32.A2 mark rule
        assert controller._active_store_candidate.model_types["amount"] == "text"
        # OI-632: plan 36.3 (5), a typed column changed to Text is the text of its value; ' 10 ', '+5', ' 5' lose their padding
        converted = [[str(int(cell.strip())) if name == "amount" and cell.strip() else cell for name, cell in zip(HEADERS_C, row)]
                     for row in cells_of(ROWS_C)]
        assert store_cells(controller) == converted
        _open_menu(window, index)
        assert window.wait_until(lambda: _item(window, index, CONVERT_POSITION, "visible") is False)
        assert _item(window, index, CONVERT_POSITION, "height") == 0
        # the undo entry now names the step and the other typed columns still show the entry
        assert window.wait_until(
            lambda: _item(window, index, UNDO_POSITION, "text") == "Undo last step: Changed the type of 'amount' to Text"
        )
        _close_menu(window, index)
        _open_menu(window, COLUMNS["day"])
        assert window.wait_until(lambda: _item(window, COLUMNS["day"], CONVERT_POSITION, "visible") is True)
    finally:
        window.close()
        controller._close_project_store()


def test_after_an_undo_the_entry_shows_again_for_the_column(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    index = COLUMNS["price"]
    try:
        _open_menu(window, index)
        window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({CONVERT_POSITION}).triggered(); return true }})()")
        wait_for_job(controller)
        window.process()
        _close_menu(window, index)
        assert undo(controller, sid) is True
        window.process()
        _open_menu(window, index)
        assert window.wait_until(lambda: _item(window, index, CONVERT_POSITION, "visible") is True)
        assert _item(window, index, CONVERT_POSITION, "height") > 0
    finally:
        window.close()
        controller._close_project_store()


def test_the_entry_is_hidden_for_an_in_memory_table(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert _item(window, 0, CONVERT_POSITION, "visible") is False and _item(window, 0, CONVERT_POSITION, "height") == 0
    finally:
        window.close()
        controller._close_project_store()


def test_the_entry_is_hidden_for_a_parquet_store_table(tmp_path: Path) -> None:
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
        assert _item(window, 0, CONVERT_POSITION, "visible") is False and _item(window, 0, CONVERT_POSITION, "height") == 0
    finally:
        window.close()
        controller._close_project_store()
