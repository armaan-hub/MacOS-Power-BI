"""E1a-4 follow-ups of the E1a-3 review: keep-all column lists, singular and plural wording, the grid state after a
failed swap, and the consecutive-move marker after a discard-open.

Every test runs the real StudioController on a real imported CSV store project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from tests.store_column_step_support import (
    FIXTURES,
    HEADERS,
    ROWS,
    assert_unchanged,
    expected_cells,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    record,
    rename,
    set_measure,
    snapshot,
    table_rows,
    tables,
)
from tests.test_controller_store_keep_rows import keep_columns, keep_top, remove_top, reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


# ------------------------------------------------------------------ item 1: a list that keeps every column
def test_a_list_that_keeps_every_column_is_a_step_in_source_order_even_when_the_columns_are_used(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Total", "SUM(sales[amount])")
        before_tables = tables(controller)
        listed = ["qty", "id", "region", "amount"]  # every column, in another order
        assert keep_columns(controller, sid, listed) is True, controller.statusMessage
        assert controller.statusMessage == "Kept 4 columns, removed 0: 4 columns, 7 rows."
        assert record(controller)["derived"]["steps"] == [{"op": "keep_columns", "columns": listed}]
        assert controller._active_store_candidate.headers == HEADERS, "the engine keeps the table's own order"
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, HEADERS)
        assert len(tables(controller)) == len(before_tables) + 1, "one step, one new table"
        assert controller._measure_values["Total"] == f"{sum(r[2] for r in ROWS):,}"
        assert controller.dirty is True
        # The same list again is a second step (it is a legitimate step, like a row step that removes nothing).
        assert keep_columns(controller, sid, HEADERS) is True
        assert len(record(controller)["derived"]["steps"]) == 2
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == HEADERS
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, HEADERS)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_keeping_the_only_column_is_allowed_and_names_one_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_columns(controller, sid, ["id"]) is True
        assert controller.statusMessage == "Kept 1 column, removed 3: 1 column, 7 rows."
        assert keep_columns(controller, sid, ["id"]) is True
        assert controller.statusMessage == "Kept 1 column, removed 0: 1 column, 7 rows."
        assert [s["op"] for s in record(controller)["derived"]["steps"]] == ["keep_columns", "keep_columns"]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ item 2: singular and plural
@pytest.mark.parametrize(
    "run, text",
    [
        (lambda c, s: keep_top(c, s, 1), "Kept the top 1 row: 4 columns, 1 row."),
        (lambda c, s: keep_top(c, s, 0), "Kept the top 0 rows: 4 columns, 0 rows."),
        (lambda c, s: keep_top(c, s, 2), "Kept the top 2 rows: 4 columns, 2 rows."),
        (lambda c, s: remove_top(c, s, 6), "Removed the top 6 rows: 4 columns, 1 row."),
        (lambda c, s: remove_top(c, s, 1), "Removed the top 1 row: 4 columns, 6 rows."),
        (lambda c, s: keep_columns(c, s, ["id"]), "Kept 1 column, removed 3: 1 column, 7 rows."),
        (lambda c, s: keep_columns(c, s, ["id", "qty"]), "Kept 2 columns, removed 2: 2 columns, 7 rows."),
    ],
)
def test_status_texts_use_the_singular_for_one_and_the_plural_otherwise(tmp_path: Path, run: Any, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert run(controller, sid) is True
        assert controller.statusMessage == text
    finally:
        controller._close_project_store()


def test_a_remove_that_leaves_one_column_says_one_column(tmp_path: Path) -> None:
    from tests.store_column_step_support import remove

    controller, sid = make_controller(tmp_path, headers=["a", "b"], rows=[[1, 2], [3, 4]])
    try:
        assert remove(controller, sid, "b") is True
        assert controller.statusMessage == "Removed column 'b': 1 column, 2 rows."
        assert keep_top(controller, sid, 1) is True
        assert controller.statusMessage == "Kept the top 1 row: 1 column, 1 row."
    finally:
        controller._close_project_store()


def test_the_store_limit_text_says_one_row_for_a_one_row_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 1) is True
        assert controller.keepTopStoreRows(sid, 2_000_000) is False
        assert controller.statusMessage == (
            "The number of rows must be a whole number from 0 to 1,000,000, the most a large-data table can hold. "
            "This table has 1 row."
        )
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ item 3: the grid after a failed swap
GRID_ROWS = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 2001)]  # 2,000 rows: pages of 500


def grid_state(controller: StudioController) -> dict[str, Any]:
    grid = controller._store_table_model
    return {
        "page": grid.currentPage,
        "pages": grid.pageCount,
        "total": grid._total_rows,
        "filtered": grid._filtered_rows,
        "sort": (grid.sortColumn, grid._sort_direction),
        "filter": {name: grid.columnFilter(name) for name in ("qty", "region")},
        "first_rows": [dict(r) for r in grid._rows[:3]],
        "headers": list(grid._headers),
    }


SWAP_COMMANDS = {
    "keep_top": lambda c, s: keep_top(c, s, 1900),
    "remove_top": lambda c, s: remove_top(c, s, 5),
    "keep_columns_all": lambda c, s: keep_columns(c, s, ["id", "region", "amount", "qty"]),
    "keep_columns_some": lambda c, s: keep_columns(c, s, ["id", "amount", "qty"]),
    "keep_columns_drop_sorted": lambda c, s: keep_columns(c, s, ["id", "region", "qty"]),  # drops the sorted column
    "keep_columns_drop_filtered": lambda c, s: keep_columns(c, s, ["id", "region", "amount"]),  # drops the filtered column
    "rename": lambda c, s: rename(c, s, "id", "ident"),
    "move": lambda c, s: move(c, s, "amount", "left"),
}


@pytest.mark.parametrize("command", sorted(SWAP_COMMANDS))
def test_a_failed_swap_gives_the_grid_back_with_its_page_filter_and_sort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        grid = controller._store_table_model
        grid.setColumnFilter("qty", "greater_than", "0")  # 1,500 rows: three pages
        grid.sortByColumn(HEADERS.index("amount"))
        grid.sortByColumn(HEADERS.index("amount"))  # descending
        grid.nextPage()
        assert grid.pageCount == 3 and grid.currentPage == 2
        before_grid = grid_state(controller)
        assert before_grid["sort"] == ("amount", "descending") and before_grid["filter"]["qty"]
        before = snapshot(controller)
        real = controller._refresh_model_view
        calls = {"n": 0}

        def failing_once() -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("the model view broke")
            real()

        monkeypatch.setattr(controller, "_refresh_model_view", failing_once)
        assert SWAP_COMMANDS[command](controller, sid) is True
        monkeypatch.setattr(controller, "_refresh_model_view", real)
        assert calls["n"] >= 1, "the swap failure was injected"
        assert controller.statusMessage.startswith("Could not")
        assert_unchanged(controller, before)
        after_grid = grid_state(controller)
        assert after_grid == before_grid
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ item 4: the collapse marker after a discard-open
MOVE_HEADERS = ["a", "b", "c", "d"]
MOVE_ROWS = [[f"{h}{i}" for h in MOVE_HEADERS] for i in range(3)]


def _steps(controller: StudioController) -> list[dict[str, Any]]:
    return record(controller)["derived"]["steps"]


def _replay_matches(controller: StudioController, tmp_path: Path, name: str) -> None:
    """Save, close and reopen: the saved steps rebuild the table the window shows now (headers and every cell)."""
    shown_headers = list(controller._active_store_candidate.headers)
    shown_cells = table_rows(controller)
    project_path = tmp_path / f"{name}.npa"
    assert controller._save_to(project_path) is True
    controller._dirty = False
    controller._close_project_store()
    reopened = reopen(project_path)
    try:
        assert reopened._active_store_candidate.headers == shown_headers
        assert table_rows(reopened) == shown_cells
    finally:
        reopened._close_project_store()


def test_a_move_after_a_discard_open_gives_the_right_step_list_and_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def discard(parent: Any, title: str, text: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(title)
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(QMessageBox, "question", staticmethod(discard))
    controller, sid = make_controller(tmp_path, headers=MOVE_HEADERS, rows=MOVE_ROWS)
    try:
        assert move(controller, sid, "c", "left") is True  # saved below: a, c, b, d
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved_steps = [dict(s) for s in _steps(controller)]
        assert move(controller, sid, "c", "left") is True  # collapses into the same step: c, a, b, d (not saved)
        assert len(_steps(controller)) == 1 and controller._active_store_candidate.headers == ["c", "a", "b", "d"]
        # Discard: the same window opens the saved project again (the unsaved move is lost).
        assert controller.dirty is True and controller.open_project_path(project_path) is True
        assert asked == ["Unsaved project changes"], "the open really was a discard of unsaved changes"
        assert _steps(controller) == saved_steps and controller._active_store_candidate.headers == ["a", "c", "b", "d"]
        assert move(controller, sid, "c", "left") is True
        assert _steps(controller) == [*saved_steps, {"op": "reorder_columns", "columns": ["c", "a", "b", "d"]}]
        assert controller._active_store_candidate.headers == ["c", "a", "b", "d"]
        assert table_rows(controller) == expected_cells(MOVE_HEADERS, MOVE_ROWS, ["c", "a", "b", "d"])
        assert move(controller, sid, "c", "right") is True  # the move just made collapses again
        assert len(_steps(controller)) == 2 and controller._active_store_candidate.headers == ["a", "c", "b", "d"]
        _replay_matches(controller, tmp_path, "after_discard")
    finally:
        controller._close_project_store()


def test_a_stale_marker_never_collapses_a_step_that_is_not_a_move(tmp_path: Path) -> None:
    """Only a last step that is a reorder is replaced by a move. A marker that outlived its move (forged here, the
    way a discard-open without the close would leave it) must not swallow a Keep columns step, whose column list
    equals the table's headers just as a reorder's does: dropping it would bring the removed column back."""
    controller, sid = make_controller(tmp_path, headers=MOVE_HEADERS, rows=MOVE_ROWS)
    try:
        assert keep_columns(controller, sid, ["a", "b", "c"]) is True  # "d" is removed
        assert controller._active_store_candidate.headers == ["a", "b", "c"]
        controller._store_last_move = (sid, record(controller)["table"], "c")  # the marker of a move of "c" on this table
        assert move(controller, sid, "c", "left") is True
        assert [s["op"] for s in _steps(controller)] == ["keep_columns", "reorder_columns"], "Keep columns is still a step"
        assert controller._active_store_candidate.headers == ["a", "c", "b"]
        assert table_rows(controller) == expected_cells(MOVE_HEADERS, MOVE_ROWS, ["a", "c", "b"])
        _replay_matches(controller, tmp_path, "stale_marker")
    finally:
        controller._close_project_store()


def test_a_stale_marker_never_collapses_a_rename(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, headers=MOVE_HEADERS, rows=MOVE_ROWS)
    try:
        assert rename(controller, sid, "a", "z") is True
        controller._store_last_move = (sid, record(controller)["table"], "d")
        assert move(controller, sid, "d", "left") is True
        assert [s["op"] for s in _steps(controller)] == ["rename_column", "reorder_columns"], "the rename is still a step"
        assert controller._active_store_candidate.headers == ["z", "b", "d", "c"]
        assert table_rows(controller) == expected_cells(MOVE_HEADERS, MOVE_ROWS, ["z", "b", "d", "c"], {"z": "a"})
        _replay_matches(controller, tmp_path, "stale_marker_rename")
    finally:
        controller._close_project_store()


def test_a_stale_marker_of_another_table_or_column_still_gives_a_replayable_step_list(tmp_path: Path) -> None:
    """The table and column parts of the marker only save a step: a reorder that lists every column ends in the same
    order whatever step it replaces, so the replay of the list is right either way (this pins that reason)."""
    controller, sid = make_controller(tmp_path, headers=MOVE_HEADERS, rows=MOVE_ROWS)
    try:
        assert move(controller, sid, "c", "left") is True  # a, c, b, d
        controller._store_last_move = (sid, "some_other_table", "d")  # the right column, another table
        assert move(controller, sid, "d", "left") is True  # a, c, d, b
        assert len(_steps(controller)) == 2, "another table's marker does not collapse"
        controller._store_last_move = (sid, record(controller)["table"], "c")  # the right table, another column
        assert move(controller, sid, "d", "left") is True  # a, d, c, b
        assert controller._active_store_candidate.headers == ["a", "d", "c", "b"]
        assert table_rows(controller) == expected_cells(MOVE_HEADERS, MOVE_ROWS, ["a", "d", "c", "b"])
        _replay_matches(controller, tmp_path, "other_marker")
    finally:
        controller._close_project_store()
