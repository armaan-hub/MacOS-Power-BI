"""E1a-3 Part 0: the E1a-2 review follow-ups, through a real StudioController and the real window.

1. open and new project are refused while any store job holds the store, not only the controller's own job;
2. the name and number dialogs stay open on a refusal and show its text;
4. rename carries the grid filter and sort, remove says it cleared them, every command keeps the page when the
   row count did not change;
5. consecutive moves of one column take one step.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QMetaObject, Qt

from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, load_project
from tests.store_column_step_support import (
    FIXTURES,
    HEADERS,
    ROWS,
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
    snapshot,
    table_rows,
    tables,
    wait_for_job,
)
from tests.test_controller_store_column_steps import _set_up_cap, reopen
from tests.test_controller_store_keep_rows import keep_columns, keep_top, remove_top
from tests.test_controller_store_remove_column_menu import Window
from tests.test_controller_store_step_gaps import TEXT_JOB_RUNNING, _saved_project

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


# ------------------------------------------------------------------ item 1: a store job started another way


def test_open_and_new_project_are_refused_while_another_store_job_holds_the_store(tmp_path: Path) -> None:
    saved = _saved_project(tmp_path)
    (tmp_path / "w").mkdir()
    controller, sid = make_controller(tmp_path / "w")
    try:
        project, store, dirty = controller._project, controller._project_store, controller._dirty
        assert controller._large_import_job is None, "no job of the controller itself runs"
        with store.job():  # for example Save As, copy_to or a DAX job
            controller._dirty = False  # no unsaved-changes question may stand in for the refusal
            assert controller.open_project_path(saved) is False
            assert controller.statusMessage == TEXT_JOB_RUNNING
            controller._dirty = dirty
            controller._set_status("")
            controller.new_project_dialog()
            assert controller.statusMessage == TEXT_JOB_RUNNING
            assert controller._project is project and controller._project_store is store and controller._dirty is dirty
        # After the job ends, both work again.
        controller._dirty = False
        assert controller.open_project_path(saved) is True
        assert controller._active_store_candidate.headers == HEADERS
        controller.new_project_dialog()
        assert controller._project_store is None
    finally:
        controller._close_project_store()


def test_open_is_refused_while_save_as_copies_the_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import session

    saved = _saved_project(tmp_path)
    (tmp_path / "w").mkdir()
    controller, sid = make_controller(tmp_path / "w")
    try:
        real = session._check_lock_free
        seen: dict[str, Any] = {}

        def watching(*args: Any, **kwargs: Any) -> Any:
            # copy_to checks the target is free while it holds the store exclusively.
            if "busy" not in seen:
                seen["busy"] = controller._project_store.busy
                seen["opened"] = controller.open_project_path(saved)
                seen["text"] = controller.statusMessage
            return real(*args, **kwargs)

        monkeypatch.setattr(session, "_check_lock_free", watching)
        assert controller._save_to(tmp_path / "w" / "copy.npa") is True
        assert seen.get("busy") is True, "the save never held the store exclusively"
        assert seen["opened"] is False and seen["text"] == TEXT_JOB_RUNNING
        assert controller._active_store_candidate.headers == HEADERS
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ item 2: the dialogs stay open on a refusal


def _click(window: Window, name: str) -> None:
    button = window.child(name)
    assert button is not None, name
    assert QMetaObject.invokeMethod(button, "click", Qt.ConnectionType.DirectConnection)
    window.process()


def _wait_closed(window: Window, dialog: Any) -> None:
    for _ in range(60):
        if dialog.property("visible") is False:
            return
        window.process()
    raise AssertionError("the dialog did not close")


def _open_menu_item(window: Window, index: int, position: int) -> None:
    window.right_click_header(index)
    window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({position}).triggered(); return true }})()")
    window.process()


def test_the_name_dialog_stays_open_on_a_refusal_shows_it_and_closes_on_success_and_cancel(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        _open_menu_item(window, 1, 1)  # Rename column... on "region"
        dialog, field = window.child("dataViewNewNameDialog"), window.child("dataViewNewNameField")
        assert window.wait_until(lambda: dialog.property("visible") is True), "the name dialog never opened"
        before = snapshot(controller)
        field.setProperty("text", "id")  # a name the table already has
        _click(window, "dataViewNewNameOk")
        assert dialog.property("visible") is True, "a refused name must keep the dialog open"
        assert dialog.property("refusalText") == "Column 'id' already exists."
        refusal = window.child("dataViewNewNameRefusal")
        assert refusal.property("visible") is True and refusal.property("text") == "Column 'id' already exists."
        assert field.property("text") == "id", "the typed text stays so it can be corrected"
        assert snapshot(controller)["project"] == before["project"]
        # A second refusal replaces the text; editing the name clears it.
        field.setProperty("text", "REGION2 ")
        field.setProperty("text", "region")
        _click(window, "dataViewNewNameOk")
        assert dialog.property("visible") is True
        assert dialog.property("refusalText") == "The column is already named 'region'."
        # A good name starts the command and closes the dialog.
        field.setProperty("text", "area")
        _click(window, "dataViewNewNameOk")
        _wait_closed(window, dialog)
        wait_for_job(controller)
        assert controller._active_store_candidate.headers == ["id", "area", "amount", "qty"]
        assert dialog.property("refusalText") == ""
        # Cancel closes without a command.
        steps_before = list(record(controller)["derived"]["steps"])
        _open_menu_item(window, 1, 2)  # Duplicate column...
        assert dialog.property("visible") is True and dialog.property("refusalText") == ""
        field.setProperty("text", "id")
        _click(window, "dataViewNewNameOk")
        assert dialog.property("visible") is True and dialog.property("refusalText") != ""
        _click(window, "dataViewNewNameCancel")
        _wait_closed(window, dialog)
        assert record(controller)["derived"]["steps"] == steps_before and controller._large_import_job is None
    finally:
        window.close()
        controller._close_project_store()


def test_the_number_dialog_stays_open_on_a_refusal_shows_it_and_closes_on_success_and_cancel(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        _open_menu_item(window, 0, 6)  # Keep top rows...
        dialog, field = window.child("dataViewRowCountDialog"), window.child("dataViewRowCountField")
        assert window.wait_until(lambda: dialog.property("visible") is True), "the number dialog never opened"
        assert dialog.property("mode") == "keep"
        for typed, text in (("abc", "The number of rows must be a whole number."),
                            ("-3", "Transformation step 1 needs a whole number from 0 to 1,000,000."),
                            ("1000001", "The number of rows must be a whole number from 0 to 1,000,000, the most a large-data table "
                                        f"can hold. This table has {len(ROWS)} rows."),
                            ("", "The number of rows must be a whole number.")):
            field.setProperty("text", typed)
            _click(window, "dataViewRowCountOk")
            assert dialog.property("visible") is True, f"{typed!r} must keep the dialog open"
            assert dialog.property("refusalText") == text
            assert window.child("dataViewRowCountRefusal").property("visible") is True
        assert controller._active_store_candidate.row_count == len(ROWS) and "derived" not in record(controller)
        field.setProperty("text", "4")
        _click(window, "dataViewRowCountOk")
        _wait_closed(window, dialog)
        wait_for_job(controller)
        assert controller._active_store_candidate.row_count == 4
        _open_menu_item(window, 0, 7)  # Remove top rows...
        assert window.wait_until(lambda: dialog.property("visible") is True), "the number dialog never opened"
        assert dialog.property("mode") == "remove"
        assert dialog.property("refusalText") == "" and field.property("text") == ""
        field.setProperty("text", "x")
        _click(window, "dataViewRowCountOk")
        assert dialog.property("visible") is True
        _click(window, "dataViewRowCountCancel")
        _wait_closed(window, dialog)
        assert controller._active_store_candidate.row_count == 4 and len(record(controller)["derived"]["steps"]) == 1
        _open_menu_item(window, 0, 7)
        field.setProperty("text", "1")
        _click(window, "dataViewRowCountOk")
        _wait_closed(window, dialog)
        wait_for_job(controller)
        assert controller._active_store_candidate.row_count == 3
        assert table_rows(controller) == expected_cells(HEADERS, ROWS[1:4], HEADERS)
    finally:
        window.close()
        controller._close_project_store()


# ------------------------------------------------------------------ item 4: filter, sort and page


def _grid(controller: StudioController) -> Any:
    return controller._store_table_model


def test_a_rename_carries_the_filter_and_sort_and_the_grid_shows_the_filtered_rows(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.sortByColumn(HEADERS.index("region"))
        grid.sortByColumn(HEADERS.index("region"))  # descending
        shown = [dict(r) for r in grid._rows]
        assert rename(controller, sid, "region", "area") is True
        assert grid.columnFilter("area") == {"operator": "equals", "value": "R1"} and grid.columnFilter("region") == {}
        assert (grid.sortColumn, grid.sortDirection) == ("area", "descending")
        assert grid._filtered_rows == len([r for r in ROWS if r[1] == "R1"])
        assert [r["id"] for r in grid._rows] == [r["id"] for r in shown]
        assert "cleared" not in controller.statusMessage
        # The renamed filter keeps working through a further step and is saved with the rest of the grid state.
        assert rename(controller, sid, "area", "zone") is True
        assert grid.columnFilter("zone") == {"operator": "equals", "value": "R1"}
    finally:
        controller._close_project_store()


def test_a_rename_of_another_column_leaves_the_filter_and_sort_alone(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.sortByColumn(HEADERS.index("amount"))
        assert rename(controller, sid, "qty", "units") is True
        assert grid.columnFilter("region") == {"operator": "equals", "value": "R1"}
        assert grid.sortColumn == "amount"
    finally:
        controller._close_project_store()


def test_remove_says_it_cleared_the_filter_and_the_sort_of_the_removed_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.sortByColumn(HEADERS.index("region"))
        assert remove(controller, sid, "region") is True
        assert controller.statusMessage == (
            "Removed column 'region': 3 columns, 7 rows. The filter on 'region' was cleared. "
            "The sort on 'region' was cleared.")
        grid.setColumnFilter("qty", "greater_than", "0")
        assert remove(controller, sid, "amount") is True
        assert controller.statusMessage == "Removed column 'amount': 2 columns, 7 rows."
        assert grid.columnFilter("qty") == {"operator": "greater_than", "value": "0"}
    finally:
        controller._close_project_store()


def test_keep_columns_says_it_cleared_the_filter_and_the_sort_of_each_removed_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.sortByColumn(HEADERS.index("amount"))
        assert keep_columns(controller, sid, ["id", "qty"]) is True
        assert controller.statusMessage == (
            "Kept 2 columns, removed 2: 2 columns, 7 rows. The filter on 'region' was cleared. "
            "The sort on 'amount' was cleared.")
        assert grid.columnFilter("region") == {} and grid.sortColumn == ""
        assert grid.columnFilter("qty") == {"operator": "greater_than", "value": "0"}
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["remove", "rename", "duplicate", "move", "keep_columns"])
def test_every_column_command_keeps_the_open_page_and_shows_its_rows(tmp_path: Path, command: str) -> None:
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = _grid(controller)
        grid.nextPage()
        grid.nextPage()
        assert grid.currentPage == 3
        started = {
            "remove": lambda: remove(controller, sid, "region"),
            "rename": lambda: rename(controller, sid, "region", "area"),
            "duplicate": lambda: duplicate(controller, sid, "region", "area"),
            "move": lambda: move(controller, sid, "region", "left"),
            "keep_columns": lambda: keep_columns(controller, sid, ["id", "qty"]),
        }[command]()
        assert started is True
        assert grid.currentPage == 3 and grid.pageCount == 3
        assert grid._rows[0]["id"] == "1001", "the page must show its own rows of the new table"
    finally:
        controller._close_project_store()


def test_a_page_beyond_the_new_last_page_is_cut_back_to_the_last_page(tmp_path: Path) -> None:
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = _grid(controller)
        grid.nextPage()
        grid.nextPage()
        assert keep_top(controller, sid, 600) is True
        assert grid.currentPage == 1 and grid.pageCount == 2 and grid._rows[0]["id"] == "1"
        assert remove_top(controller, sid, 0) is True
        assert grid.currentPage == 1
    finally:
        controller._close_project_store()


def test_the_grid_cuts_a_kept_page_back_to_the_last_page_of_a_smaller_table(tmp_path: Path) -> None:
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = _grid(controller)
        assert keep_top(controller, sid, 600) is True
        small = record(controller)["table"]
        raw = raw_name(controller, sid)
        assert grid.replace_data(table_name=raw, headers=list(HEADERS), table_key=sid, row_count=1200)
        grid.nextPage()
        grid.nextPage()
        assert grid.currentPage == 3 and grid.pageCount == 3
        assert grid.replace_data(table_name=small, headers=list(HEADERS), table_key=sid, row_count=600, keep_page=True)
        assert grid.pageCount == 2 and grid.currentPage == 2, "the page must be cut back to the last page"
        assert grid._rows[0]["id"] == "501"
        assert grid.replace_data(table_name=raw, headers=list(HEADERS), table_key=sid, row_count=1200)
        assert grid.currentPage == 1, "without keep_page the grid starts on the first page"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ item 5: consecutive moves of one column


def _steps(controller: StudioController) -> list[dict[str, Any]]:
    return record(controller)["derived"]["steps"]


def _apply(order: list[str], column: str, direction: str) -> list[str]:
    order = list(order)
    at = order.index(column)
    to = at - 1 if direction == "left" else at + 1
    order[at], order[to] = order[to], order[at]
    return order


@pytest.mark.parametrize("directions", [
    ["left", "left"], ["right", "right", "right"], ["left", "right"], ["right", "left", "left"],
    ["left", "left", "right", "right", "right"],
])
def test_consecutive_moves_of_one_column_take_one_step_and_end_in_the_same_order(tmp_path: Path, directions: list[str]) -> None:
    headers = ["a", "b", "c", "d", "e", "f"]
    rows = [[f"{h}{i}" for h in headers] for i in range(4)]
    controller, sid = make_controller(tmp_path, headers=headers, rows=rows)
    try:
        order = list(headers)
        for number, direction in enumerate(directions, start=1):
            order = _apply(order, "c", direction)
            assert move(controller, sid, "c", direction) is True, controller.statusMessage
            assert controller._active_store_candidate.headers == order
            assert len(_steps(controller)) == 1, f"move {number} took a step of its own"
            assert _steps(controller) == [{"op": "reorder_columns", "columns": order}]
            assert table_rows(controller) == expected_cells(headers, rows, order)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, len(directions))])
        loaded, recovered = load_project(project_path)  # the validator accepts the collapsed step
        assert recovered is False and loaded["data_sources"][0]["store"]["derived"]["steps"] == _steps(controller)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == order
            assert table_rows(reopened) == expected_cells(headers, rows, order)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_moves_of_different_columns_or_with_another_step_between_do_not_collapse(tmp_path: Path) -> None:
    headers = ["a", "b", "c", "d"]
    rows = [[f"{h}{i}" for h in headers] for i in range(3)]
    controller, sid = make_controller(tmp_path, headers=headers, rows=rows)
    try:
        assert move(controller, sid, "c", "left") is True
        assert move(controller, sid, "d", "left") is True, "another column is a step of its own"
        assert len(_steps(controller)) == 2
        assert move(controller, sid, "d", "left") is True, "a run on the new column collapses into its own step"
        assert len(_steps(controller)) == 2
        assert _steps(controller)[1] == {"op": "reorder_columns", "columns": ["a", "d", "c", "b"]}
        assert rename(controller, sid, "a", "z") is True
        assert move(controller, sid, "d", "left") is True
        assert len(_steps(controller)) == 4, "a rename between two moves ends the run"
        assert move(controller, sid, "d", "right") is True
        assert len(_steps(controller)) == 4 and controller._active_store_candidate.headers == ["z", "d", "c", "b"]
        assert duplicate(controller, sid, "b", "bb") is True
        assert move(controller, sid, "d", "right") is True
        assert len(_steps(controller)) == 6
    finally:
        controller._close_project_store()


def test_a_move_after_a_reopen_starts_a_new_run(tmp_path: Path) -> None:
    headers = ["a", "b", "c", "d"]
    rows = [[f"{h}{i}" for h in headers] for i in range(3)]
    controller, sid = make_controller(tmp_path, headers=headers, rows=rows)
    try:
        assert move(controller, sid, "c", "left") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        # The same window opens the saved project again: the table and its last step are as the move left them.
        assert controller.open_project_path(project_path) is True
        assert controller._active_store_candidate.headers == ["a", "c", "b", "d"]
        assert move(controller, sid, "c", "left") is True
        assert len(_steps(controller)) == 2, "a move this window did not just make is never collapsed"
        assert move(controller, sid, "c", "right") is True
        assert len(_steps(controller)) == 2
        # A fresh window behaves the same.
        controller._dirty = False
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert move(reopened, sid, "c", "left") is True
            assert len(_steps(reopened)) == 2
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_collapsed_move_uses_no_step_of_the_256_cap(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert move(controller, sid, "region", "left") is True
        assert len(_steps(controller)) == STORE_DERIVED_MAX_STEPS
        assert move(controller, sid, "region", "right") is True, controller.statusMessage
        assert move(controller, sid, "region", "right") is True, controller.statusMessage
        assert len(_steps(controller)) == STORE_DERIVED_MAX_STEPS
        assert controller._active_store_candidate.headers == ["id", "amount", "region", "qty"]
        before = snapshot(controller)
        assert controller.moveStoreColumn(sid, "amount", "left") is False, "another column needs a new step"
        assert controller.statusMessage.startswith("This table already has 256 Power Query steps")
        assert controller.moveStoreColumn(sid, "region", "left") is True, "the same column still collapses"
        wait_for_job(controller)
        assert snapshot(controller)["project"] != before["project"]
    finally:
        controller._close_project_store()


def test_a_cancelled_or_failed_collapsed_move_leaves_the_run_and_the_steps_alone(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "region", "left") is True
        steps = json.dumps(_steps(controller))
        edge = controller.moveStoreColumn(sid, "region", "left")
        assert edge is False and controller.statusMessage == "Column 'region' is already the first column."
        assert json.dumps(_steps(controller)) == steps
        # The refused click did not end the run: the next move of "region" still collapses.
        assert move(controller, sid, "region", "right") is True
        assert len(_steps(controller)) == 1
    finally:
        controller._close_project_store()
