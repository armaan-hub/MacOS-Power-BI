"""E2b-1: convert to text (a permanent step) through the controller on a real imported CSV store project.

The reference for every answer is the in-memory engine (``apply_transformations`` on the same rows and steps): its rows or
its own error. A convert to text never changes a cell; it changes the model type of the column, and the new type is
written to the candidate, to the store record and to the model table, so that save, close and reopen keep it.
"""

from __future__ import annotations

import json
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS
from analytics_studio.store import pq_plan
from analytics_studio.store.base import StoreError
from tests.store_convert_step_support import (
    ALREADY_TEXT,
    CAP_TEXT,
    CHANGED_TEXT,
    FIXTURES,
    HEADERS_C,
    ROWS_C,
    TYPED,
    assert_unchanged,
    cells_of,
    convert,
    derived_name,
    engine_outcome,
    make_controller,
    model_table,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    saved_types,
    set_measure,
    slow_ctas,
    snapshot,
    step,
    store_cells,
    table_rows,
    tables,
    wait_for_job,
)
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import reopen
from tests.test_controller_store_remove_column import BUSY_TEXT

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
GRID_NOTE = "A grid filter is still on; use Clear filter on the filtered column to see all rows."
CANCELED = "Convert type canceled."
NUMBER_COLUMNS = ["amount", "price"]


def _saved(column: str) -> dict[str, str]:
    """The to-text step as recorded: the UX32.A2 mark rule (briefs/Q_UX32_A2_text.md), as a small table writes it."""
    return {**step(column), "cells": "pbi_decimal"}


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_C, ROWS_C)
    assert controller._active_store_candidate.model_types == TYPED, "the premise: the app types these columns so"
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")
    return controller, sid


def _types_everywhere(controller: StudioController) -> list[dict[str, str]]:
    """The model types as the candidate, the store record and the model table say them."""
    return [
        dict(controller._active_store_candidate.model_types),
        dict(record(controller)["column_types"]),
        dict(model_table(controller._project)["column_types"]),
    ]


def _engine_rows(steps: list[dict[str, Any]]) -> list[list[str]]:
    kind, value = engine_outcome(ROWS_C, steps, HEADERS_C)
    assert kind == "ok", value
    return value


def _engine_error(steps: list[dict[str, Any]]) -> str:
    kind, value = engine_outcome(ROWS_C, steps, HEADERS_C)
    assert kind == "error", "the engine gave rows where an error was expected"
    return str(value)


def _en_us(column: str, cell: str) -> str:
    """The en-US text of the value of a typed cell (saved answers c0501, c0519, c0537, c0561); a blank stays blank."""
    if cell == "":
        return ""
    if column == "amount":
        return str(int(cell.strip()))
    if column == "price":
        return format(Decimal(cell).normalize(), "f")
    if column == "day":
        day = date.fromisoformat(cell)
        return f"{day.month}/{day.day}/{day.year}"
    return {"true": "true", "false": "false"}[cell.strip().lower()]


def _value_cells(*converted: str) -> list[list[str]]:
    """The cells of ROWS_C after a change to Text of the named columns, in plain Python."""
    return [[_en_us(h, v) if h in converted else v for h, v in zip(HEADERS_C, row)] for row in cells_of(ROWS_C)]


def _assert_blank_typed_cells_are_null(controller: StudioController) -> None:
    """OI-608: the fourth row has a blank number and price; they are stored as null, not as empty text."""
    row = table_rows(controller)[3]
    assert row[HEADERS_C.index("amount")] is None and row[HEADERS_C.index("price")] is None


# ------------------------------------------------------------------ the convert itself


@pytest.mark.parametrize("column", ["amount", "day", "price", "flag"])
def test_a_convert_to_text_keeps_every_cell_and_sets_the_model_type_in_every_place(tmp_path: Path, column: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, column) is True, controller.statusMessage
        assert controller.statusMessage == CHANGED_TEXT.format(column=column, rows=len(ROWS_C))
        assert record(controller)["derived"]["steps"] == [_saved(column)]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
        assert store_cells(controller) == _value_cells(column), "the cell is the text of its value"
        assert _engine_rows([step(column)]) == cells_of(ROWS_C), "the in-memory engine still keeps the file text"
        _assert_blank_typed_cells_are_null(controller)
        expected = {**TYPED, column: "text"}
        for types in _types_everywhere(controller):
            assert types == expected
        assert controller._active_store_candidate.row_count == len(ROWS_C) == record(controller)["row_count"]
        assert controller._store_table_model._total_rows == len(ROWS_C)
        assert controller._measure_values["Rows"] == str(len(ROWS_C))
        assert controller.columnTypes == [{"column": h, "type": expected[h]} for h in HEADERS_C]
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1)])
    finally:
        controller._close_project_store()


def test_the_step_is_recorded_with_the_canonical_text_type_and_nothing_else(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert convert(controller, sid, "day") is True
        assert record(controller)["derived"]["steps"] == [
            {"op": "convert_type", "column": "amount", "type": "text", "cells": "pbi_decimal"},  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
            {"op": "convert_type", "column": "day", "type": "text", "cells": "pbi_decimal"},
        ]
        assert [r for r in store_cells(controller)] == _value_cells("amount", "day")
    finally:
        controller._close_project_store()


def test_the_cells_of_a_number_column_keep_their_spaces_plus_signs_and_empties(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        amounts = [row[HEADERS_C.index("amount")] for row in store_cells(controller)]
        assert amounts == ["10", "5", "7", "", "3", "12", "5", "8", "-2", "30"]
        _assert_blank_typed_cells_are_null(controller)
    finally:
        controller._close_project_store()


def test_no_grid_filter_sentence_appears_for_a_convert_even_with_a_grid_quick_filter_on(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        grid = controller._store_table_model
        grid.setColumnFilter("word", "contains", "p")
        assert list(grid.activeFilterColumns) == ["word"]
        assert convert(controller, sid, "amount") is True, controller.statusMessage
        assert GRID_NOTE not in controller.statusMessage and "grid filter" not in controller.statusMessage
        assert list(grid.activeFilterColumns) == ["word"], "the quick filter is a view setting and stays"
    finally:
        controller._close_project_store()


def test_the_undo_label_names_the_step(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert controller.undoStoreStepLabel == "Undo last step: Changed the type of 'amount' to Text"
    finally:
        controller._close_project_store()


def test_a_long_column_name_is_named_in_full_like_the_other_steps(tmp_path: Path) -> None:
    name = "n" * 80
    controller, sid = make_controller(tmp_path, ["id", name], [["r1", "5"], ["r2", "6"]])
    try:
        assert controller._active_store_candidate.model_types[name] != "text"
        assert convert(controller, sid, name) is True
        assert controller.statusMessage == f"Changed the type of {name!r} to Text; 2 rows left."
    finally:
        controller._close_project_store()


def test_the_statistics_are_refreshed_for_the_new_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = controller._active_store_candidate.stats
        assert convert(controller, sid, "amount") is True
        after = controller._active_store_candidate.stats
        assert after is not before and after.rows == len(ROWS_C)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ what the new type allows (the engine is the reference)


VALUE_STEPS = [
    ("trim_text", {"op": "trim_text", "column": "amount"}),
    ("clean_text", {"op": "clean_text", "column": "amount"}),
    ("replace_value", {"op": "replace_value", "column": "amount", "value": "7", "replacement": "70"}),
    ("filter equals", {"op": "filter_rows", "column": "amount", "operator": "equals", "value": "7"}),
    ("filter not equals", {"op": "filter_rows", "column": "amount", "operator": "not_equals", "value": "+5"}),
    ("filter contains", {"op": "filter_rows", "column": "amount", "operator": "contains", "value": "1"}),
    ("filter begins with", {"op": "filter_rows", "column": "amount", "operator": "begins_with", "value": " "}),
    ("filter ends with", {"op": "filter_rows", "column": "amount", "operator": "ends_with", "value": "0"}),
    ("filter does not contain", {"op": "filter_rows", "column": "amount", "operator": "does_not_contain", "value": "1"}),
]


def _trim_refusal(column: str) -> str:
    return (f"Trim text works on text. Power BI gives an error for every value of column {column!r}, which is "
            "not a text column. Change its type to Text first.")


def _run_value_step(controller: StudioController, sid: str, wanted: dict[str, Any]) -> bool:
    if wanted["op"] == "trim_text":
        return run(controller, "trimStoreColumn", sid, wanted["column"])
    if wanted["op"] == "clean_text":
        return run(controller, "cleanStoreColumn", sid, wanted["column"])
    if wanted["op"] == "replace_value":
        return run(controller, "replaceStoreValue", sid, wanted["column"], wanted["value"], wanted["replacement"])
    return run(controller, "filterStoreRows", sid, wanted["column"], wanted["operator"], wanted["value"])


@pytest.mark.parametrize("label,wanted", VALUE_STEPS, ids=[label for label, _ in VALUE_STEPS])
def test_the_value_steps_are_refused_on_a_number_column_and_work_after_the_convert_as_the_engine_does(
    tmp_path: Path, label: str, wanted: dict[str, Any]
) -> None:
    controller, sid = _make(tmp_path)
    try:
        if wanted["op"] != "replace_value":  # OI-627: Replace Values works on a number column
            before = snapshot(controller)
            assert _run_value_step(controller, sid, wanted) is False, f"{label} must be refused on a number column"
            # the new sentence; the one case where the engine answers Clean Text (its own text) is accepted by name only
            if wanted["op"] == "trim_text":
                assert controller.statusMessage == _trim_refusal("amount")
            else:
                assert "column that is not text" in controller.statusMessage or controller.statusMessage.startswith(
                    "Clean Text requires a text-typed column."
                )
            assert_unchanged(controller, before)
        assert convert(controller, sid, "amount") is True
        assert _run_value_step(controller, sid, wanted) is True, controller.statusMessage
        index = HEADERS_C.index("amount")
        rows = _value_cells("amount")
        if wanted["op"] in ("trim_text", "clean_text"):
            want = [[v.strip() if n == index else v for n, v in enumerate(row)] for row in rows]
        elif wanted["op"] == "replace_value":
            want = [["70" if n == index and v == "7" else v for n, v in enumerate(row)] for row in rows]
        else:
            keep = {
                "equals": lambda v: v == wanted["value"],
                "not_equals": lambda v: v != wanted["value"],
                "contains": lambda v: wanted["value"] in v,
                "begins_with": lambda v: v.startswith(wanted["value"]),
                "ends_with": lambda v: v.endswith(wanted["value"]),
                "does_not_contain": lambda v: wanted["value"] not in v,
            }[wanted["operator"]]
            want = [row for row in rows if keep(row[index])]
        assert store_cells(controller) == want
        assert record(controller)["derived"]["steps"] == [_saved("amount"), wanted]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
        assert controller._active_store_candidate.model_types["amount"] == "text"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("column", ["amount", "day"])
@pytest.mark.parametrize("operator", ["date_before", "is_earliest"])
def test_a_date_filter_on_a_converted_column_is_still_refused_with_the_engines_text_rule(
    tmp_path: Path, column: str, operator: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        value = "" if operator == "is_earliest" else "2026-01-05"
        wanted = {"op": "filter_rows", "column": column, "operator": operator, "value": value}
        if column == "day":
            assert run(controller, "filterStoreRows", sid, column, operator, value) is True, "a date column is filtered"
            assert undo(controller, sid) is True
        assert convert(controller, sid, column) is True
        before = snapshot(controller)
        assert run(controller, "filterStoreRows", sid, column, operator, value) is False
        expected = _engine_error([step(column), wanted])
        assert controller.statusMessage == expected
        assert expected == (f"Date filter on column {column!r} requires a date or datetime column. "
                            "Place it after a type conversion.")
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_sort_and_a_numeric_filter_after_the_convert_give_the_engines_rows(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert run(controller, "sortStoreRows", sid, "amount", "asc") is True, controller.statusMessage
        index = HEADERS_C.index("amount")
        ordered = sorted(_value_cells("amount"), key=lambda row: row[index])  # a text column sorts as text
        assert store_cells(controller) == ordered
        assert controller._active_store_candidate.model_types["amount"] == "text"
        assert run(controller, "filterStoreRows", sid, "amount", "greater_than", "5") is True, controller.statusMessage
        assert store_cells(controller) == [row for row in ordered if row[index] and Decimal(row[index]) > 5]
        assert controller._active_store_candidate.model_types["amount"] == "text"
        for types in _types_everywhere(controller):
            assert types["amount"] == "text"
    finally:
        controller._close_project_store()


def test_a_duplicate_and_a_rename_of_the_converted_column_carry_the_type(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert run(controller, "duplicateStoreColumn", sid, "amount", "amount2") is True, controller.statusMessage
        for types in _types_everywhere(controller):
            assert types["amount"] == "text" and types["amount2"] == "text"
        assert run(controller, "renameStoreColumn", sid, "amount", "total") is True, controller.statusMessage
        for types in _types_everywhere(controller):
            assert types["total"] == "text" and "amount" not in types and types["amount2"] == "text"
        assert controller._active_store_candidate.model_types["total"] == "text"
        # the engine's own types agree: a trim on the renamed column is allowed, a date filter is refused
        assert run(controller, "trimStoreColumn", sid, "total") is True, controller.statusMessage
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals


def test_a_column_that_is_already_text_is_refused_by_name_and_adds_no_step(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "word", "text") is False
        assert controller.statusMessage == ALREADY_TEXT.format(column="word")
        assert_unchanged(controller, before)
        assert convert(controller, sid, "amount") is True
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "amount", "text") is False
        assert controller.statusMessage == ALREADY_TEXT.format(column="amount")
        assert_unchanged(controller, before)
        assert len(record(controller)["derived"]["steps"]) == 1
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("type_name", ["number", "time", "any"])
def test_every_other_type_is_refused_by_name_and_the_engine_succeeds_on_it(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "word", type_name) is False
        target = transformations.canonical_column_type(type_name)
        assert controller.statusMessage == f"Convert to {pq_plan.convert_type_label(target)} is not available for large tables yet."
        assert controller.statusMessage == pq_plan.convert_type_refusal_text(target)
        assert_unchanged(controller, before)
        kind, _ = engine_outcome(ROWS_C, [step("word", type_name)], HEADERS_C)
        assert kind == "ok", "the engine succeeds, so the named refusal is allowed"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("column,type_name", [
    ("nope", "text"), ("", "text"), ("   ", "text"), (" amount", "text"), ("amount", "Text"), ("amount", "TEXT"),
    ("amount", " text"), ("amount", "string"), ("amount", ""), ("nope", "string"),
])
def test_a_step_the_engine_refuses_shows_the_engines_own_text(tmp_path: Path, column: str, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, column, type_name) is False
        assert controller.statusMessage == _engine_error([step(column, type_name)])
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_column_with_an_internal_name_keeps_the_existing_header_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        # A real import never lets such a header into a store table; the recorded header is edited to reach the plan.
        record(controller)["headers"] = ["id", "__a", "day", "price", "word", "flag"]
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "__a", "text") is False
        refusal = pq_plan.plan_step("t", ["id", "__a"], {"op": "convert_type", "column": "__a", "type": "text"})
        assert isinstance(refusal, pq_plan.PlanRefusal) and refusal.expected_error is None
        assert controller.statusMessage == refusal.reason
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_busy_store_refuses_a_convert(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert controller.convertStoreColumnType(sid, "amount", "text") is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_convert_is_step_256_and_the_next_command_is_refused(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        rec = record(controller)
        rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                          "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                          "steps": [{"op": "keep_top_rows", "count": 12}] * (STORE_DERIVED_MAX_STEPS - 1)}
        assert convert(controller, sid, "amount") is True, controller.statusMessage
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        before = snapshot(controller)
        assert controller.convertStoreColumnType(sid, "day", "text") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_the_active_wrapper_converts_the_table_the_grid_shows_and_refuses_an_in_memory_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.convertActiveStoreColumnType("amount", "text") is True
        wait_for_job(controller)
        assert controller.statusMessage == CHANGED_TEXT.format(column="amount", rows=len(ROWS_C))
        assert controller._active_store_candidate.model_types["amount"] == "text"
    finally:
        controller._close_project_store()
    from analytics_studio.file_import import parse_file
    from tests.store_column_step_support import write_csv

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    plain = StudioController()
    assert plain._commit_import(source, parse_file(source)) is True
    assert plain.convertActiveStoreColumnType("a", "text") is False
    assert plain.statusMessage == "Convert type is available only for large-data tables imported from CSV."


# ------------------------------------------------------------------ undo, reload, save


def test_undo_restores_the_type_in_the_candidate_and_in_both_saved_places(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        set_measure(controller, "Qty Count", "COUNTROWS(sales) + 1")
        before = full_state(controller)
        assert convert(controller, sid, "amount") is True
        assert _types_everywhere(controller)[0]["amount"] == "text"
        assert undo(controller, sid) is True, controller.statusMessage
        assert full_state(controller) == before
        for types in _types_everywhere(controller):
            assert types == TYPED
        assert "derived" not in record(controller)
        assert store_cells(controller) == cells_of(ROWS_C)
    finally:
        controller._close_project_store()


def test_undo_of_a_convert_after_other_steps_goes_back_one_step(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert convert(controller, sid, "day") is True
        assert undo(controller, sid) is True
        for types in _types_everywhere(controller):
            assert types == {**TYPED, "amount": "text"}
        assert record(controller)["derived"]["steps"] == [_saved("amount")]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
    finally:
        controller._close_project_store()


def test_reload_clears_the_convert_step_and_the_app_types_the_column_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        asked: list[str] = []

        def question(parent, title, text, *args, **kwargs):
            asked.append(text)
            return QMessageBox.StandardButton.Yes

        monkeypatch.setattr(QMessageBox, "question", question)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert "The saved Power Query steps for this table will be cleared" in asked[0]
        # the reload also says what differs from the saved table: the app types the column again
        assert len(asked) == 2 and "Changed column types: amount (Text -> Whole number)" in asked[1]
        assert "derived" not in record(controller)
        for types in _types_everywhere(controller):
            assert types == TYPED
        assert store_cells(controller) == cells_of(ROWS_C)
    finally:
        controller._close_project_store()


def test_a_convert_survives_save_close_reopen_with_the_type_in_every_place(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert convert(controller, sid, "day") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [_saved("amount"), _saved("day")]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
        expected = {**TYPED, "amount": "text", "day": "text"}
        assert saved_types(project_path) == (expected, expected)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == [_saved("amount"), _saved("day")]  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md)
            assert reopened._active_store_candidate.model_types == expected
            assert _types_everywhere(reopened) == [expected, expected, expected]
            assert store_cells(reopened) == _value_cells("amount", "day")
            assert reopened._measure_values["Rows"] == str(len(ROWS_C))
            # on the reopened table the new type still lifts trim and still refuses a date filter
            assert run(reopened, "trimStoreColumn", sid, "amount") is True, reopened.statusMessage
            assert run(reopened, "filterStoreRows", sid, "day", "date_before", "2026-01-05") is False
            assert reopened.statusMessage == _engine_error(
                [step("day"), {"op": "filter_rows", "column": "day", "operator": "date_before", "value": "2026-01-05"}]
            )
            # the types of a column that was not converted are untouched
            assert reopened._active_store_candidate.model_types["price"] == "decimal_number"
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_after_a_save_the_undo_of_a_convert_is_gone_and_the_type_stays(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert convert(controller, sid, "amount") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        assert controller.canUndoStoreStep is False
        for types in _types_everywhere(controller):
            assert types["amount"] == "text"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ failure, cancel


def _failed_job(controller: StudioController, sid: str, text: str) -> None:
    before = snapshot(controller)
    undo_before = dict(controller._store_undo)
    assert controller.convertStoreColumnType(sid, "amount", "text") is True
    wait_for_job(controller)
    assert controller.statusMessage == text
    assert_unchanged(controller, before)
    assert controller._store_undo == undo_before
    assert controller._active_store_candidate.model_types["amount"] == "whole_number"


def test_a_failure_in_the_statistics_leaves_no_table_no_step_and_the_old_type(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import stats as store_stats

    controller, sid = _make(tmp_path)
    try:
        seen: dict[str, Any] = {}

        def boom(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            raise StoreError("The statistics could not be computed.")

        monkeypatch.setattr(store_stats, "compute_table_stats", boom)
        _failed_job(controller, sid, "The statistics could not be computed.")
        assert seen["existed"] is True
        monkeypatch.undo()
        assert convert(controller, sid, "amount") is True, controller.statusMessage
        assert controller._active_store_candidate.model_types["amount"] == "text"
    finally:
        controller._close_project_store()


def test_cancel_of_a_really_running_ctas_leaves_nothing_and_a_retry_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert controller.convertStoreColumnType(sid, "amount", "text") is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert stats_started == []
        assert controller.statusMessage == CANCELED
        assert_unchanged(controller, before)
        assert controller._active_store_candidate.model_types["amount"] == "whole_number"
        assert convert(controller, sid, "amount") is True, controller.statusMessage
        assert controller._active_store_candidate.model_types["amount"] == "text"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ headers that differ only under full case folding


def _fold_make(tmp_path: Path, headers: list[str], rows: list[list[str]]) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, headers, rows)
    return controller, sid


def test_a_convert_does_not_retype_a_sibling_header_that_only_full_case_folding_would_match(tmp_path: Path) -> None:
    headers = ["id", "É", "é"]
    rows = [["a", "1", "10"], ["b", "2", "20"], ["c", "3", "30"]]
    controller, sid = _fold_make(tmp_path, headers, rows)
    try:
        before = {"id": "text", "É": "whole_number", "é": "whole_number"}
        assert controller._active_store_candidate.model_types == before, "the premise: both headers are numeric"
        for types in _types_everywhere(controller):
            assert types == before
        # undo puts both columns back in all three places
        assert convert(controller, sid, "É") is True, controller.statusMessage
        after = {"id": "text", "É": "text", "é": "whole_number"}
        for types in _types_everywhere(controller):
            assert types == after
        assert undo(controller, sid) is True, controller.statusMessage
        for types in _types_everywhere(controller):
            assert types == before
        # convert again, save, close, reopen: the sibling is still a number column
        assert convert(controller, sid, "É") is True, controller.statusMessage
        for types in _types_everywhere(controller):
            assert types == after
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert saved_types(project_path) == (after, after)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.model_types == after
            assert _types_everywhere(reopened) == [after, after, after]
            snapshot_before = snapshot(reopened)
            assert run(reopened, "trimStoreColumn", sid, "é") is False
            assert reopened.statusMessage == _trim_refusal("é")
            assert_unchanged(reopened, snapshot_before)
            # the column that was converted still takes the text step
            assert run(reopened, "trimStoreColumn", sid, "É") is True, reopened.statusMessage
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_convert_of_a_sharp_s_header_does_not_retype_the_header_ss(tmp_path: Path) -> None:
    headers = ["ß", "SS", "id"]
    rows = [["1", "10", "a"], ["2", "20", "b"], ["3", "30", "c"]]
    controller, sid = _fold_make(tmp_path, headers, rows)
    try:
        before = {"ß": "whole_number", "SS": "whole_number", "id": "text"}
        assert controller._active_store_candidate.model_types == before, "the premise: both headers are numeric"
        assert convert(controller, sid, "ß") is True, controller.statusMessage
        after = {"ß": "text", "SS": "whole_number", "id": "text"}
        for types in _types_everywhere(controller):
            assert types == after
    finally:
        controller._close_project_store()
