"""E1c-1: "Undo last step" for a store-backed CSV table, in the same session and before the next save.

Every test runs the real StudioController on a real imported CSV store project, runs real steps, and reads the real
store, project, grid and measure values. A broken rule shows as an AssertionError.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.project import load_project
from tests.store_undo_support import (
    FIXTURES,
    GRID_ROWS,
    HEADERS,
    OPS,
    ROWS,
    UNDO_NONE,
    derived_name,
    expected_cells,
    full_state,
    grid_view_state,
    keep_columns,
    keep_top,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    remove,
    remove_top,
    rename,
    reopen,
    set_measure,
    table_rows,
    tables,
    undo,
    wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Rows", "COUNTROWS(sales)")
    set_measure(controller, "Qty Total", "SUM(sales[qty])")


def _grid_ready(controller: StudioController) -> None:
    """Page 2 of 3, a filter on qty and a descending sort on amount: the grid state a step must not lose."""
    grid = controller._store_table_model
    grid.setColumnFilter("qty", "greater_than", "0")
    grid.sortByColumn(HEADERS.index("amount"))
    grid.sortByColumn(HEADERS.index("amount"))
    grid.nextPage()
    assert grid.pageCount == 3 and grid.currentPage == 2 and grid.sortColumn == "amount"


# ------------------------------------------------------------------ each of the seven steps, then undo


@pytest.mark.parametrize("op", sorted(OPS))
def test_undo_gives_back_exactly_the_table_before_the_step(tmp_path: Path, op: str) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        _measures(controller)
        _grid_ready(controller)
        # The bookkeeping a step remaps: a hidden column and a summarization on a column the step touches.
        before = full_state(controller)
        before_tables = tables(controller)
        assert before["measures"] == {"Rows": "2,000", "Qty Total": f"{sum(r[3] for r in GRID_ROWS):,}"}

        assert OPS[op](controller, sid) is True, controller.statusMessage
        after = full_state(controller)
        assert after["project"] != before["project"] and after["table"] != before["table"], "the step did something"
        assert controller.canUndoStoreStep is True
        assert len(tables(controller)) == len(before_tables) + 1

        assert undo(controller, sid) is True, controller.statusMessage
        assert controller.statusMessage.startswith("Undid the last step: ") and controller.statusMessage.endswith(".")
        restored = full_state(controller)
        for key in before:
            assert restored[key] == before[key], f"{key} differs after undo of {op}"
        assert restored["candidate"] is before["candidate"]
        assert restored["cells"] == expected_cells(HEADERS, GRID_ROWS, HEADERS)
        assert tables(controller) == before_tables, "the table of the undone step was not dropped"
        assert "derived" not in record(controller), "the store record is back to its shape before the first step"
        assert controller.canUndoStoreStep is False
        assert undo(controller, sid) is False
        assert controller.statusMessage == UNDO_NONE
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("op", ["keep_top_rows", "remove_top_rows"])
def test_undo_of_a_row_step_brings_the_rows_and_the_measures_back(tmp_path: Path, op: str) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        _measures(controller)
        before_measures = dict(controller._measure_values)
        assert OPS[op](controller, sid) is True
        kept = GRID_ROWS[:1900] if op == "keep_top_rows" else GRID_ROWS[5:]
        assert controller._measure_values["Rows"] == f"{len(kept):,}"
        assert controller._measure_values["Qty Total"] == f"{sum(r[3] for r in kept):,}"
        assert controller._measure_values != before_measures, "the step changed the measures"
        assert undo(controller, sid) is True
        assert controller._measure_values == before_measures
        assert controller._active_store_candidate.row_count == 2000
        assert table_rows(controller) == expected_cells(HEADERS, GRID_ROWS, HEADERS)
    finally:
        controller._close_project_store()


def test_undo_returns_the_bookkeeping_a_step_remapped(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        model_table = controller._project["model"]["tables"][0]
        model_table["column_summarizations"] = {"region": "count", "amount": "sum"}
        model_table["hidden_columns"] = ["region", "qty"]
        before = json.dumps(controller._project, sort_keys=True, default=str)
        assert rename(controller, sid, "region", "area") is True
        renamed = controller._project["model"]["tables"][0]
        assert "area" in renamed["column_summarizations"] and "region" not in renamed["column_summarizations"]
        assert renamed["hidden_columns"] == ["area", "qty"]
        assert undo(controller, sid) is True
        assert json.dumps(controller._project, sort_keys=True, default=str) == before
        restored = controller._project["model"]["tables"][0]
        assert restored["column_summarizations"] == {"region": "count", "amount": "sum"}
        assert restored["hidden_columns"] == ["region", "qty"]
        assert "region" in record(controller)["column_types"] and "area" not in record(controller)["column_types"]
        # The same for a remove (it deletes the entries) after the rename was undone.
        assert remove(controller, sid, "region") is True
        assert "region" not in controller._project["model"]["tables"][0]["column_summarizations"]
        assert undo(controller, sid) is True
        assert json.dumps(controller._project, sort_keys=True, default=str) == before
    finally:
        controller._close_project_store()


def test_undo_returns_the_first_step_to_a_table_without_a_derived_record_and_the_file_reopens(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved_before = json.loads(project_path.read_text(encoding="utf-8"))["data_sources"][0]["store"]
        assert "derived" not in saved_before
        assert remove(controller, sid, "region") is True
        assert "derived" in record(controller)
        assert undo(controller, sid) is True
        assert "derived" not in record(controller)
        assert record(controller) == saved_before
        assert controller._save_to(project_path) is True
        saved_after = json.loads(project_path.read_text(encoding="utf-8"))["data_sources"][0]["store"]
        assert "derived" not in saved_after and saved_after["table"] == raw_name(controller, sid)
        loaded, recovered = load_project(project_path)
        assert recovered is False and "derived" not in loaded["data_sources"][0]["store"]
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == HEADERS
            assert tables(reopened) == [raw_name(reopened, sid)]
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, HEADERS)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains


def test_three_steps_undo_once_then_a_different_step_and_the_file_reopens(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        assert remove(controller, sid, "region") is True
        assert rename(controller, sid, "id", "ident") is True
        after_two = full_state(controller)
        after_two_tables = tables(controller)
        assert keep_top(controller, sid, 5) is True
        assert controller._measure_values["Rows"] == "5"
        assert undo(controller, sid) is True
        assert controller.statusMessage == "Undid the last step: Kept the top 5 rows."
        restored = full_state(controller)
        for key in after_two:
            assert restored[key] == after_two[key], key
        assert tables(controller) == after_two_tables
        assert record(controller)["derived"]["steps"] == [
            {"op": "remove_column", "column": "region"}, {"op": "rename_column", "column": "id", "new_name": "ident"}]
        assert undo(controller, sid) is False and controller.statusMessage == UNDO_NONE, "one level only"

        # A different step now: it takes the name of the dropped table and works like any step.
        assert move(controller, sid, "qty", "left") is True
        assert record(controller)["table"] == derived_name(controller, sid, 3)
        assert [s["op"] for s in record(controller)["derived"]["steps"]] == [
            "remove_column", "rename_column", "reorder_columns"]
        headers = ["ident", "qty", "amount"]
        assert controller._active_store_candidate.headers == headers
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 3)])
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == headers
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, headers, {"ident": "id"})
            assert reopened._measure_values["Rows"] == "7"
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_undo_then_a_different_step_shows_fresh_measures_not_the_cached_ones_of_the_dropped_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        assert keep_top(controller, sid, 2) is True
        first_key = controller._store_key_base()
        assert controller._measure_values["Rows"] == "2"
        assert undo(controller, sid) is True
        assert controller._measure_values["Rows"] == "7"
        assert keep_top(controller, sid, 4) is True  # the same table name as the dropped one, other rows
        assert record(controller)["table"] == derived_name(controller, sid, 1)
        assert controller._store_key_base() != first_key, "the cache key must change when a dropped name is built again"
        assert controller._measure_values["Rows"] == "4"
        assert table_rows(controller) == expected_cells(HEADERS, ROWS[:4], HEADERS)
    finally:
        controller._close_project_store()


def test_five_step_and_undo_cycles_leave_no_table_behind_even_after_a_save(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        raw = raw_name(controller, sid)
        for number in range(5):
            assert OPS[sorted(OPS)[number]](controller, sid) is True
            assert len(tables(controller)) == 2
            assert undo(controller, sid) is True
            assert tables(controller) == [raw], f"cycle {number} left a table"
        assert remove(controller, sid, "region") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw, derived_name(controller, sid, 1)])
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, ["id", "amount", "qty"])
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the consecutive-move collapse


def test_a_run_of_moves_undoes_in_one_go_back_to_before_the_first_move(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = full_state(controller)
        before_tables = tables(controller)
        assert move(controller, sid, "amount", "left") is True
        first_status = controller.statusMessage
        assert "Undo last step goes back" not in first_status
        assert move(controller, sid, "amount", "left") is True
        assert controller.statusMessage.endswith("Undo last step goes back to before the first of these moves.")
        assert move(controller, sid, "amount", "right") is True
        assert len(record(controller)["derived"]["steps"]) == 1, "the run uses one step"
        assert controller._active_store_candidate.headers == ["id", "amount", "region", "qty"]
        assert controller.undoStoreStepLabel == "Undo last step: Moved column 'amount' (3 moves in a row)"
        assert len(tables(controller)) == 4  # the raw table and the table of each move (all unsaved)

        assert undo(controller, sid) is True
        assert controller.statusMessage == "Undid the last step: Moved column 'amount' (3 moves in a row)."
        restored = full_state(controller)
        for key in before:
            assert restored[key] == before[key], key
        assert controller._active_store_candidate.headers == HEADERS, "undo went back to before the run, not to its last move"
        assert tables(controller) == before_tables, "a table of the run was left behind"
        assert undo(controller, sid) is False
    finally:
        controller._close_project_store()


def test_a_single_move_names_itself_and_a_different_step_between_moves_ends_the_run(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        assert controller.undoStoreStepLabel == "Undo last step: Moved column 'amount' left"
        assert remove(controller, sid, "id") is True
        assert move(controller, sid, "amount", "right") is True
        assert len(record(controller)["derived"]["steps"]) == 3
        assert undo(controller, sid) is True  # only the last move is undone: the run started again after the remove
        assert controller._active_store_candidate.headers == ["amount", "region", "qty"]
        assert len(record(controller)["derived"]["steps"]) == 2
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the project, save and reload


def test_undo_after_a_save_is_refused_by_name_and_the_saved_table_stays(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert controller.canUndoStoreStep is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert controller.canUndoStoreStep is False
        assert tables(controller) == [derived_name(controller, sid, 1)] or tables(controller) == sorted(
            [raw_name(controller, sid), derived_name(controller, sid, 1)])
        state = full_state(controller)
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            "Cannot undo the last step: the project was saved after it. The table before it still exists, "
            "but undo is only available before the next save. Importing the table again starts over and clears all steps.")
        assert full_state(controller) == state
        # The next step starts a new record that works again.
        assert remove(controller, sid, "qty") is True
        assert controller.canUndoStoreStep is True
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
    finally:
        controller._close_project_store()


def test_undo_is_refused_when_the_table_before_the_step_is_gone_even_without_a_save(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        raw = raw_name(controller, sid)
        controller._project_store.call(lambda s: s.drop_table(raw))
        before_tables = tables(controller)
        state = full_state(controller)
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            f"Cannot undo the last step: the table before it ({raw}) is no longer in the store.")
        assert tables(controller) == before_tables and full_state(controller) == state
    finally:
        controller._close_project_store()


@pytest.mark.parametrize(
    "change, first_difference",
    [
        ("measure", "model.measures"),
        ("filter", "report.pages[0].filters"),
        ("calculated column", "model.tables[0].calculated_columns"),
    ],
)
def test_undo_is_refused_after_another_change_to_the_project_and_names_the_first_difference(
    tmp_path: Path, change: str, first_difference: str
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        if change == "measure":
            set_measure(controller, "Total", "SUM(sales[amount])")
        elif change == "filter":
            assert controller.addPageFilter(controller._project["model"]["tables"][0]["id"], "qty", "1") is True
        else:
            controller._project["model"]["tables"][0]["calculated_columns"] = [
                {"name": "X", "expression": "sales[qty] + 1"}]
        before_tables = tables(controller)
        state = full_state(controller)
        assert undo(controller, sid) is False
        text = controller.statusMessage
        assert text.startswith("Cannot undo the last step: the project changed after it (first change: ")
        assert text.endswith("). Undo works only while nothing else in the project has changed.")
        assert first_difference in text, text
        assert tables(controller) == before_tables and full_state(controller) == state
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
    finally:
        controller._close_project_store()


def test_undo_is_refused_after_a_new_relationship_and_a_new_visual(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        before_visuals = json.dumps(controller._project["report"], sort_keys=True)
        controller._project["model"]["relationships"].append(
            {"id": "rel1", "from_table_id": sid, "from_column": "id", "to_table_id": sid, "to_column": "qty"})
        assert undo(controller, sid) is False
        assert "first change: model.relationships" in controller.statusMessage
        controller._project["model"]["relationships"].pop()
        assert controller.canUndoStoreStep is True
        assert controller.canUndoStoreStep is True
        controller.add_visual("card", "A card", 10, 10, 200, 100)
        assert undo(controller, sid) is False
        assert "first change: report.pages[0].visuals" in controller.statusMessage, controller.statusMessage
        controller._project["report"]["pages"][0]["visuals"].pop()
        assert json.dumps(controller._project["report"], sort_keys=True) == before_visuals
        assert undo(controller, sid) is True, "with the project as it was after the step, undo works"
    finally:
        controller._close_project_store()


def test_things_that_are_not_the_project_do_not_block_undo(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        assert remove(controller, sid, "region") is True
        _ = controller._store_table_model
        grid = controller._store_table_model
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.sortByColumn(1)
        grid.nextPage()
        controller._refresh_report()
        assert undo(controller, sid) is True, controller.statusMessage
        assert controller._active_store_candidate.headers == HEADERS
    finally:
        controller._close_project_store()


def test_reload_that_clears_the_steps_also_clears_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
        assert controller.reloadLargeTable() is False  # declined: nothing changes, undo still there
        assert controller.canUndoStoreStep is True
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert controller.canUndoStoreStep is False
        assert undo(controller, sid) is False and controller.statusMessage == UNDO_NONE
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


def test_close_new_project_and_open_drop_the_record(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert remove(controller, sid, "region") is True
        assert controller.canUndoStoreStep is True
        controller._dirty = False
        assert controller.open_project_path(project_path) is True
        assert controller.canUndoStoreStep is False and controller._store_undo == {}
        assert undo(controller, controller._active_store_candidate.source_id) is False
        assert controller.statusMessage == UNDO_NONE
        assert remove(controller, sid, "region") is True
        controller._dirty = False
        controller._replace_with_new_project()
        assert controller._store_undo == {} and controller.canUndoStoreStep is False
    finally:
        controller._close_project_store()


def test_undo_is_refused_for_a_store_table_that_is_not_the_open_one(tmp_path: Path) -> None:
    """A project with two store sources: the step was made on the open one, the other is named in the undo command."""
    from tests.test_controller_store_step_gaps import _open, _two_source_project

    project_path, first, _a_tables, _b_tables = _two_source_project(tmp_path)
    controller = _open(project_path)
    try:
        open_id = controller._active_store_candidate.source_id
        other_id = "other" if open_id == first else first
        assert keep_top(controller, open_id, 3) is True
        assert controller.canUndoStoreStep is True
        state = full_state(controller)
        assert undo(controller, other_id) is False
        assert controller.statusMessage == "Open the large-data table first."
        assert full_state(controller) == state
        assert undo(controller, open_id) is True
    finally:
        controller._close_project_store()


def test_opening_another_project_with_a_store_drops_the_record_of_this_window(tmp_path: Path) -> None:
    """The other project's data file differs, so the window's own store is closed by the open path, not by close."""
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other, other_sid = make_controller(other_dir, stem="other")
    try:
        other_path = tmp_path / "other.npa"
        assert other._save_to(other_path) is True
    finally:
        other._close_project_store()
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert controller.canUndoStoreStep is True and sid in controller._store_undo
        controller._dirty = False
        assert controller.open_project_path(other_path) is True
        assert controller._store_undo == {}, "the record of the old project was kept"
        assert controller.canUndoStoreStep is False
        assert undo(controller, other_sid) is False and controller.statusMessage == UNDO_NONE
    finally:
        controller._close_project_store()


def test_undo_gives_back_the_dirty_flag_of_the_state_before_the_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        assert controller.dirty is False
        assert remove(controller, sid, "region") is True
        assert controller.dirty is True
        assert undo(controller, sid) is True
        assert controller.dirty is False, "the project is back to the saved state"
        assert rename(controller, sid, "id", "ident") is True
        assert controller.dirty is True
        set_measure(controller, "Rows", "COUNTROWS(sales)")  # a project change: undo is refused, the flag stays
        assert undo(controller, sid) is False and controller.dirty is True
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ crash, discard and Save As


def test_crash_after_undo_reopens_the_saved_state_not_the_undone_one(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert remove(controller, sid, "region") is True
        assert controller._save_to(project_path) is True  # the saved state: region removed
        saved_bytes = project_path.read_bytes()
        assert rename(controller, sid, "id", "ident") is True
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
        assert project_path.read_bytes() == saved_bytes, "undo must not write the project file"
        controller._dirty = False
        controller._close_project_store()  # the crash: nothing saved after the step or the undo
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == ["id", "amount", "qty"]
            assert [s["op"] for s in record(reopened)["derived"]["steps"]] == ["remove_column"]
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, ["id", "amount", "qty"])
            assert tables(reopened) == sorted([raw_name(reopened, sid), derived_name(reopened, sid, 1)])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_crash_after_undo_of_the_first_step_reopens_the_saved_original(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert keep_top(controller, sid, 3) is True
        assert undo(controller, sid) is True
        controller._dirty = False
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert "derived" not in record(reopened)
            assert reopened._active_store_candidate.row_count == 7
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, HEADERS)
            assert tables(reopened) == [raw_name(reopened, sid)]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_save_as_after_undo_writes_the_undone_state_and_reopens(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        first = tmp_path / "first.npa"
        assert controller._save_to(first) is True
        assert remove(controller, sid, "region") is True
        assert rename(controller, sid, "id", "ident") is True
        assert undo(controller, sid) is True
        second = tmp_path / "second.npa"
        assert controller._save_to(second) is True
        saved = json.loads(second.read_text(encoding="utf-8"))["data_sources"][0]["store"]
        assert [s["op"] for s in saved["derived"]["steps"]] == ["remove_column"]
        controller._close_project_store()
        reopened = reopen(second)
        try:
            assert reopened._active_store_candidate.headers == ["id", "amount", "qty"]
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, ["id", "amount", "qty"])
            assert remove(reopened, sid, "qty") is True
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_undo_then_step_then_save_then_reopen(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        _measures(controller)
        assert keep_top(controller, sid, 1000) is True
        assert undo(controller, sid) is True
        assert remove_top(controller, sid, 100) is True
        assert record(controller)["table"] == derived_name(controller, sid, 1)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        expected_measures = dict(controller._measure_values)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == 1900
            assert table_rows(reopened) == expected_cells(HEADERS, GRID_ROWS[100:], HEADERS)
            assert reopened._measure_values == expected_measures
            assert expected_measures["Rows"] == "1,900"
            assert tables(reopened) == sorted([raw_name(reopened, sid), derived_name(reopened, sid, 1)])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals by name


def test_undo_is_refused_for_an_unknown_table_an_in_memory_table_and_a_parquet_table(tmp_path: Path) -> None:
    from analytics_studio.file_import import parse_file
    from tests.store_column_step_support import write_csv

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    memory_id = controller._project["data_sources"][0]["id"]
    try:
        assert undo(controller, "nothing") is False and controller.statusMessage == "The table was not found."
        assert undo(controller, memory_id) is False
        assert controller.statusMessage == "Undo last step is available only for large-data tables imported from CSV."
        assert controller.canUndoStoreStep is False
        assert controller.undoActiveStoreStep() is False
        assert controller.statusMessage == "Undo last step is available only for large-data tables imported from CSV."
    finally:
        controller._close_project_store()

    import duckdb

    path = tmp_path / "p.parquet"
    connection = duckdb.connect()
    connection.execute(f"COPY (SELECT 1 AS a, 'x' AS b UNION ALL SELECT 2, 'y') TO '{path}' (FORMAT parquet)")
    connection.close()
    parquet = StudioController()
    parquet._store_async = False
    parquet._effective_app_data_dir = lambda: str(tmp_path / "pq")  # type: ignore[method-assign]
    assert parquet._import_large(path, {"kind": "parquet", "options": {}}) is True
    wait_for_job(parquet)
    try:
        parquet_id = parquet._active_store_candidate.source_id
        assert undo(parquet, parquet_id) is False
        assert parquet.statusMessage == "Undo last step is not available for Parquet tables."
        assert parquet.canUndoStoreStep is False
    finally:
        parquet._close_project_store()


def test_undo_is_refused_while_the_store_is_busy_and_works_after(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        state = full_state(controller)
        before_tables = tables(controller)
        with controller._project_store.job():  # a store job started outside the controller
            assert undo(controller, sid) is False
            assert controller.statusMessage == "The large-data store is busy. Try again in a moment."
        assert full_state(controller) == state and tables(controller) == before_tables
        assert controller._project_store.is_commit_pending is False
        assert undo(controller, sid) is True
    finally:
        controller._close_project_store()


def test_undo_is_refused_while_a_step_of_the_controller_is_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from tests.store_column_step_support import slow_ctas

    controller, sid = make_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 5) is True
        running = threading.Event()
        with monkeypatch.context() as patched:
            slow_ctas(patched, running)
            assert controller.removeStoreColumn(sid, "region") is True
            assert running.wait(60)
            assert undo(controller, sid) is False
            assert controller.statusMessage == "The large-data store is busy. Try again in a moment."
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert controller.canUndoStoreStep is True, "the canceled step left the record of the earlier step alone"
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.row_count == 7
    finally:
        controller._close_project_store()


def test_no_step_to_undo_before_any_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller.canUndoStoreStep is False
        assert undo(controller, sid) is False and controller.statusMessage == UNDO_NONE
        assert controller.undoActiveStoreStep() is False and controller.statusMessage == UNDO_NONE
        assert controller.undoStoreStepLabel == "Undo last step"
    finally:
        controller._close_project_store()


def test_the_signal_fires_when_undo_becomes_available_and_when_it_is_used(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        fired: list[bool] = []
        controller.storeUndoChanged.connect(lambda: fired.append(controller.canUndoStoreStep))
        assert remove(controller, sid, "region") is True
        assert fired == [True]
        assert rename(controller, sid, "id", "ident") is True  # still available: the text changed
        assert controller.undoStoreStepLabel == "Undo last step: Renamed column 'id' to 'ident'"
        assert fired[-1] is True
        assert undo(controller, sid) is True
        assert fired[-1] is False
        count = len(fired)
        controller.stateChanged.emit()
        assert len(fired) == count, "the signal fires only when the answer changes"
        assert keep_columns(controller, sid, ["id", "qty"]) is True and fired[-1] is True
        controller._save_to(tmp_path / "p.npa")
        assert fired[-1] is False
    finally:
        controller._close_project_store()


def test_a_grid_view_after_undo_matches_the_view_before_the_step_for_a_filtered_sorted_page(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        _grid_ready(controller)
        before = grid_view_state(controller)
        assert keep_columns(controller, sid, ["id", "qty"]) is True  # drops the sorted column: step clears the sort
        assert grid_view_state(controller)["sort"] == ("", "")
        assert undo(controller, sid) is True
        assert grid_view_state(controller) == before
        assert before["sort"] == ("amount", "descending") and before["page"] == 2
    finally:
        controller._close_project_store()


def test_undo_through_the_table_name_works_like_the_source_id(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert undo(controller, "sales") is True
        assert controller._active_store_candidate.headers == HEADERS
        assert remove(controller, sid, "region") is True
        assert controller.undoActiveStoreStep() is True
        assert controller._active_store_candidate.headers == HEADERS
    finally:
        controller._close_project_store()
