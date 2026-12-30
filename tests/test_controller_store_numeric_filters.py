"""E2a-2 S2: the four numeric filters through the controller (Filter rows with greater_than, greater_than_or_equal,
less_than, less_than_or_equal) on a real imported CSV store project: success, save, close, reopen, chains, model types,
labels, undo, the 256 cap, the empty result and Reload.

Expected rows are computed with Python's Decimal from the source cells (tests/store_numeric_step_support.py); a wrong
rule shows as an AssertionError.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, load_project, validate_project
from analytics_studio.store.session import ProjectStore
from tests.store_numeric_step_support import (
    FIXTURES,
    HEADERS_M,
    NUMERIC_OPERATORS,
    ROWS_M,
    assert_unchanged,
    cells_of,
    derived_name,
    export_rows,
    make_controller,
    no_blocking_dialogs,
    numeric,
    py_numeric,
    qapp,
    raw_name,
    record,
    run,
    set_measure,
    snapshot,
    table_rows,
    tables,
    total_of,
    wait_for_job,
)
from tests.store_column_step_support import loaded_cells
from tests.store_numeric_step_support import PHRASES
from tests.store_undo_support import full_state, undo
from tests.test_controller_store_keep_rows import keep_top, reopen

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_M, ROWS_M)


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")


def _step(column: str, operator: str, value: str) -> dict[str, Any]:
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


# ------------------------------------------------------------------ success, save, close, reopen


def typed_cells(rows):
    """The stored cells: a blank cell of a number or date column is null (OI-608), a blank text cell stays."""
    typed = {HEADERS_M.index("amount"), HEADERS_M.index("when")}
    return [[None if n in typed and v == "" else v for n, v in enumerate(row)] for row in cells_of(rows)]


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
@pytest.mark.parametrize("column,value", [("amount", "5"), ("amount", "4.999999999999999999"), ("code", " 4 "),
                                          ("amount", "-0")])
def test_numeric_filter_save_close_reopen(tmp_path: Path, operator: str, column: str, value: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        expected = py_numeric(ROWS_M, column, operator, value)
        assert 0 < len(expected) < len(ROWS_M) or value == "-0", "the case keeps some rows and drops some"
        assert numeric(controller, sid, column, operator, value) is True, controller.statusMessage
        count = len(expected)
        assert controller.statusMessage == (
            f"Filtered rows where {column!r} {PHRASES[operator]} {value!r}; "
            f"removed {len(ROWS_M) - count} row{'' if len(ROWS_M) - count == 1 else 's'}; "
            f"{count} row{'' if count == 1 else 's'} left."
        )
        assert record(controller)["derived"]["steps"] == [_step(column, operator, value)]
        assert table_rows(controller) == typed_cells(expected)
        assert controller._active_store_candidate.row_count == record(controller)["row_count"] == count
        assert controller._measure_values["Rows"] == str(count)
        assert controller._store_table_model._total_rows == count == controller.rowCount
        assert export_rows(controller, tmp_path / "out.csv") == [HEADERS_M, *loaded_cells(cells_of(expected))]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [_step(column, operator, value)]
        loaded, recovered = load_project(project_path)
        assert recovered is False and validate_project(loaded)
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == count
            assert record(reopened)["derived"]["steps"] == [_step(column, operator, value)]
            assert table_rows(reopened) == typed_cells(expected)
            assert reopened._measure_values["Rows"] == str(count)
            # A reopened derived table takes another numeric filter on top (the facts come from the reopened table).
            if column == "amount":
                assert run(reopened, "filterStoreRows", sid, "amount", "greater_than", "-1000") is True, \
                    reopened.statusMessage
                assert table_rows(reopened) == cells_of(py_numeric(expected, "amount", "greater_than", "-1000"))
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_sum_measure_is_recomputed_from_the_kept_rows(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        set_measure(controller, "Amount Total", "SUM(sales[amount])")
        before = controller._measure_values["Amount Total"]
        assert numeric(controller, sid, "amount", "greater_than_or_equal", "5") is True, controller.statusMessage
        kept = py_numeric(ROWS_M, "amount", "greater_than_or_equal", "5")
        assert controller._measure_values["Amount Total"] != before
        assert controller._measure_values["Amount Total"] == total_of(kept)
    finally:
        controller._close_project_store()


def test_equal_numbers_in_other_forms_are_the_same_number_and_empty_cells_never_match(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        # "10" and "10.0" are both equal to 10; the empty amount cell (Eve) is in no result, whatever the operator.
        assert numeric(controller, sid, "amount", "greater_than_or_equal", "10") is True
        assert [r[0] for r in table_rows(controller)] == ["Ann", "Hal", "Jon"]
        assert controller._save_to(tmp_path / "p.npa") is True
        assert numeric(controller, sid, "amount", "less_than_or_equal", "10.00") is True
        assert [r[0] for r in table_rows(controller)] == ["Ann", "Hal"]
    finally:
        controller._close_project_store()


def test_the_step_record_keeps_the_value_and_never_the_facts(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert numeric(controller, sid, "amount", "less_than", " 5 ") is True
        steps = record(controller)["derived"]["steps"]
        assert steps == [_step("amount", "less_than", " 5 ")]
        assert set(steps[0]) == {"op", "column", "operator", "value"}
        text = json.dumps(controller._project)
        for word in ("facts", "non_empty", "first_bad", "exotic", "NumericFacts"):
            assert word not in text, word
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains with the other steps


def test_a_chain_of_other_steps_then_a_numeric_filter_gives_the_right_rows_and_survives_a_reopen(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        rows = [list(r) for r in ROWS_M]
        assert run(controller, "removeStoreColumn", sid, "when") is True
        rows = [[r[0], r[1], r[3], r[4]] for r in rows]
        assert run(controller, "renameStoreColumn", sid, "amount", "sum") is True
        assert keep_top(controller, sid, 11) is True
        rows = rows[:11]
        assert run(controller, "trimStoreColumn", sid, "code") is True
        rows = [[r[0], r[1], r[2].strip(), r[3]] for r in rows]
        assert run(controller, "filterStoreRows", sid, "name", "not_equals", "Bob") is True
        rows = [r for r in rows if r[0] != "Bob"]
        assert numeric(controller, sid, "sum", "greater_than", "1.5") is True, controller.statusMessage
        headers = ["name", "sum", "code", "word"]
        expected = [r for r in rows if r[1] != "" and Decimal(r[1].strip()) > Decimal("1.5")]
        assert len(expected) == 6
        assert table_rows(controller) == [[str(c) for c in r] for r in expected]
        assert controller._measure_values["Rows"] == str(len(expected))
        steps = record(controller)["derived"]["steps"]
        assert [s["op"] for s in steps] == ["remove_column", "rename_column", "keep_top_rows", "trim_text",
                                            "filter_rows", "filter_rows"]
        assert steps[-1] == _step("sum", "greater_than", "1.5")
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == headers
            assert record(reopened)["derived"]["steps"] == steps
            assert table_rows(reopened) == [[str(c) for c in r] for r in expected]
            assert reopened._measure_values["Rows"] == str(len(expected))
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_numeric_filters_in_a_row_each_read_the_table_before_them(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert numeric(controller, sid, "amount", "greater_than", "0") is True
        first = py_numeric(ROWS_M, "amount", "greater_than", "0")
        assert table_rows(controller) == typed_cells(first)
        assert numeric(controller, sid, "amount", "less_than", "10") is True
        assert table_rows(controller) == typed_cells(py_numeric(first, "amount", "less_than", "10"))
        assert [s["operator"] for s in record(controller)["derived"]["steps"]] == ["greater_than", "less_than"]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ model types


def test_the_columns_have_the_types_the_type_rule_tests_rely_on(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        types = controller._active_store_candidate.model_types
        assert types["amount"] not in ("text", "date", "datetime")
        assert types["when"] in ("date", "datetime")
        assert types["code"] == "text" and types["name"] == "text"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_numeric_operators_are_allowed_on_a_number_column(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert numeric(controller, sid, "amount", operator, "3") is True, controller.statusMessage
        assert table_rows(controller) == cells_of(py_numeric(ROWS_M, "amount", operator, "3"))
        assert controller._active_store_candidate.model_types == {
            h: controller._active_store_candidate.model_types[h] for h in HEADERS_M}
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_numeric_operators_are_allowed_on_a_text_column_and_the_content_decides(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        types_before = dict(controller._active_store_candidate.model_types)
        assert types_before["code"] == "text"
        assert numeric(controller, sid, "code", operator, "4") is True, controller.statusMessage
        assert table_rows(controller) == typed_cells(py_numeric(ROWS_M, "code", operator, "4"))
        assert controller._active_store_candidate.model_types == types_before, "a filter keeps every model type"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_numeric_operators_are_allowed_on_a_date_column_and_the_engine_text_comes_from_the_job(
    tmp_path: Path, operator: str
) -> None:
    controller, sid = _make(tmp_path)
    try:
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "when", operator, "5") is True, "the pre-check lets it start"
        wait_for_job(controller)
        assert controller.statusMessage == "Value '2026-01-01' in row 1 of column 'when' is not a valid number."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_the_value_comparing_text_operators_keep_their_type_refusal_on_a_number_column(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.filterStoreRows(sid, "amount", "equals", "5") is False
        assert controller.statusMessage == (
            "Filter rows with the operator 'equals' on a column that is not text is coming later. "
            "Column 'amount' is not a text column.")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ status text and undo label


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_the_status_text_and_the_undo_label_use_the_plain_phrase(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert numeric(controller, sid, "amount", operator, "5") is True
        phrase = f"Filtered rows where 'amount' {PHRASES[operator]} '5'"
        assert controller.statusMessage.startswith(phrase + ";")
        assert controller._store_undo[sid].step_text == phrase
        assert undo(controller, sid) is True
        assert controller.statusMessage.startswith(f"Undid the last step: {phrase}")
    finally:
        controller._close_project_store()


def test_a_long_value_is_cut_in_the_status_and_the_undo_label_but_saved_whole(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        value = " " * 70 + "5"
        assert numeric(controller, sid, "amount", "greater_than", value) is True, controller.statusMessage
        assert controller.statusMessage.startswith(
            "Filtered rows where 'amount' is greater than '" + " " * 60 + "…'; removed ")
        assert controller._store_undo[sid].step_text == (
            "Filtered rows where 'amount' is greater than '" + " " * 60 + "…'")
        assert record(controller)["derived"]["steps"][0]["value"] == value
        assert table_rows(controller) == cells_of(py_numeric(ROWS_M, "amount", "greater_than", "5"))
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ undo


@pytest.mark.parametrize("operator", NUMERIC_OPERATORS)
def test_undo_gives_back_exactly_the_table_before_a_numeric_filter(tmp_path: Path, operator: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        set_measure(controller, "Amount Total", "SUM(sales[amount])")
        before = full_state(controller)
        before_tables = tables(controller)
        assert numeric(controller, sid, "amount", operator, "5") is True, controller.statusMessage
        assert controller._measure_values["Rows"] != before["measures"]["Rows"]
        assert controller.canUndoStoreStep is True
        assert undo(controller, sid) is True, controller.statusMessage
        restored = full_state(controller)
        for key in before:
            assert restored[key] == before[key], f"{key} differs after undo of {operator}"
        assert restored["candidate"] is before["candidate"]
        assert restored["cells"] == cells_of(ROWS_M)
        assert controller._active_store_candidate.row_count == len(ROWS_M)
        assert controller._store_table_model._total_rows == len(ROWS_M)
        assert controller._measure_values["Rows"] == str(len(ROWS_M))
        assert tables(controller) == before_tables
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the cap, the empty result, Reload


def _set_up_cap(controller: StudioController, steps: int) -> None:
    rec = record(controller)
    rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                      "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                      "steps": [{"op": "keep_top_rows", "count": 12}] * steps}


def test_a_numeric_filter_is_step_256_and_the_next_command_is_refused(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert numeric(controller, sid, "amount", "greater_than", "0") is True, controller.statusMessage
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "amount", "less_than", "50") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_a_numeric_filter_is_refused_before_the_job_when_the_table_is_at_the_cap(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS)
        before = snapshot(controller)
        assert controller.filterStoreRows(sid, "amount", "greater_than", "0") is False
        assert controller.statusMessage == CAP_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("operator,value", [("greater_than", "1000"), ("less_than", "-1000"),
                                            ("greater_than_or_equal", "100.5"), ("less_than_or_equal", "-3.6")])
def test_a_filter_that_leaves_no_rows_gives_a_working_empty_table(tmp_path: Path, operator: str, value: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        set_measure(controller, "Amount Total", "SUM(sales[amount])")
        assert numeric(controller, sid, "amount", operator, value) is True, controller.statusMessage
        assert py_numeric(ROWS_M, "amount", operator, value) == []
        assert controller.statusMessage == (
            f"Filtered rows where 'amount' {PHRASES[operator]} '{value}'; removed 12 rows; 0 rows left.")
        assert controller._active_store_candidate.row_count == 0 == record(controller)["row_count"]
        assert table_rows(controller) == []
        assert controller._store_table_model._total_rows == 0
        assert controller._measure_values["Rows"] == "0"
        assert controller._measure_values["Amount Total"] == "—"
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == 0
            assert table_rows(reopened) == []
            assert reopened._measure_values["Rows"] == "0"
            assert record(reopened)["derived"]["steps"] == [_step("amount", operator, value)]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_reload_clears_a_numeric_filter_after_the_confirm_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert numeric(controller, sid, "amount", "greater_than", "5") is True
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
        rec = record(controller)
        assert "derived" not in rec and rec["table"] == g2
        assert table_rows(controller) == cells_of(ROWS_M)
        assert tables(controller) == sorted([g1, d1, g2])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [g2]
    finally:
        controller._close_project_store()
