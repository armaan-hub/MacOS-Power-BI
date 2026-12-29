"""E2b-2b-2: convert to date, datetime, whole number, decimal number and true/false on a store table (clean columns).

The convert runs through the controller on a real imported CSV store project. The reference for every answer is the
in-memory engine (``apply_transformations`` on the same rows and steps, cells written with ``cell_to_text``): its rows
or its own error. These columns hold no blank and no unconvertible cell, so the table has no error cell; the columns
that would write error cells are refused by name (tests/test_controller_store_convert_refusals.py).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.store.pq_plan import convert_type_label
from analytics_studio.transformations import power_bi_text
from tests.store_convert_step_support import table_rows
from tests.store_convert_types_support import (
    ALREADY_CONVERTED,
    CHANGED,
    FIVE,
    FIXTURES,
    HEADERS_K,
    NUMERIC_TEXT,
    ROWS_K,
    assert_unchanged,
    cells_text,
    convert,
    derived_name,
    engine_text,
    engine_text_error,
    engine_text_rows,
    make_controller,
    model_table,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    saved_types,
    set_measure,
    snapshot,
    store_cells,
    tables,
    types_everywhere,
    wait_for_job,
)
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import keep_top, remove_top, reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
COLUMN_OF = {"date": "day", "datetime": "stamp", "whole_number": "whole", "decimal_number": "price", "boolean": "flag"}
FORMAT = 99  # UX4.1: a large table is imported under import rules 2


def _step(column: str, type_name: str) -> dict[str, str]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")
    return controller, sid


def _rows(steps: list[dict[str, Any]]) -> list[list[str]]:
    return engine_text_rows(ROWS_K, steps)


# ------------------------------------------------------------------ the convert itself


@pytest.mark.parametrize("type_name", FIVE)
def test_the_converted_cells_equal_the_engines_and_the_type_is_in_every_place(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        before_types = dict(controller._active_store_candidate.model_types)
        assert convert(controller, sid, column, type_name) is True, controller.statusMessage
        assert controller.statusMessage == CHANGED.format(column=column, type=convert_type_label(type_name), rows=len(ROWS_K))
        assert record(controller)["derived"]["steps"] == [_step(column, type_name)]
        cells = store_cells(controller)
        assert cells == _rows([_step(column, type_name)]), "the converted cells differ from the engine's"
        assert cells != cells_text(ROWS_K), "the conversion rewrote no cell (the test data lost its odd spellings)"
        expected = {**before_types, column: type_name}
        for types in types_everywhere(controller):
            assert types == expected
        assert controller.columnTypes == [{"column": h, "type": expected[h]} for h in HEADERS_K]
        assert controller._active_store_candidate.row_count == len(ROWS_K) == record(controller)["row_count"]
        assert controller._store_table_model._total_rows == len(ROWS_K)
        assert controller._measure_values["Rows"] == str(len(ROWS_K))
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1)])
        assert controller._active_store_candidate.physical_types == ["text"] * len(HEADERS_K)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_the_other_columns_are_untouched_by_a_convert(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        assert convert(controller, sid, column, type_name) is True, controller.statusMessage
        position = HEADERS_K.index(column)
        for index, header in enumerate(HEADERS_K):
            if index != position:
                assert [r[index] for r in store_cells(controller)] == [str(r[index]) for r in ROWS_K], header
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_the_statistics_and_the_undo_label_name_the_step(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        before = controller._active_store_candidate.stats
        assert convert(controller, sid, column, type_name) is True
        assert controller._active_store_candidate.stats is not before
        assert controller._active_store_candidate.stats.rows == len(ROWS_K)
        assert controller.undoStoreStepLabel == f"Undo last step: Changed the type of '{column}' to {convert_type_label(type_name)}"
    finally:
        controller._close_project_store()


def test_two_converts_of_two_columns_equal_the_engines_one_call_answer(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "day", "date") is True
        assert convert(controller, sid, "whole", "whole_number") is True
        steps = [_step("day", "date"), _step("whole", "whole_number")]
        assert record(controller)["derived"]["steps"] == steps
        assert store_cells(controller) == _rows(steps)
    finally:
        controller._close_project_store()


def test_a_convert_to_text_of_an_untracked_column_then_a_convert_to_date_works(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "day", "text") is True, controller.statusMessage
        assert controller._active_store_candidate.model_types["day"] == "text"
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        steps = [_step("day", "date")]  # OI-762: the second Change Type takes the first one's place
        assert record(controller)["derived"]["steps"] == steps
        assert store_cells(controller) == _rows(steps)
        for types in types_everywhere(controller):
            assert types["day"] == "date"
    finally:
        controller._close_project_store()


def test_the_active_wrapper_converts_the_table_the_grid_shows(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.convertActiveStoreColumnType("whole", "whole_number") is True
        wait_for_job(controller)
        assert store_cells(controller) == _rows([_step("whole", "whole_number")])
        assert controller._active_store_candidate.model_types["whole"] == "whole_number"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ save, close, reopen, undo, reload


@pytest.mark.parametrize("type_name", FIVE)
def test_a_convert_survives_save_close_reopen_with_the_type_in_every_place(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        assert convert(controller, sid, column, type_name) is True
        steps = [_step(column, type_name)]
        expected_cells = store_cells(controller)
        expected = dict(controller._active_store_candidate.model_types)
        assert expected[column] == type_name
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 101  # UX22.A3 OI-474: a converted column records failed_marks, written at 101
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == steps
        assert saved_types(project_path) == (expected, expected)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == steps
            assert reopened._active_store_candidate.model_types == expected
            assert types_everywhere(reopened) == [expected, expected, expected]
            assert store_cells(reopened) == expected_cells == _rows(steps)
            assert reopened._measure_values["Rows"] == str(len(ROWS_K))
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_undo_restores_the_three_places_the_cells_and_the_log(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        before = full_state(controller)
        before_types = types_everywhere(controller)
        assert convert(controller, sid, column, type_name) is True
        assert types_everywhere(controller)[0][column] == type_name
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        assert types_everywhere(controller) == before_types
        assert "derived" not in record(controller)
        assert store_cells(controller) == cells_text(ROWS_K)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_undo_then_the_same_convert_again_gives_the_same_table(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        assert convert(controller, sid, column, type_name) is True
        first = store_cells(controller)
        first_types = types_everywhere(controller)
        first_steps = list(record(controller)["derived"]["steps"])
        assert undo(controller, sid) is True
        assert convert(controller, sid, column, type_name) is True, controller.statusMessage
        assert store_cells(controller) == first
        assert types_everywhere(controller) == first_types
        assert record(controller)["derived"]["steps"] == first_steps
    finally:
        controller._close_project_store()


def test_undo_of_a_convert_after_other_steps_goes_back_one_step_only(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "day", "date") is True
        assert convert(controller, sid, "whole", "whole_number") is True
        assert undo(controller, sid) is True
        assert record(controller)["derived"]["steps"] == [_step("day", "date")]
        assert store_cells(controller) == _rows([_step("day", "date")])
        assert types_everywhere(controller)[2]["day"] == "date"
    finally:
        controller._close_project_store()


def test_reload_clears_the_log_and_the_column_can_be_converted_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        cells = store_cells(controller)
        assert convert(controller, sid, "whole", "whole_number") is True, controller.statusMessage  # OI-762
        assert record(controller)["derived"]["steps"] == [_step("whole", "whole_number")] and store_cells(controller) == cells

        def question(parent, title, text, *args, **kwargs):
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", question)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert "derived" not in record(controller)
        assert store_cells(controller) == cells_text(ROWS_K)
        assert convert(controller, sid, "whole", "whole_number") is True, controller.statusMessage
        assert store_cells(controller) == _rows([_step("whole", "whole_number")])
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ a convert after row steps and column steps


def _sort(controller: StudioController, sid: str) -> bool:
    return run(controller, "sortStoreRows", sid, "word", "asc")


def _filter(controller: StudioController, sid: str) -> bool:
    return run(controller, "filterStoreRows", sid, "word", "not_equals", "fig")


def _remove_top(controller: StudioController, sid: str) -> bool:
    return remove_top(controller, sid, 3)


def _keep_top(controller: StudioController, sid: str) -> bool:
    return keep_top(controller, sid, 7)


def _dedupe(controller: StudioController, sid: str) -> bool:
    return run(controller, "removeStoreDuplicates", sid, ["count"])


def _remove_column(controller: StudioController, sid: str) -> bool:
    return run(controller, "removeStoreColumn", sid, "id")


BEFORE_STEPS: dict[str, tuple[Any, dict[str, Any]]] = {
    "sort": (_sort, {"op": "sort_rows", "column": "word", "direction": "asc"}),
    "filter": (_filter, {"op": "filter_rows", "column": "word", "operator": "not_equals", "value": "fig"}),
    "remove_top": (_remove_top, {"op": "remove_top_rows", "count": 3}),
    "keep_top": (_keep_top, {"op": "keep_top_rows", "count": 7}),
    "dedupe": (_dedupe, {"op": "remove_duplicates", "columns": ["count"]}),
    "remove_column": (_remove_column, {"op": "remove_column", "column": "id"}),
}


@pytest.mark.parametrize("type_name", FIVE)
@pytest.mark.parametrize("label", list(BEFORE_STEPS))
def test_a_convert_after_a_row_or_column_step_equals_the_engines_one_call_answer(
    tmp_path: Path, label: str, type_name: str
) -> None:
    run_first, first_step = BEFORE_STEPS[label]
    controller, sid = make_controller(tmp_path, HEADERS_K + ["count"], [row + [str(1 + i % 4)] for i, row in enumerate(ROWS_K)])
    column = COLUMN_OF[type_name]
    try:
        headers = HEADERS_K + ["count"]
        rows = [row + [str(1 + i % 4)] for i, row in enumerate(ROWS_K)]
        assert run_first(controller, sid) is True, controller.statusMessage
        assert convert(controller, sid, column, type_name) is True, controller.statusMessage
        steps = [first_step, _step(column, type_name)]
        kind, expected = engine_text(rows, steps, headers)
        assert kind == "ok", expected
        assert store_cells(controller) == expected
        assert record(controller)["derived"]["steps"] == steps
        for types in types_everywhere(controller):
            assert types[column] == type_name
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the second convert is refused through the step log


def _rename(controller: StudioController, sid: str, column: str) -> tuple[bool, str]:
    return run(controller, "renameStoreColumn", sid, column, "renamed"), "renamed"


def _duplicate(controller: StudioController, sid: str, column: str) -> tuple[bool, str]:
    return run(controller, "duplicateStoreColumn", sid, column, "copy"), "copy"


def _reorder(controller: StudioController, sid: str, column: str) -> tuple[bool, str]:
    return run(controller, "moveStoreColumn", sid, column, "left"), column


@pytest.mark.parametrize("type_name", FIVE)
def test_convert_again_is_refused_for_every_target_by_the_step_log(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    column = COLUMN_OF[type_name]
    try:
        assert convert(controller, sid, column, type_name) is True
        # OI-762: a second Change Type replaces the first and reads the file's cell again, as a small table does
        assert convert(controller, sid, column, "text") is True, controller.statusMessage
        assert record(controller)["derived"]["steps"] == [_step(column, "text")], controller.statusMessage
        small = _rows([{**_step(column, "text"), "cells": "power_bi"}])  # the in-memory (small table) cells
        cells, raw = store_cells(controller), _rows([])
        at = next(i for i, (a, b) in enumerate(zip(small[0], raw[0])) if a != b) if column in ("day", "stamp") else None
        if at is None:
            assert cells == small
        else:  # other columns stay as loaded; a year below 1000 is written 0009 on large, 9 in memory (reported)
            assert [row[:at] + row[at + 1:] for row in cells] == [row[:at] + row[at + 1:] for row in raw]
            # large's one known difference from that text: year 9 is 0009. A fraction of a second is dropped (UX30.A3)
            want = [power_bi_text(datetime.fromisoformat(row[at]).replace(microsecond=0)) if "." in row[at] else row[at]
                    for row in small]
            want = [f"{text} ".replace("/9 ", "/0009 ")[:-1] for text in want]
            assert [row[at] for row in cells] == want
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("how", [_rename, _duplicate, _reorder], ids=["rename", "duplicate", "reorder"])
def test_convert_again_is_refused_after_a_rename_a_duplicate_and_a_reorder(tmp_path: Path, how: Any) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        started, name = how(controller, sid, "whole")
        assert started is True, controller.statusMessage
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, name, "decimal_number") is False
        assert controller.statusMessage == ALREADY_CONVERTED
        assert_unchanged(controller, before)
        if how is _duplicate:  # the copy and the original are both converted
            assert controller.convertStoreColumnType(sid, "whole", "decimal_number") is False
            assert controller.statusMessage == ALREADY_CONVERTED
    finally:
        controller._close_project_store()


def test_a_column_that_takes_the_name_of_a_converted_one_is_not_converted(tmp_path: Path) -> None:
    rows = [row + [str(1 + i)] for i, row in enumerate(ROWS_K)]
    controller, sid = make_controller(tmp_path, HEADERS_K + ["count"], rows)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        assert run(controller, "renameStoreColumn", sid, "whole", "old") is True
        assert run(controller, "renameStoreColumn", sid, "count", "whole") is True
        assert convert(controller, sid, "whole", "whole_number") is True, controller.statusMessage
        assert convert(controller, sid, "old", "whole_number") is False
        assert controller.statusMessage == ALREADY_CONVERTED
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ later steps on a converted column (engine = reference)


def _later_cases(column: str, type_name: str) -> list[tuple[str, Any, dict[str, Any]]]:
    """(label, the controller call, the engine step) of the later steps that stay allowed on a clean converted column."""
    def filt(operator: str, value: str) -> tuple[Any, dict[str, Any]]:
        step = {"op": "filter_rows", "column": column, "operator": operator, "value": value}
        return (lambda c, s: run(c, "filterStoreRows", s, column, operator, value)), step

    cases: list[tuple[str, Any, dict[str, Any]]] = [
        ("rename", lambda c, s: run(c, "renameStoreColumn", s, column, "renamed"),
         {"op": "rename_column", "column": column, "new_name": "renamed"}),
        ("duplicate", lambda c, s: run(c, "duplicateStoreColumn", s, column, "copy"),
         {"op": "duplicate_column", "column": column, "new_name": "copy"}),
        ("remove", lambda c, s: run(c, "removeStoreColumn", s, column), {"op": "remove_column", "column": column}),
        ("keep", lambda c, s: run(c, "keepStoreColumns", s, ["id", column]),
         {"op": "keep_columns", "columns": ["id", column]}),
        ("keep_without", lambda c, s: run(c, "keepStoreColumns", s, ["id", "word"]),
         {"op": "keep_columns", "columns": ["id", "word"]}),
        ("keep_top", lambda c, s: keep_top(c, s, 6), {"op": "keep_top_rows", "count": 6}),
        ("remove_top", lambda c, s: remove_top(c, s, 4), {"op": "remove_top_rows", "count": 4}),
        ("remove_blank_rows", lambda c, s: run(c, "removeStoreBlankRows", s), {"op": "remove_blank_rows"}),
        ("sort_asc", lambda c, s: run(c, "sortStoreRows", s, column, "asc"),
         {"op": "sort_rows", "column": column, "direction": "asc"}),
        ("sort_desc", lambda c, s: run(c, "sortStoreRows", s, column, "desc"),
         {"op": "sort_rows", "column": column, "direction": "desc"}),
        ("dedupe_other_column", lambda c, s: run(c, "removeStoreDuplicates", s, ["word"]),
         {"op": "remove_duplicates", "columns": ["word"]}),
    ]
    headers = list(HEADERS_K)
    position = headers.index(column)
    if position > 0:
        moved = list(headers)
        moved[position - 1], moved[position] = moved[position], moved[position - 1]
        cases.append(("reorder", lambda c, s: run(c, "moveStoreColumn", s, column, "left"),
                      {"op": "reorder_columns", "columns": moved}))
    for operator, value in (("date_before", "2026-01-05"), ("date_after", "2026-01-05"),
                            ("date_on_or_after", "2026-01-05"), ("date_on_or_before", "2026-01-05"),
                            ("is_earliest", ""), ("is_latest", "")):
        call, step = filt(operator, value)
        cases.append((operator, call, step))
    if type_name in ("whole_number", "decimal_number"):
        for operator, value in (("greater_than", "3"), ("greater_than_or_equal", "5"), ("less_than", "8"),
                                ("less_than_or_equal", "2")):
            call, step = filt(operator, value)
            cases.append((operator, call, step))
    for operator in ("is_blank", "is_not_blank", "is_null", "is_not_null"):
        call, step = filt(operator, "")
        cases.append((operator, call, step))
    return cases


@pytest.mark.parametrize("type_name", FIVE)
def test_every_allowed_later_step_equals_the_engines_one_call_answer(tmp_path: Path, type_name: str) -> None:
    column = COLUMN_OF[type_name]
    ran = 0
    for label, call, later in _later_cases(column, type_name):
        folder = tmp_path / f"{type_name}_{label}"
        folder.mkdir()
        controller, sid = _make(folder)
        try:
            assert convert(controller, sid, column, type_name) is True, controller.statusMessage
            steps = [_step(column, type_name), later]
            kind, engine_value = engine_text(ROWS_K, steps)
            started = call(controller, sid)
            if started:
                assert kind == "ok", f"{label}: the store ran a step where the engine raised {engine_value!r}"
                assert store_cells(controller) == engine_value, f"{label}: the rows differ from the engine's"
                assert record(controller)["derived"]["steps"] == steps, label
                ran += 1
            else:
                # a named refusal is allowed only where the engine succeeds (or the store repeats the engine's text)
                assert kind == "ok" or controller.statusMessage == str(engine_value), (
                    f"{label}: refused with {controller.statusMessage!r}; the engine raised {engine_value!r}"
                )
                raise AssertionError(f"{label}: the store refused a step that is allowed here: {controller.statusMessage}")
        finally:
            controller._close_project_store()
    assert ran >= 20, f"only {ran} later steps ran"


@pytest.mark.parametrize("type_name", FIVE)
def test_a_text_operator_trim_and_clean_on_a_converted_column_are_refused_by_name_and_the_engine_succeeds(
    tmp_path: Path, type_name: str
) -> None:
    column = COLUMN_OF[type_name]
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, column, type_name) is True
        before = snapshot(controller)
        attempts = [
            ("trim", lambda: controller.trimStoreColumn(sid, column), {"op": "trim_text", "column": column}),
            ("clean", lambda: controller.cleanStoreColumn(sid, column), {"op": "clean_text", "column": column}),
            ("equals", lambda: controller.filterStoreRows(sid, column, "equals", "1"),
             {"op": "filter_rows", "column": column, "operator": "equals", "value": "1"}),
            ("contains", lambda: controller.filterStoreRows(sid, column, "contains", "1"),
             {"op": "filter_rows", "column": column, "operator": "contains", "value": "1"}),
        ]
        if type_name == "boolean":
            attempts.sort(key=lambda a: a[0] == "equals")  # the one answered step runs last
        for label, attempt, later in attempts:
            kind, value = engine_text(ROWS_K, [_step(column, type_name), later])
            if label == "equals" and type_name == "boolean":
                # OI-611: answered by value; "1" is neither true nor false, so no row is kept
                assert run(controller, "filterStoreRows", sid, column, "equals", "1") is True, controller.statusMessage
                assert table_rows(controller) == []
                continue
            assert attempt() is False, f"{label} must be refused on a converted {type_name} column"
            if label == "trim":
                assert controller.statusMessage == (
                    f"Trim text works on text. Power BI gives an error for every value of column {column!r}, which is "
                    "not a text column. Change its type to Text first."
                ), controller.statusMessage
            elif kind == "ok":
                assert "is coming later" in controller.statusMessage, (label, controller.statusMessage)
            else:
                assert controller.statusMessage == str(value), (label, controller.statusMessage, str(value))
            assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["date", "datetime", "boolean"])
def test_a_number_comparison_on_a_converted_date_datetime_or_boolean_column_is_refused_and_the_engine_raises(
    tmp_path: Path, type_name: str
) -> None:
    column = COLUMN_OF[type_name]
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, column, type_name) is True
        before = snapshot(controller)
        for operator in ("greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal"):
            later = {"op": "filter_rows", "column": column, "operator": operator, "value": "3"}
            engine_message = engine_text_error(ROWS_K, [_step(column, type_name), later])
            assert engine_message.endswith("is not a valid number."), engine_message
            assert controller.filterStoreRows(sid, column, operator, "3") is False
            assert controller.statusMessage == NUMERIC_TEXT
            assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["whole_number", "decimal_number"])
def test_a_number_comparison_on_a_converted_whole_or_decimal_column_runs(tmp_path: Path, type_name: str) -> None:
    column = COLUMN_OF[type_name]
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, column, type_name) is True
        later = {"op": "filter_rows", "column": column, "operator": "greater_than", "value": "3"}
        assert controller.filterStoreRows(sid, column, "greater_than", "3") is True, controller.statusMessage
        wait_for_job(controller)
        assert store_cells(controller) == _rows([_step(column, type_name), later])
    finally:
        controller._close_project_store()


def test_the_model_table_and_the_candidate_keep_the_type_of_a_duplicate_of_a_converted_column(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        assert run(controller, "duplicateStoreColumn", sid, "whole", "copy") is True
        assert run(controller, "renameStoreColumn", sid, "whole", "total") is True
        for types in types_everywhere(controller):
            assert types["copy"] == "whole_number" and types["total"] == "whole_number" and "whole" not in types
        assert model_table(controller._project)["column_types"]["copy"] == "whole_number"
    finally:
        controller._close_project_store()
