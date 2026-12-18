"""E2a-2 S4: the sort step (Sort rows, a permanent step) through the controller on a real imported CSV store project.

The reference for every order is the in-memory engine (``apply_transformations``) run on the same source rows and the
same steps, plus plain-Python orders for the cases that name one; a wrong rule shows as an AssertionError.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, load_project, validate_project
from analytics_studio.store.session import ProjectStore
from tests.store_sort_step_support import (
    FIXTURES,
    HEADERS_S,
    ROWS_S,
    assert_unchanged,
    cells_of,
    derived_name,
    engine_cells,
    export_rows,
    make_controller,
    no_blocking_dialogs,
    py_numeric_order,
    qapp,
    raw_name,
    record,
    run,
    set_measure,
    snapshot,
    sort,
    store_cells,
    tables,
    wait_for_job,
)
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import keep_top, remove_top, reopen, rn_values

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")
GRID_NOTE = "A grid filter is still on; use Clear filter on the filtered column to see all rows."


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_S, ROWS_S)


def _sorted(controller: StudioController, sid: str, column: str, direction: str) -> bool:
    return run(controller, "sortStoreRows", sid, column, direction)


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")


def _way(direction: str) -> str:
    return "ascending" if direction == "asc" else "descending"


# ------------------------------------------------------------------ the answer is the engine's answer


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("column", HEADERS_S)
def test_a_sort_gives_the_engines_order_for_every_kind_of_column(tmp_path: Path, column: str, direction: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        types_before = dict(controller._active_store_candidate.model_types)
        physical_before = list(controller._active_store_candidate.physical_types)
        cards = {k: controller._measure_values[k] for k in ("Rows",)}
        assert _sorted(controller, sid, column, direction) is True, controller.statusMessage
        assert controller.statusMessage == (
            f"Sorted rows by {column!r} {_way(direction)}: {len(HEADERS_S)} columns, {len(ROWS_S)} rows."
        )
        expected = engine_cells(ROWS_S, [sort(column, direction)])
        assert store_cells(controller) == expected
        assert sorted(map(tuple, expected)) == sorted(map(tuple, cells_of(ROWS_S))), "a sort never changes the rows"
        assert record(controller)["derived"]["steps"] == [sort(column, direction)]
        candidate = controller._active_store_candidate
        assert candidate.row_count == record(controller)["row_count"] == len(ROWS_S)
        assert candidate.headers == HEADERS_S and record(controller)["headers"] == HEADERS_S
        assert candidate.model_types == types_before and list(candidate.physical_types) == physical_before
        assert rn_values(controller) == list(range(len(ROWS_S))), "the new row numbers are dense and start at 0"
        assert controller._measure_values["Rows"] == cards["Rows"]
        assert controller._store_table_model._total_rows == len(ROWS_S)
        assert export_rows(controller, tmp_path / "out.csv") == [HEADERS_S, *expected]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_a_number_column_sorts_numerically_with_ties_and_empties_in_the_documented_places(tmp_path: Path, direction: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "amount", direction) is True, controller.statusMessage
        amount = HEADERS_S.index("amount")
        empty_rows = [r for r in ROWS_S if str(r[amount]) == ""]
        numbers = [r for r in py_numeric_order(ROWS_S, "amount", direction) if str(r[amount]) != ""]
        # Power BI (TASK 80): empty cells first when ascending, last when descending
        expected = empty_rows + numbers if direction == "asc" else numbers + empty_rows
        assert store_cells(controller) == cells_of(expected)
        # the ties 5, 5.0, 05, +5, 5. keep their file order in BOTH directions
        ids = [r[0] for r in store_cells(controller)]
        assert [i for i in ids if i in ("r02", "r03", "r04", "r05", "r11")] == ["r02", "r03", "r04", "r05", "r11"]
        assert ids[0 if direction == "asc" else -1] == "r08"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_a_text_column_sorts_in_code_point_order_with_empties_last_and_a_spaces_only_cell_not_empty(
    tmp_path: Path, direction: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "word", direction) is True, controller.statusMessage
        words = [r[2] for r in store_cells(controller)]
        full = [w for w in (r[2] for r in ROWS_S) if w != ""]
        if direction == "asc":  # Power BI (TASK 80): the empty cell first when ascending
            assert words[0] == "" and words[1:] == sorted(full)
        else:
            assert words[:-1] == sorted(full, reverse=True) and words[-1] == ""
        assert "   " in words[:-1], "a cell of spaces is a text cell, not an empty one"
        # equal texts ("apple" twice) keep their file order in both directions
        ids = [r[0] for r in store_cells(controller) if r[2] == "apple"]
        assert ids == ["r03", "r12"]
    finally:
        controller._close_project_store()


def test_a_column_with_numbers_and_one_word_sorts_as_text(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "code", "asc") is True, controller.statusMessage
        codes = [r[3] for r in store_cells(controller)]
        present = [c for c in (r[3] for r in ROWS_S) if c != ""]
        assert codes[0] == "" and codes[1:] == sorted(present)  # the empty cell first; "10" comes before "2"
        assert codes.index("10") < codes.index("2")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ model types, labels, undo


def test_a_sort_is_allowed_on_a_text_a_number_and_a_date_typed_column_and_keeps_every_type_and_the_stats(tmp_path: Path) -> None:
    from tests.store_value_step_support import HEADERS_V, ROWS_V

    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        types = dict(controller._active_store_candidate.model_types)
        assert set(types.values()) >= {"text", "date"} and types["qty"] not in ("text", "date"), types
        stats_before = controller._active_store_candidate.stats.columns
        for column in ("name", "qty", "day"):
            assert run(controller, "sortStoreRows", sid, column, "desc") is True, controller.statusMessage
            assert controller._active_store_candidate.model_types == types
            assert controller._active_store_candidate.stats.columns == stats_before, "a sort does not change the statistics"
            assert store_cells(controller) == engine_cells(ROWS_V, [sort(column, "desc")], HEADERS_V)
            assert undo(controller, sid) is True
        assert store_cells(controller) == [[str(v) for v in r] for r in ROWS_V]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("direction,way", [("asc", "ascending"), ("desc", "descending")])
def test_the_status_and_the_undo_label_name_the_column_and_the_direction(tmp_path: Path, direction: str, way: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "word", direction) is True
        assert controller.statusMessage.startswith(f"Sorted rows by 'word' {way}: ")
        assert controller.undoStoreStepLabel == f"Undo last step: Sorted rows by 'word' {way}"
    finally:
        controller._close_project_store()


def test_no_grid_filter_sentence_appears_for_a_sort_even_with_a_grid_quick_filter_on(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        grid = controller._store_table_model
        grid.setColumnFilter("word", "contains", "p")
        assert list(grid.activeFilterColumns) == ["word"]
        assert _sorted(controller, sid, "amount", "asc") is True, controller.statusMessage
        assert GRID_NOTE not in controller.statusMessage and "grid filter" not in controller.statusMessage
        assert list(grid.activeFilterColumns) == ["word"], "the quick filter is a view setting and stays"
    finally:
        controller._close_project_store()


def test_undo_after_a_sort_restores_the_table_the_cells_the_cards_and_the_measures(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        set_measure(controller, "Id Count", "COUNTROWS(sales) + 1")
        before = full_state(controller)
        assert _sorted(controller, sid, "word", "desc") is True
        assert store_cells(controller) != cells_of(ROWS_S)
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        assert store_cells(controller) == cells_of(ROWS_S)
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ save, close, reopen


@pytest.mark.parametrize("column,direction", [("amount", "desc"), ("word", "asc"), ("day", "desc")])
def test_a_sort_survives_save_close_reopen_and_is_not_replayed(tmp_path: Path, column: str, direction: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        assert _sorted(controller, sid, column, direction) is True, controller.statusMessage
        expected = engine_cells(ROWS_S, [sort(column, direction)])
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [sort(column, direction)]
        loaded, recovered = load_project(project_path)
        assert recovered is False and validate_project(loaded)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == [sort(column, direction)]
            assert store_cells(reopened) == expected, "the derived table holds the sorted rows as they were saved"
            assert reopened._active_store_candidate.row_count == len(ROWS_S)
            assert reopened._measure_values["Rows"] == str(len(ROWS_S))
            assert reopened._store_table_model._total_rows == len(ROWS_S)
            # a second sort on the reopened table is stable on the first one's order
            assert run(reopened, "sortStoreRows", sid, "day" if column != "day" else "id", "asc") is True, \
                reopened.statusMessage
            other = "day" if column != "day" else "id"
            assert store_cells(reopened) == engine_cells(ROWS_S, [sort(column, direction), sort(other, "asc")])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains with other steps


def _rows_after(steps: list[dict[str, Any]]) -> list[list[str]]:
    return engine_cells(ROWS_S, steps)


@pytest.mark.parametrize("first", [
    {"op": "remove_top_rows", "count": 3},
    {"op": "keep_top_rows", "count": 9},
    {"op": "filter_rows", "column": "word", "operator": "does_not_contain", "value": "e"},
    {"op": "remove_duplicates", "columns": ["amount"]},
])
@pytest.mark.parametrize("column,direction", [("amount", "asc"), ("word", "desc"), ("id", "desc")])
def test_a_sort_after_row_dropping_steps_does_not_assume_the_row_numbers_are_the_file_order(
    tmp_path: Path, first: dict[str, Any], column: str, direction: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        if first["op"] == "remove_top_rows":
            assert remove_top(controller, sid, first["count"]) is True
        elif first["op"] == "keep_top_rows":
            assert keep_top(controller, sid, first["count"]) is True
        elif first["op"] == "filter_rows":
            assert run(controller, "filterStoreRows", sid, first["column"], first["operator"], first["value"]) is True
        else:
            assert run(controller, "removeStoreDuplicates", sid, first["columns"]) is True
        assert _sorted(controller, sid, column, direction) is True, controller.statusMessage
        assert store_cells(controller) == _rows_after([first, sort(column, direction)])
        assert rn_values(controller) == list(range(len(store_cells(controller))))
    finally:
        controller._close_project_store()


def test_a_sort_then_remove_top_rows_keeps_the_sorted_top_rows(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "amount", "desc") is True
        assert remove_top(controller, sid, 4) is True
        steps = [sort("amount", "desc"), {"op": "remove_top_rows", "count": 4}]
        assert store_cells(controller) == _rows_after(steps)
        assert keep_top(controller, sid, 3) is True
        assert store_cells(controller) == _rows_after([*steps, {"op": "keep_top_rows", "count": 3}])
    finally:
        controller._close_project_store()


def test_remove_top_rows_then_sort_sorts_only_the_rows_that_are_left(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert remove_top(controller, sid, 5) is True
        assert _sorted(controller, sid, "word", "asc") is True
        assert len(store_cells(controller)) == len(ROWS_S) - 5
        assert store_cells(controller) == _rows_after([{"op": "remove_top_rows", "count": 5}, sort("word", "asc")])
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("first,second", [(("amount", "asc"), ("word", "desc")), (("word", "desc"), ("amount", "asc")),
                                          (("day", "asc"), ("code", "desc"))])
def test_a_second_sort_is_stable_on_the_order_of_the_first(tmp_path: Path, first: tuple[str, str], second: tuple[str, str]) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, *first) is True
        assert _sorted(controller, sid, *second) is True, controller.statusMessage
        assert store_cells(controller) == _rows_after([sort(*first), sort(*second)])
        assert record(controller)["derived"]["steps"] == [sort(*first), sort(*second)]
    finally:
        controller._close_project_store()


def test_sort_then_filter_then_undo_goes_back_to_the_sorted_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        assert _sorted(controller, sid, "amount", "desc") is True
        after_sort = full_state(controller)
        assert run(controller, "filterStoreRows", sid, "word", "contains", "p") is True
        assert len(store_cells(controller)) < len(ROWS_S)
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == after_sort
        assert store_cells(controller) == engine_cells(ROWS_S, [sort("amount", "desc")])
    finally:
        controller._close_project_store()


def test_the_grid_pages_show_the_new_order_from_the_first_page_and_on_a_scrolled_page(tmp_path: Path) -> None:
    rows = [[i, f"R{i % 3}", (i * 7) % 101, i % 4] for i in range(1, 1201)]  # 1,200 rows: three pages of 500
    headers = ["id", "region", "amount", "qty"]
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert run(controller, "sortStoreRows", sid, "amount", "desc") is True, controller.statusMessage
        expected = engine_cells(rows, [sort("amount", "desc")], headers)
        grid = controller._store_table_model
        assert grid.pageCount == 3 and grid.currentPage == 1
        assert [str(r["id"]) for r in grid._rows] == [r[0] for r in expected[:500]]
        grid.nextPage()
        assert grid.currentPage == 2
        assert [str(r["id"]) for r in grid._rows] == [r[0] for r in expected[500:1000]]
        grid.nextPage()
        assert [str(r["id"]) for r in grid._rows] == [r[0] for r in expected[1000:]]
        assert export_rows(controller, tmp_path / "out.csv") == [headers, *expected]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ limits: the cap, the empty table, Reload


def _set_up_cap(controller: StudioController, steps: int) -> None:
    rec = record(controller)
    rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                      "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                      "steps": [{"op": "keep_top_rows", "count": 12}] * steps}


def test_a_sort_is_step_256_and_the_next_command_is_refused(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert _sorted(controller, sid, "amount", "asc") is True, controller.statusMessage
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        before = snapshot(controller)
        assert controller.sortStoreRows(sid, "word", "asc") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_sort_of_an_empty_table_is_the_engines_answer(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        assert run(controller, "filterStoreRows", sid, "word", "equals", "no such word") is True
        assert store_cells(controller) == []
        assert _sorted(controller, sid, "amount", "desc") is True, controller.statusMessage
        assert engine_cells([], [sort("amount", "desc")]) == []
        assert store_cells(controller) == [] and controller._active_store_candidate.row_count == 0
        assert controller.statusMessage == "Sorted rows by 'amount' descending: 5 columns, 0 rows."
        assert controller._measure_values["Rows"] == "0"
        assert controller._save_to(tmp_path / "p.npa") is True
    finally:
        controller._close_project_store()


def test_reload_clears_a_sort_step_after_the_confirm_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert _sorted(controller, sid, "word", "asc") is True
        g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
        asked: list[str] = []

        def question(parent, title, text, *args, **kwargs):
            asked.append(text)
            return QMessageBox.StandardButton.No

        monkeypatch.setattr(QMessageBox, "question", question)
        before = snapshot(controller)
        assert controller.reloadLargeTable() is False
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        assert "1 step)" in asked[0]
        assert_unchanged(controller, before)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        g2 = ProjectStore.table_name(sid, 2)
        assert "derived" not in record(controller) and record(controller)["table"] == g2
        assert store_cells(controller) == cells_of(ROWS_S), "the reloaded table is in file order again"
        assert tables(controller) == sorted([g1, d1, g2])
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the Active wrapper


def test_the_active_wrapper_sorts_the_table_the_grid_shows_and_refuses_an_in_memory_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.sortActiveStoreRows("amount", "desc") is True
        wait_for_job(controller)
        assert store_cells(controller) == engine_cells(ROWS_S, [sort("amount", "desc")])
        assert controller.statusMessage.startswith("Sorted rows by 'amount' descending")
    finally:
        controller._close_project_store()
    from analytics_studio.file_import import parse_file
    from tests.store_sort_step_support import write_csv

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    plain = StudioController()
    assert plain._commit_import(source, parse_file(source)) is True
    assert plain.sortActiveStoreRows("a", "asc") is False
    assert plain.statusMessage == "Sort rows is available only for large-data tables imported from CSV."
