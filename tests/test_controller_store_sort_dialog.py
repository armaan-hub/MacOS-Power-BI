"""E2a-2 S4: the header menu entry "Sort rows (permanent step)…" and its dialog, in the real window (offscreen).

Same contract as the other dialogs: a refusal found BEFORE the job (the step cap, a wrong table) stays inside the dialog
as a label; a refusal found only in the job (unusual number forms) cannot stay (the dialog closes when the job starts),
so it shows in the status line of the window. Rows are compared with the engine's own answer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.project import STORE_DERIVED_MAX_STEPS
from tests.store_sort_step_support import HEADERS_S, ROWS_S, engine_cells, sort, store_cells, write_csv
from tests.store_value_menu_support import (
    FIXTURES,
    NAMES,
    POSITIONS,
    TEXTS,
    Window,
    child,
    click,
    finish,
    item,
    make_controller,
    no_blocking_dialogs,
    no_modal_window_left,
    open_menu,
    qapp,
    record,
    status_bar_shows,
    table_rows,
    text_of,
    trigger,
    visible,
    wait_for_job,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")
EXOTIC = "The column holds numbers in a form the store cannot order exactly yet."
WORD, AMOUNT = 2, 1


def _open_sort(window: Window, index: int) -> None:
    window.right_click_header(index)
    trigger(window, index, "sort")
    assert visible(window, "dataViewSortRowsDialog")


def _wait(window: Window, controller: StudioController) -> None:
    wait_for_job(controller)
    window.process()


# ------------------------------------------------------------------------------------------ the menu entry


def test_the_entry_sits_after_replace_values_and_before_undo_last_step_and_shows_for_a_store_csv_table(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        open_menu(window, WORD)
        assert POSITIONS["sort"] == POSITIONS["replace"] + 1 and POSITIONS["undo"] == POSITIONS["sort"] + 4
        assert item(window, WORD, POSITIONS["replace"], "text") == "Replace values…"
        assert item(window, WORD, POSITIONS["sort"], "text") == TEXTS["sort"] == "Sort rows (permanent step)…"
        assert item(window, WORD, POSITIONS["sort"], "objectName") == f"dataColumn{NAMES['sort']}_{WORD}" == f"dataColumnSortRows_{WORD}"
        assert item(window, WORD, POSITIONS["sort"], "visible") is True and item(window, WORD, POSITIONS["sort"], "height") > 0
        assert item(window, WORD, POSITIONS["undo"], "text") == "Undo last step"
        assert window.in_header(WORD, "headerColumnMenu.count") == POSITIONS["undo"] + 1, "Undo last step stays last"
    finally:
        finish(window, controller)


def test_the_entry_is_hidden_for_an_in_memory_table_and_refuses_by_name(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert item(window, 0, POSITIONS["sort"], "text") == TEXTS["sort"]
        assert item(window, 0, POSITIONS["sort"], "visible") is False
        assert item(window, 0, POSITIONS["sort"], "height") == 0
        trigger(window, 0, "sort", open_first=False)
        assert visible(window, "dataViewSortRowsDialog") is True, "the dialog opens; its OK refuses inside it"
        click(window, "dataViewSortRowsOk")
        assert controller.statusMessage == "Sort rows is available only for large-data tables imported from CSV."
        assert text_of(window, "dataViewSortRowsRefusal") == controller.statusMessage
    finally:
        window.close()


# ------------------------------------------------------------------------------------------ the dialog


def test_the_dialog_names_the_column_defaults_to_ascending_and_says_the_change_is_for_good(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        _open_sort(window, WORD)
        assert text_of(window, "dataViewSortRowsColumn") == "Sort the rows by column 'word'"
        assert child(window, "dataViewSortRowsAscending").property("checked") is True
        assert child(window, "dataViewSortRowsDescending").property("checked") is False
        assert text_of(window, "dataViewSortRowsAscending") == "Ascending" and text_of(window, "dataViewSortRowsDescending") == "Descending"
        note = text_of(window, "dataViewSortRowsNote")
        assert "changes the order of the stored rows for good (until Undo last step)" in note
        assert "grid's own header sort is a view setting and stays untouched" in note
        assert visible(window, "dataViewSortRowsRefusal") is False
        assert text_of(window, "dataViewSortRowsOk") == "OK" and text_of(window, "dataViewSortRowsCancel") == "Cancel"
    finally:
        finish(window, controller)


@pytest.mark.parametrize("direction,button", [("asc", "dataViewSortRowsAscending"), ("desc", "dataViewSortRowsDescending")])
@pytest.mark.parametrize("index,column", [(WORD, "word"), (AMOUNT, "amount")])
def test_ok_sorts_in_the_chosen_direction_closes_the_dialog_and_gives_the_engines_rows(
    tmp_path: Path, index: int, column: str, direction: str, button: str
) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        _open_sort(window, index)
        click(window, button)
        click(window, "dataViewSortRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewSortRowsDialog") is False, controller.statusMessage
        assert record(controller)["derived"]["steps"] == [sort(column, direction)]
        assert store_cells(controller) == engine_cells(ROWS_S, [sort(column, direction)])
        assert controller.statusMessage.startswith(
            f"Sorted rows by {column!r} {'ascending' if direction == 'asc' else 'descending'}")
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_cancel_closes_the_dialog_without_a_step(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        _open_sort(window, WORD)
        click(window, "dataViewSortRowsDescending")
        click(window, "dataViewSortRowsCancel")
        window.process()
        assert visible(window, "dataViewSortRowsDialog") is False
        assert "derived" not in record(controller) and controller._large_import_job is None
        # opened again, it starts from Ascending with no old text
        _open_sort(window, AMOUNT)
        assert child(window, "dataViewSortRowsAscending").property("checked") is True
        assert text_of(window, "dataViewSortRowsColumn") == "Sort the rows by column 'amount'"
    finally:
        finish(window, controller)


def test_a_refusal_found_before_the_job_stays_inside_the_dialog_and_a_click_clears_it(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        rec = record(controller)
        rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                          "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                          "steps": [{"op": "keep_top_rows", "count": 12}] * STORE_DERIVED_MAX_STEPS}
        _open_sort(window, WORD)
        click(window, "dataViewSortRowsOk")
        window.process()
        assert visible(window, "dataViewSortRowsDialog") is True, "a refusal before the job keeps the dialog open"
        assert text_of(window, "dataViewSortRowsRefusal") == CAP_TEXT
        assert controller.statusMessage == CAP_TEXT and controller._large_import_job is None
        click(window, "dataViewSortRowsDescending")
        assert visible(window, "dataViewSortRowsRefusal") is False and visible(window, "dataViewSortRowsDialog") is True
    finally:
        finish(window, controller)


def test_a_refusal_found_only_in_the_job_closes_the_dialog_and_shows_in_the_status_line(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, ["id", "x"], [["r1", "1e5"], ["r2", "1_000"], ["r3", "4"]])
    window = Window(controller)
    try:
        before = table_rows(controller)
        _open_sort(window, 1)
        click(window, "dataViewSortRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewSortRowsDialog") is False, "the dialog closed when the job started"
        words = EXOTIC + " Column 'x', row 1 holds '1e5': remove or replace it first."
        assert controller.statusMessage == words
        assert status_bar_shows(window, words), "the text must be visible in the real status line"
        assert "derived" not in record(controller) and table_rows(controller) == before
        assert controller._large_import_job is None and controller._project_store.is_commit_pending is False
        assert no_modal_window_left(window)
        _open_sort(window, 0)
        assert visible(window, "dataViewSortRowsRefusal") is False
    finally:
        finish(window, controller)


def test_a_sort_through_the_dialog_leaves_the_grids_own_header_sort_alone_and_can_be_undone_from_the_menu(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_S, ROWS_S)
    window = Window(controller)
    try:
        grid = controller._store_table_model
        grid.sortByColumn(HEADERS_S.index("day"))
        assert (grid.sortColumn, grid.sortDirection) == ("day", "ascending")
        _open_sort(window, WORD)
        click(window, "dataViewSortRowsDescending")
        click(window, "dataViewSortRowsOk")
        _wait(window, controller)
        assert (grid.sortColumn, grid.sortDirection) == ("day", "ascending"), "the view setting stays untouched"
        assert store_cells(controller) == engine_cells(ROWS_S, [sort("word", "desc")])
        open_menu(window, 0)
        window.wait_header(0, f"headerColumnMenu.itemAt({POSITIONS['undo']}).height > 0", True)
        assert item(window, 0, POSITIONS["undo"], "text") == "Undo last step: Sorted rows by 'word' descending"
        trigger(window, 0, "undo")
        window.process()
        assert "derived" not in record(controller) and controller.canUndoStoreStep is False
        assert store_cells(controller) == [[str(v) for v in r] for r in ROWS_S]
    finally:
        finish(window, controller)
