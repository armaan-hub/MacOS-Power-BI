"""E2a-1 part B2: the two small dialogs of the grid header menu, "Filter rows..." and "Replace values...", in the real
window.

Contract (same as the name and row count dialogs): a refusal of the controller stays INSIDE the dialog as a label with
the exact text, typing clears it, success and Cancel close the dialog. Fields are filled with real key events, the
buttons are clicked with real mouse events and the cells are compared with values computed in plain Python from the
source rows.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from analytics_studio.store import pq_plan
from tests.store_value_menu_support import (
    FIXTURES,
    HEADERS_V,
    ROWS_V,
    Window,
    cells_of,
    child,
    choose_operator,
    click,
    count_rows,
    finish,
    in_item,
    make_controller,
    no_blocking_dialogs,
    no_modal_window_left,
    open_menu,
    qapp,
    record,
    set_measure,
    status_bar_shows,
    table_rows,
    text_of,
    trigger,
    type_into,
    visible,
    wait_for_job,
)
from tests.store_value_step_support import py_filter, py_replace, qty_total

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

LABELS = ["equals", "does not equal", "contains", "does not contain", "begins with", "does not begin with",
          "ends with", "does not end with", "is blank", "is not blank", "is null", "is not null"]
NO_VALUE = ["is_blank", "is_not_blank", "is_null", "is_not_null"]
FILTER_REFUSAL_EQUALS_QTY = ("Filter rows with the operator 'equals' on a column that is not text is coming later. "
                             "Column 'qty' is not a text column.")
REPLACE_REFUSAL_QTY = "Replace values on a column that is not text is coming later. Column 'qty' is not a text column."


def _open_filter(window: Window, index: int) -> None:
    window.right_click_header(index)
    trigger(window, index, "filter")
    assert visible(window, "dataViewFilterRowsDialog")


def _open_replace(window: Window, index: int) -> None:
    window.right_click_header(index)
    trigger(window, index, "replace")
    assert visible(window, "dataViewReplaceValueDialog")


def _measures(controller) -> None:
    set_measure(controller, "Count", "COUNTROWS(sales) + 0")
    set_measure(controller, "Qty Total", "SUM(sales[qty])")


def _wait(window: Window, controller) -> None:
    wait_for_job(controller)
    window.process()


# ------------------------------------------------------------------------------------------ the operator list


def test_the_operator_list_is_the_plans_twelve_operators_in_order_with_plain_labels(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        # The list is the plan's text operators, then its numeric operators as a second group (E2a-2 S2), then its
        # date operators as a third group (E2a-2 S5b).
        operators = (list(pq_plan.TEXT_FILTER_OPERATORS) + list(pq_plan.NUMERIC_FILTER_OPERATORS)
                     + list(pq_plan.DATE_FILTER_OPERATORS))
        labels = LABELS + ["is greater than", "is greater than or equal to", "is less than", "is less than or equal to",
                           "is before", "is after", "is on or after", "is on or before", "is earliest", "is latest"]
        choices = [dict(c) for c in controller.storeFilterOperators()]
        assert [c["name"] for c in choices] == operators
        assert [c["label"] for c in choices] == labels
        assert [c["name"] for c in choices if not c["takesValue"]] == NO_VALUE + ["is_earliest", "is_latest"]
        _open_filter(window, 0)
        shown = in_item(window, "dataViewFilterRowsOperator",
                        "(function() { const r = []; for (let i = 0; i < count; i++) r.push(textAt(i)); return r })()")
        assert list(shown) == labels
        assert [dict(c)["name"] for c in child(window, "dataViewFilterRowsDialog").property("operatorChoices")] == operators
        assert text_of(window, "dataViewFilterRowsColumn") == "Keep rows where column 'name'"
    finally:
        finish(window, controller)


def test_the_filter_dialog_has_the_column_label_operator_value_and_both_buttons(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 3)
        assert text_of(window, "dataViewFilterRowsColumn") == "Keep rows where column 'note'"
        assert in_item(window, "dataViewFilterRowsOperator", "currentIndex") == 0
        assert visible(window, "dataViewFilterRowsValue") and text_of(window, "dataViewFilterRowsValue") == ""
        assert not visible(window, "dataViewFilterRowsRefusal")
        assert text_of(window, "dataViewFilterRowsOk") == "OK" and text_of(window, "dataViewFilterRowsCancel") == "Cancel"
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ Filter rows: success


@pytest.mark.parametrize("operator, label", list(zip(pq_plan.TEXT_FILTER_OPERATORS, LABELS)))
def test_each_operator_through_the_dialog_gives_the_rows_of_the_controller_command(
        tmp_path: Path, operator: str, label: str) -> None:
    takes_value = operator not in NO_VALUE
    value = "n" if takes_value else ""
    direct_dir = tmp_path / "direct"
    direct_dir.mkdir()
    direct, direct_sid = make_controller(direct_dir, HEADERS_V, ROWS_V)
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _measures(controller)
        # The same command with the same arguments, called directly on an identical project.
        assert direct.filterStoreRows(direct_sid, "name", operator, value) is True
        wait_for_job(direct)
        direct_rows = table_rows(direct)
        direct_step = record(direct)["derived"]["steps"]
        direct._close_project_store()

        _open_filter(window, 0)
        if not takes_value:
            # Text typed for an earlier operator must not be sent with an operator that takes no value.
            type_into(window, "dataViewFilterRowsValue", "zzz")
            assert text_of(window, "dataViewFilterRowsValue") == "zzz"
        else:
            type_into(window, "dataViewFilterRowsValue", value)
        choose_operator(window, label)
        assert visible(window, "dataViewFilterRowsValue") is takes_value
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)

        assert visible(window, "dataViewFilterRowsDialog") is False
        assert record(controller)["derived"]["steps"] == direct_step == [
            {"op": "filter_rows", "column": "name", "operator": operator, "value": value}]
        expected = py_filter(ROWS_V, "name", operator, value)
        assert table_rows(controller) == direct_rows == cells_of(expected)
        assert count_rows(controller) == len(expected) == controller.rowCount
        assert controller._measure_values["Count"] == str(len(expected))
        assert controller._measure_values["Qty Total"] == qty_total(expected)
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_the_filter_dialog_closes_after_success_and_the_status_line_says_what_happened(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 0)
        choose_operator(window, "contains")
        type_into(window, "dataViewFilterRowsValue", "n")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False
        text = "Filtered rows where 'name' contains 'n'; removed 6 rows; 4 rows left."
        assert controller.statusMessage == text and status_bar_shows(window, text)
        assert table_rows(controller) == cells_of(py_filter(ROWS_V, "name", "contains", "n"))
    finally:
        finish(window, controller)


def test_the_enter_key_in_the_value_field_submits_the_filter(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 0)
        choose_operator(window, "begins with")
        type_into(window, "dataViewFilterRowsValue", "B")
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.keyClick(window.window, Qt.Key.Key_Return)
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False
        assert table_rows(controller) == cells_of(py_filter(ROWS_V, "name", "begins_with", "B"))
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ Filter rows: refusal


def test_a_refusal_keeps_the_filter_dialog_open_with_the_exact_text_and_typing_clears_it(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 1)  # "qty": a whole number column, "equals" compares text and is refused by name
        type_into(window, "dataViewFilterRowsValue", "10")
        click(window, "dataViewFilterRowsOk")
        window.process()
        assert visible(window, "dataViewFilterRowsDialog") is True
        assert visible(window, "dataViewFilterRowsRefusal") is True
        assert text_of(window, "dataViewFilterRowsRefusal") == FILTER_REFUSAL_EQUALS_QTY
        assert controller.statusMessage == FILTER_REFUSAL_EQUALS_QTY
        assert "derived" not in record(controller) and table_rows(controller) == cells_of(ROWS_V)
        assert controller._large_import_job is None
        # Typing in the field clears the refusal and the dialog stays open.
        type_into(window, "dataViewFilterRowsValue", "1")
        assert visible(window, "dataViewFilterRowsRefusal") is False
        assert visible(window, "dataViewFilterRowsDialog") is True
        # The same refusal again, then choosing another operator clears it too.
        click(window, "dataViewFilterRowsOk")
        assert text_of(window, "dataViewFilterRowsRefusal") == FILTER_REFUSAL_EQUALS_QTY
        choose_operator(window, "is blank")
        assert visible(window, "dataViewFilterRowsRefusal") is False
        # A no-value operator is allowed on a number column: the dialog now succeeds and closes.
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False
        assert record(controller)["derived"]["steps"] == [
            {"op": "filter_rows", "column": "qty", "operator": "is_blank", "value": ""}]
        assert count_rows(controller) == 0
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_the_refusal_text_is_gone_when_the_dialog_is_opened_again(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 1)
        click(window, "dataViewFilterRowsOk")
        assert text_of(window, "dataViewFilterRowsRefusal") == FILTER_REFUSAL_EQUALS_QTY
        click(window, "dataViewFilterRowsCancel")
        assert visible(window, "dataViewFilterRowsDialog") is False
        _open_filter(window, 0)
        assert visible(window, "dataViewFilterRowsRefusal") is False
        assert text_of(window, "dataViewFilterRowsRefusal") == ""
    finally:
        finish(window, controller)


def test_cancel_closes_the_filter_dialog_without_a_step(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        dirty_before = controller.dirty
        status_before = controller.statusMessage
        _open_filter(window, 0)
        choose_operator(window, "contains")
        type_into(window, "dataViewFilterRowsValue", "n")
        click(window, "dataViewFilterRowsCancel")
        window.process()
        assert visible(window, "dataViewFilterRowsDialog") is False
        assert "derived" not in record(controller)
        assert table_rows(controller) == cells_of(ROWS_V)
        assert controller.dirty is dirty_before and controller.statusMessage == status_before
        assert controller._large_import_job is None
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_two_filter_dialogs_in_a_row_carry_no_state_between_columns(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 0)
        choose_operator(window, "is not null")
        click(window, "dataViewFilterRowsCancel")
        _open_filter(window, 2)
        assert text_of(window, "dataViewFilterRowsColumn") == "Keep rows where column 'day'"
        assert in_item(window, "dataViewFilterRowsOperator", "currentIndex") == 0
        assert visible(window, "dataViewFilterRowsValue") is True
        type_into(window, "dataViewFilterRowsValue", "2026-01-0")
        choose_operator(window, "begins with")
        click(window, "dataViewFilterRowsCancel")
        _open_filter(window, 3)
        assert text_of(window, "dataViewFilterRowsColumn") == "Keep rows where column 'note'"
        assert text_of(window, "dataViewFilterRowsValue") == ""
        assert in_item(window, "dataViewFilterRowsOperator", "currentIndex") == 0
        # The step is made for the column of the menu that was opened last.
        type_into(window, "dataViewFilterRowsValue", "a")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert record(controller)["derived"]["steps"] == [
            {"op": "filter_rows", "column": "note", "operator": "equals", "value": "a"}]
        assert table_rows(controller) == cells_of(py_filter(ROWS_V, "note", "equals", "a"))
    finally:
        finish(window, controller)


def test_the_operator_can_be_chosen_with_the_keyboard(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, 0)
        box = child(window, "dataViewFilterRowsOperator")
        box.forceActiveFocus()
        window.process()
        for _ in range(2):
            QTest.keyClick(window.window, Qt.Key.Key_Down)
        window.process()
        assert in_item(window, "dataViewFilterRowsOperator", "currentText") == "contains"
        type_into(window, "dataViewFilterRowsValue", "A")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert table_rows(controller) == cells_of(py_filter(ROWS_V, "name", "contains", "A"))
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ Replace values


def test_the_replace_dialog_replaces_whole_cell_values_and_closes(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _measures(controller)
        _open_replace(window, 0)
        assert "'name'" in text_of(window, "dataViewReplaceValueColumn")
        assert "replaces whole cell values" in text_of(window, "dataViewReplaceValueColumn")
        assert text_of(window, "dataViewReplaceValueFind") == "" and text_of(window, "dataViewReplaceValueWith") == ""
        type_into(window, "dataViewReplaceValueFind", "Bob")
        type_into(window, "dataViewReplaceValueWith", "Rob")
        click(window, "dataViewReplaceValueOk")
        _wait(window, controller)
        assert visible(window, "dataViewReplaceValueDialog") is False
        # Find and replace are not swapped: "Bob" became "Rob" (a cell holding "Bob " is not a whole match).
        assert record(controller)["derived"]["steps"] == [
            {"op": "replace_value", "column": "name", "value": "Bob", "replacement": "Rob"}]
        expected = py_replace(ROWS_V, "name", "Bob", "Rob")
        assert table_rows(controller) == cells_of(expected)
        assert any(r[0] == "Bob " for r in table_rows(controller)) and not any(r[0] == "Bob" for r in table_rows(controller))
        assert controller.statusMessage == "Replaced 'Bob' with 'Rob' in column 'name': 4 columns, 10 rows."
        assert status_bar_shows(window, controller.statusMessage)
        assert controller._measure_values["Count"] == str(len(ROWS_V))
        assert controller._measure_values["Qty Total"] == qty_total(ROWS_V)
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_the_replace_dialog_accepts_an_empty_replacement(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_replace(window, 3)
        type_into(window, "dataViewReplaceValueFind", "b")
        click(window, "dataViewReplaceValueOk")
        _wait(window, controller)
        assert visible(window, "dataViewReplaceValueDialog") is False
        assert record(controller)["derived"]["steps"] == [
            {"op": "replace_value", "column": "note", "value": "b", "replacement": ""}]
        assert table_rows(controller) == cells_of(py_replace(ROWS_V, "note", "b", ""))
    finally:
        finish(window, controller)


def test_a_refusal_keeps_the_replace_dialog_open_with_the_exact_text_and_typing_clears_it(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        for field in ("dataViewReplaceValueFind", "dataViewReplaceValueWith"):
            _open_replace(window, 1)
            type_into(window, "dataViewReplaceValueFind", "10")
            type_into(window, "dataViewReplaceValueWith", "11")
            click(window, "dataViewReplaceValueOk")
            window.process()
            assert visible(window, "dataViewReplaceValueDialog") is True
            assert visible(window, "dataViewReplaceValueRefusal") is True
            assert text_of(window, "dataViewReplaceValueRefusal") == REPLACE_REFUSAL_QTY
            assert controller.statusMessage == REPLACE_REFUSAL_QTY
            assert "derived" not in record(controller) and table_rows(controller) == cells_of(ROWS_V)
            type_into(window, field, "1")
            assert visible(window, "dataViewReplaceValueRefusal") is False
            assert visible(window, "dataViewReplaceValueDialog") is True
            click(window, "dataViewReplaceValueCancel")
            assert visible(window, "dataViewReplaceValueDialog") is False
        assert controller._large_import_job is None
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_cancel_closes_the_replace_dialog_without_a_step_and_the_next_dialog_starts_empty(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        dirty_before = controller.dirty
        _open_replace(window, 0)
        type_into(window, "dataViewReplaceValueFind", "Ann")
        type_into(window, "dataViewReplaceValueWith", "Anna")
        click(window, "dataViewReplaceValueCancel")
        window.process()
        assert visible(window, "dataViewReplaceValueDialog") is False
        assert "derived" not in record(controller) and table_rows(controller) == cells_of(ROWS_V)
        assert controller.dirty is dirty_before
        _open_replace(window, 3)
        assert "'note'" in text_of(window, "dataViewReplaceValueColumn")
        assert text_of(window, "dataViewReplaceValueFind") == "" and text_of(window, "dataViewReplaceValueWith") == ""
        assert visible(window, "dataViewReplaceValueRefusal") is False
        click(window, "dataViewReplaceValueCancel")
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ undo after a dialog step


@pytest.mark.parametrize("which", ["filter", "replace"])
def test_undo_last_step_takes_back_a_step_made_in_a_dialog_and_stays_last(tmp_path: Path, which: str) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _measures(controller)
        if which == "filter":
            _open_filter(window, 0)
            choose_operator(window, "contains")
            type_into(window, "dataViewFilterRowsValue", "n")
            click(window, "dataViewFilterRowsOk")
        else:
            _open_replace(window, 0)
            type_into(window, "dataViewReplaceValueFind", "Bob")
            type_into(window, "dataViewReplaceValueWith", "Rob")
            click(window, "dataViewReplaceValueOk")
        _wait(window, controller)
        assert "derived" in record(controller)
        open_menu(window, 0)
        window.wait_header(0, "headerColumnMenu.itemAt(19).height > 0", True)
        assert window.in_header(0, "headerColumnMenu.count") == 20  # UX21.A2: Fill down, Fill up before it
        assert str(window.in_header(0, "headerColumnMenu.itemAt(19).text")).startswith("Undo last step: ")
        trigger(window, 0, "undo")
        window.process()
        assert table_rows(controller) == cells_of(ROWS_V)
        assert controller._measure_values["Count"] == str(len(ROWS_V))
        assert record(controller).get("derived", {}).get("steps", []) == []
    finally:
        finish(window, controller)
