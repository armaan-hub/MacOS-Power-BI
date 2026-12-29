"""E2a-2 S5b: the six date filters (is before, is after, is on or after, is on or before, is earliest, is latest)
through the controller on a real imported CSV store project.

The reference for every answer is the in-memory engine (``apply_transformations``) run on the same source rows and the
same steps: its rows, or its own error. A named refusal where the engine succeeds is allowed; a different row set or a
different error never is.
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
from tests.store_date_step_support import (
    DATE_OPERATORS,
    DATE_PHRASES,
    FIXTURES,
    HEADERS_D,
    NAMED_REFUSALS,
    ROWS_D,
    VALUE_OPERATORS,
    as_date,
    assert_unchanged,
    cells_of,
    date_filter,
    derived_name,
    engine_outcome,
    export_rows,
    filter_step,
    make_controller,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    set_measure,
    snapshot,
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
TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"
# Values in several forms: a plain date, a datetime to the minute, a datetime with a fraction of 3 digits.
VALUES = ["2026-01-05", "2026-01-05 10:00", "2026-01-05T10:00:00.250"]
# Columns the store must answer exactly (no named refusal is allowed for them). The app types "word" and "bad" as
# text, which the engine's type rule refuses for a date filter, so the test gives them the type "date" first.
EXACT_COLUMNS = ["day", "stamp", "fine", "tie", "num", "word", "bad"]
FORCED_TYPE_COLUMNS = ("word", "bad")
# Columns where the engine raises (naive against aware) or the store refuses by name.
HARD_COLUMNS = ["aware", "mixed", "odd"]


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_D, ROWS_D)


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")


def _cases(column: str) -> list[tuple[str, str]]:
    return [(op, value) for op in DATE_OPERATORS for value in (VALUES if op in VALUE_OPERATORS else [""])]


# ------------------------------------------------------------------ the answer is the engine's answer


@pytest.mark.parametrize("column", EXACT_COLUMNS)
def test_every_operator_gives_the_engines_rows_on_a_column_the_store_reads_exactly(tmp_path: Path, column: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        if column in FORCED_TYPE_COLUMNS:
            as_date(controller, column)
        types_before = dict(controller._active_store_candidate.model_types)
        for operator, value in _cases(column):
            kind, expected = engine_outcome(ROWS_D, [filter_step(column, operator, value)])
            assert kind == "ok", (column, operator, value, expected)
            assert date_filter(controller, sid, column, operator, value) is True, controller.statusMessage
            assert store_cells(controller) == expected, (column, operator, value)
            assert record(controller)["derived"]["steps"] == [filter_step(column, operator, value)]
            candidate = controller._active_store_candidate
            assert candidate.row_count == record(controller)["row_count"] == len(expected)
            assert candidate.model_types == types_before and candidate.headers == HEADERS_D
            assert rn_values(controller) == list(range(len(expected))), "the new row numbers are dense and start at 0"
            assert controller._measure_values["Rows"] == str(len(expected))
            assert controller._store_table_model._total_rows == len(expected)
            assert undo(controller, sid) is True, controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("column", HARD_COLUMNS)
def test_on_aware_mixed_and_unusual_columns_the_engines_error_is_the_answer_and_a_named_refusal_is_the_only_other_one(
    tmp_path: Path, column: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        saw_error = saw_refusal = False
        for operator, value in _cases(column):
            kind, expected = engine_outcome(ROWS_D, [filter_step(column, operator, value)])
            before = snapshot(controller)
            started = controller.filterStoreRows(sid, column, operator, value)
            assert started is True, controller.statusMessage  # the pre-check never knows the column's content
            wait_for_job(controller)
            status = controller.statusMessage
            if kind == "error":
                assert isinstance(expected, TypeError) and str(expected) == TYPE_ERROR
                assert status == TYPE_ERROR, (column, operator, value, status)
                saw_error = True
                assert_unchanged(controller, before)
            elif "derived" in record(controller):
                assert store_cells(controller) == expected, (column, operator, value)
                assert undo(controller, sid) is True
            else:
                assert status in NAMED_REFUSALS, (column, operator, value, status)
                saw_refusal = True
                assert_unchanged(controller, before)
        assert saw_error or saw_refusal
        if column == "odd":
            assert saw_refusal and not saw_error, "the unusual forms are refused by name"
        else:
            assert saw_error, "the engine's own error text reaches the status line"
    finally:
        controller._close_project_store()


def test_the_exact_columns_never_end_in_a_refusal_and_the_hard_columns_always_do(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert date_filter(controller, sid, "day", "date_before", "2026-01-05") is True
        assert controller.statusMessage.startswith("Filtered rows where 'day' is before '2026-01-05'")
        assert undo(controller, sid) is True
        for column in ("odd", "mixed"):
            assert date_filter(controller, sid, column, "date_before", "2026-01-05") is True
            assert "derived" not in record(controller)
            assert controller.statusMessage in NAMED_REFUSALS + (TYPE_ERROR,)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the engine's own words, ties, fractions


def test_ties_for_earliest_and_latest_keep_every_row_in_the_original_order(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert date_filter(controller, sid, "tie", "is_earliest") is True, controller.statusMessage
        assert [r[0] for r in store_cells(controller)] == ["r03", "r05", "r09"]
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("tie", "is_earliest")])[1]
        assert undo(controller, sid) is True
        assert date_filter(controller, sid, "tie", "is_latest") is True, controller.statusMessage
        assert [r[0] for r in store_cells(controller)] == ["r02", "r04", "r08"]
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("tie", "is_latest")])[1]
    finally:
        controller._close_project_store()


def test_fractions_of_three_and_six_digits_compare_to_the_microsecond(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        for operator, value in (("date_after", "2026-01-05 10:00:00.250"), ("date_on_or_before", "2026-01-05 10:00:00.250000"),
                                ("date_before", "2026-01-05 10:00:00.000002"), ("date_on_or_after", "2026-01-05 10:00:00.999999")):
            expected = engine_outcome(ROWS_D, [filter_step("fine", operator, value)])[1]
            assert date_filter(controller, sid, "fine", operator, value) is True, controller.statusMessage
            assert store_cells(controller) == expected, (operator, value)
            assert undo(controller, sid) is True
        assert date_filter(controller, sid, "fine", "is_earliest") is True
        assert [r[0] for r in store_cells(controller)] == ["r09"]  # 23:59:59.999 the day before
        assert undo(controller, sid) is True
        assert date_filter(controller, sid, "fine", "is_latest") is True
        assert [r[0] for r in store_cells(controller)] == ["r11"]  # midnight of the next day
    finally:
        controller._close_project_store()


def test_a_value_with_spaces_around_it_and_the_unusual_value_forms_the_engine_reads_filter_like_the_engine(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        for value in ("  2026-01-05  ", "2026-01-05T10:00", "2026-01-05 10:00:00.250000", "2026-01-05T24:00:00"):
            kind, expected = engine_outcome(ROWS_D, [filter_step("stamp", "date_after", value)])
            if kind != "ok":
                continue
            assert date_filter(controller, sid, "stamp", "date_after", value) is True, (value, controller.statusMessage)
            assert store_cells(controller) == expected, value
            assert record(controller)["derived"]["steps"][0]["value"] == value, "the step keeps the typed value"
            assert undo(controller, sid) is True
    finally:
        controller._close_project_store()


def test_a_date_operator_on_a_number_typed_and_a_date_typed_column_is_allowed_and_the_engine_decides(tmp_path: Path) -> None:
    from tests.store_value_step_support import HEADERS_V, ROWS_V

    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    try:
        types = dict(controller._active_store_candidate.model_types)
        assert types["qty"] not in ("text", "date") and types["name"] == "text" and types["day"] == "date", types
        for column in ("qty", "day"):
            for operator in DATE_OPERATORS:
                value = "2026-01-03" if operator in VALUE_OPERATORS else ""
                kind, expected = engine_outcome(ROWS_V, [filter_step(column, operator, value)], HEADERS_V)
                assert kind == "ok"
                assert date_filter(controller, sid, column, operator, value) is True, (column, operator, controller.statusMessage)
                assert store_cells(controller) == expected, (column, operator)
                assert undo(controller, sid) is True
        # the number column holds no date at all: the engine's answer is an empty table
        assert engine_outcome(ROWS_V, [filter_step("qty", "date_before", "2026-01-03")], HEADERS_V)[1] == []
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ labels, undo, the step record


@pytest.mark.parametrize("operator", DATE_OPERATORS)
def test_the_status_text_and_the_undo_label_use_the_plain_phrase(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        value = "2026-01-05" if operator in VALUE_OPERATORS else ""
        assert date_filter(controller, sid, "day", operator, value) is True, controller.statusMessage
        shown = f"{DATE_PHRASES[operator]} '{value}'" if value else DATE_PHRASES[operator]
        phrase = f"Filtered rows where 'day' {shown}"
        left = len(engine_outcome(ROWS_D, [filter_step("day", operator, value)])[1])
        assert controller.statusMessage.startswith(
            f"{phrase}; removed {len(ROWS_D) - left} rows; {left} row{'' if left == 1 else 's'} left.")
        assert controller._store_undo[sid].step_text == phrase
        assert controller.undoStoreStepLabel == f"Undo last step: {phrase}"
        assert undo(controller, sid) is True
        assert controller.statusMessage.startswith(f"Undid the last step: {phrase}")
    finally:
        controller._close_project_store()


def test_a_long_value_is_cut_in_the_status_and_the_undo_label_but_saved_whole(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        value = " " * 70 + "2026-01-05"
        assert date_filter(controller, sid, "day", "date_after", value) is True, controller.statusMessage
        assert controller.statusMessage.startswith("Filtered rows where 'day' is after '" + " " * 60 + "…'; removed ")
        assert controller._store_undo[sid].step_text == "Filtered rows where 'day' is after '" + " " * 60 + "…'"
        assert record(controller)["derived"]["steps"][0]["value"] == value
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("day", "date_after", value)])[1]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", DATE_OPERATORS)
def test_the_step_record_is_exactly_the_filter_step_and_never_holds_facts(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        value = "2026-01-05 10:00" if operator in VALUE_OPERATORS else ""
        assert date_filter(controller, sid, "stamp", operator, value) is True, controller.statusMessage
        steps = record(controller)["derived"]["steps"]
        assert steps == [{"op": "filter_rows", "column": "stamp", "operator": operator, "value": value}]
        assert list(steps[0]) == ["op", "column", "operator", "value"]
        blob = json.dumps(record(controller), sort_keys=True)
        for word in ("safe_ok", "odd_naive", "odd_aware", "facts", "capped"):
            assert word not in blob, word
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", DATE_OPERATORS)
def test_undo_gives_back_exactly_the_table_before_a_date_filter(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        before = full_state(controller)
        value = "2026-01-05" if operator in VALUE_OPERATORS else ""
        assert date_filter(controller, sid, "day", operator, value) is True, controller.statusMessage
        assert store_cells(controller) != cells_of(ROWS_D)
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        assert store_cells(controller) == cells_of(ROWS_D)
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ save, close, reopen


@pytest.mark.parametrize("operator", DATE_OPERATORS)
@pytest.mark.parametrize("column", ["stamp", "fine"])
def test_a_date_filter_survives_save_close_reopen_and_is_not_replayed(tmp_path: Path, operator: str, column: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        value = "2026-01-05" if operator in VALUE_OPERATORS else ""
        assert date_filter(controller, sid, column, operator, value) is True, controller.statusMessage
        expected = engine_outcome(ROWS_D, [filter_step(column, operator, value)])[1]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [filter_step(column, operator, value)]
        loaded, recovered = load_project(project_path)
        assert recovered is False and validate_project(loaded)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == [filter_step(column, operator, value)]
            assert store_cells(reopened) == expected, "the derived table holds the kept rows as they were saved"
            assert reopened._active_store_candidate.row_count == len(expected)
            assert reopened._measure_values["Rows"] == str(len(expected))
            assert reopened._store_table_model._total_rows == len(expected)
            # a second date filter on the reopened table reads the facts of the saved derived table
            if expected:
                assert date_filter(reopened, sid, column, "is_latest") is True, reopened.statusMessage
                assert store_cells(reopened) == engine_outcome(
                    ROWS_D, [filter_step(column, operator, value), filter_step(column, "is_latest")])[1]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains with other steps


@pytest.mark.parametrize("first", [
    {"op": "remove_top_rows", "count": 3},
    {"op": "keep_top_rows", "count": 9},
    {"op": "filter_rows", "column": "word", "operator": "does_not_contain", "value": "e"},
    {"op": "remove_duplicates", "columns": ["day"]},
    {"op": "sort_rows", "column": "stamp", "direction": "desc"},
    {"op": "sort_rows", "column": "id", "direction": "desc"},
])
@pytest.mark.parametrize("operator,value", [("date_after", "2026-01-02"), ("date_on_or_before", "2026-01-05"),
                                            ("is_earliest", ""), ("is_latest", "")])
def test_a_date_filter_after_row_dropping_steps_and_a_sort_does_not_assume_file_order(
    tmp_path: Path, first: dict[str, Any], operator: str, value: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        if first["op"] == "remove_top_rows":
            assert remove_top(controller, sid, first["count"]) is True
        elif first["op"] == "keep_top_rows":
            assert keep_top(controller, sid, first["count"]) is True
        elif first["op"] == "filter_rows":
            assert run(controller, "filterStoreRows", sid, first["column"], first["operator"], first["value"]) is True
        elif first["op"] == "remove_duplicates":
            assert run(controller, "removeStoreDuplicates", sid, first["columns"]) is True
        else:
            assert run(controller, "sortStoreRows", sid, first["column"], first["direction"]) is True
        assert date_filter(controller, sid, "stamp", operator, value) is True, controller.statusMessage
        expected = engine_outcome(ROWS_D, [first, filter_step("stamp", operator, value)])[1]
        if first == {"op": "sort_rows", "column": "stamp", "direction": "desc"}:
            # OI-769: a new sort orders a date/time by its moment, a space or a T alike (plain Python)
            at = HEADERS_D.index("stamp")
            from datetime import datetime

            file_order = sorted(expected, key=lambda row: row[0])  # ids are in file order: ties keep it
            expected = sorted(file_order, key=lambda row: datetime.fromisoformat(row[at]), reverse=True)
        assert store_cells(controller) == expected
        assert rn_values(controller) == list(range(len(expected)))
        assert record(controller)["derived"]["steps"] == [first, filter_step("stamp", operator, value)]
    finally:
        controller._close_project_store()


def test_the_facts_are_read_again_after_an_earlier_step_removed_the_aware_cells(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert date_filter(controller, sid, "mixed", "date_before", "2026-01-05") is True
        assert controller.statusMessage == TYPE_ERROR and "derived" not in record(controller)
        # drop the rows whose word holds "ta" (beta, zeta, iota and theta): the three aware cells of the column are
        # gone from the table before the date step
        first = {"op": "filter_rows", "column": "word", "operator": "does_not_contain", "value": "ta"}
        assert run(controller, "filterStoreRows", sid, "word", "does_not_contain", "ta") is True
        assert date_filter(controller, sid, "mixed", "date_before", "2026-01-05") is True, controller.statusMessage
        steps = [first, filter_step("mixed", "date_before", "2026-01-05")]
        kind, expected = engine_outcome(ROWS_D, steps)
        assert kind == "ok" and expected, "the engine reads the remaining naive cells"
        assert store_cells(controller) == expected
    finally:
        controller._close_project_store()


def test_two_date_filters_in_a_row_each_read_the_table_before_them(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        steps = [filter_step("stamp", "date_on_or_after", "2026-01-05"), filter_step("stamp", "is_earliest"),
                 filter_step("day", "is_latest")]
        for step in steps:
            assert date_filter(controller, sid, step["column"], step["operator"], step["value"]) is True, \
                controller.statusMessage
        expected = engine_outcome(ROWS_D, steps)[1]
        assert store_cells(controller) == expected and record(controller)["derived"]["steps"] == steps
    finally:
        controller._close_project_store()


def test_a_date_filter_then_remove_top_rows_and_a_sort_keeps_working(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        steps: list[dict[str, Any]] = [filter_step("day", "date_after", "2025-12-31")]
        assert date_filter(controller, sid, "day", "date_after", "2025-12-31") is True
        assert remove_top(controller, sid, 2) is True
        steps.append({"op": "remove_top_rows", "count": 2})
        assert run(controller, "sortStoreRows", sid, "day", "desc") is True
        steps.append({"op": "sort_rows", "column": "day", "direction": "desc"})
        assert store_cells(controller) == engine_outcome(ROWS_D, steps)[1]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ grid, export, paging


def test_the_grid_pages_and_the_export_show_the_new_rows(tmp_path: Path) -> None:
    headers = ["id", "when", "region"]
    rows = [[i, f"2026-{1 + (i * 7) % 12:02d}-{1 + (i * 11) % 28:02d} {(i * 3) % 24:02d}:{(i * 5) % 60:02d}", f"R{i % 3}"]
            for i in range(1, 1301)]  # 1,300 rows: three pages of 500
    controller, sid = make_controller(tmp_path, headers, rows)
    try:
        assert run(controller, "filterStoreRows", sid, "when", "date_on_or_after", "2026-02-01") is True, controller.statusMessage
        kind, expected = engine_outcome(rows, [filter_step("when", "date_on_or_after", "2026-02-01")], headers)
        assert kind == "ok" and 1000 < len(expected) < 1300, len(expected)
        grid = controller._store_table_model
        assert grid.pageCount == 3 and grid.currentPage == 1
        assert [str(r["id"]) for r in grid._rows] == [r[0] for r in expected[:500]]
        grid.nextPage()
        grid.nextPage()
        assert [str(r["id"]) for r in grid._rows] == [r[0] for r in expected[1000:]]
        assert export_rows(controller, tmp_path / "out.csv") == [headers, *expected]
    finally:
        controller._close_project_store()


def test_the_grid_filter_sentence_shows_only_when_a_quick_filter_is_on_and_the_row_count_changed(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        grid = controller._store_table_model
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True
        assert GRID_NOTE not in controller.statusMessage, "no quick filter is on"
        assert undo(controller, sid) is True
        grid.setColumnFilter("word", "contains", "a")
        assert list(grid.activeFilterColumns) == ["word"]
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True
        assert GRID_NOTE in controller.statusMessage
        assert undo(controller, sid) is True
        # a filter that drops the empty cell changes the count again
        assert date_filter(controller, sid, "day", "date_on_or_after", "0001-01-01") is True
        assert len(store_cells(controller)) == len(ROWS_D) - 1, "the empty cell never matches"
        assert GRID_NOTE in controller.statusMessage
    finally:
        controller._close_project_store()


def test_no_grid_filter_sentence_appears_when_a_date_filter_keeps_every_row(tmp_path: Path) -> None:
    rows = [["a", "2026-01-05"], ["b", "2026-01-05"], ["c", "2026-01-05"]]
    controller, sid = make_controller(tmp_path, ["id", "d"], rows)
    try:
        grid = controller._store_table_model
        grid.setColumnFilter("id", "contains", "a")
        assert date_filter(controller, sid, "d", "is_earliest") is True, controller.statusMessage
        assert controller._active_store_candidate.row_count == 3
        assert GRID_NOTE not in controller.statusMessage and "grid filter" not in controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ limits: the cap, the empty table, Reload


def _set_up_cap(controller: StudioController, steps: int) -> None:
    rec = record(controller)
    rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                      "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                      "steps": [{"op": "keep_top_rows", "count": 12}] * steps}


def test_a_date_filter_is_step_256_and_the_next_command_is_refused(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert date_filter(controller, sid, "day", "date_after", "2026-01-01") is True, controller.statusMessage
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "day", "is_latest", "") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_date_filter_is_refused_before_any_job_when_the_table_is_at_the_cap(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS)
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "day", "date_after", "2026-01-01") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator,value", [("date_before", "0001-01-02"), ("date_after", "9999-12-31"),
                                            ("date_on_or_before", "2000-01-01"), ("date_on_or_after", "9999-12-31 00:00:01")])
def test_a_filter_that_leaves_no_rows_gives_a_working_empty_table(tmp_path: Path, operator: str, value: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        kind, expected = engine_outcome(ROWS_D, [filter_step("tie", operator, value)])
        assert kind == "ok" and expected == []
        assert date_filter(controller, sid, "tie", operator, value) is True, controller.statusMessage
        assert controller.statusMessage.startswith(
            f"Filtered rows where 'tie' {DATE_PHRASES[operator]} '{value}'; removed 12 rows; 0 rows left.")
        assert controller._active_store_candidate.row_count == 0 == record(controller)["row_count"]
        assert store_cells(controller) == [] and controller._store_table_model._total_rows == 0
        assert controller._measure_values["Rows"] == "0"
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert store_cells(reopened) == [] and reopened._measure_values["Rows"] == "0"
            assert record(reopened)["derived"]["steps"] == [filter_step("tie", operator, value)]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator,value", [(op, "2026-01-05" if op in VALUE_OPERATORS else "") for op in DATE_OPERATORS])
def test_every_date_filter_on_a_table_with_no_rows_is_the_engines_empty_answer(tmp_path: Path, operator: str, value: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert run(controller, "filterStoreRows", sid, "word", "equals", "no such word") is True
        assert store_cells(controller) == []
        assert date_filter(controller, sid, "day", operator, value) is True, controller.statusMessage
        assert engine_outcome([], [filter_step("day", operator, value)]) == ("ok", [])
        assert store_cells(controller) == [] and controller._active_store_candidate.row_count == 0
        assert controller.statusMessage.startswith(f"Filtered rows where 'day' {DATE_PHRASES[operator]}")
        assert controller.statusMessage.endswith("removed 0 rows; 0 rows left.")
    finally:
        controller._close_project_store()


def test_reload_clears_a_date_filter_after_the_confirm_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert date_filter(controller, sid, "day", "date_after", "2026-01-02") is True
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
        assert store_cells(controller) == cells_of(ROWS_D)
        assert tables(controller) == sorted([g1, d1, g2])
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the Active wrapper


def test_the_active_wrapper_filters_the_table_the_grid_shows_and_refuses_an_in_memory_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.filterActiveStoreRows("day", "date_after", "2026-01-02") is True
        wait_for_job(controller)
        assert store_cells(controller) == engine_outcome(ROWS_D, [filter_step("day", "date_after", "2026-01-02")])[1]
        assert controller.filterActiveStoreRows("day", "is_latest", "") is True
        wait_for_job(controller)
        assert controller.statusMessage.startswith("Filtered rows where 'day' is latest")
    finally:
        controller._close_project_store()
    from analytics_studio.file_import import parse_file
    from tests.store_date_step_support import write_csv

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [["2026-01-01", 2], ["2026-01-03", 4]])
    plain = StudioController()
    assert plain._commit_import(source, parse_file(source)) is True
    assert plain.filterActiveStoreRows("a", "date_before", "2026-01-02") is False
    assert plain.statusMessage == "Filter rows is available only for large-data tables imported from CSV."
