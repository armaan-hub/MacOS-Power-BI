"""E2a-2 S2: the Filter rows dialog with the four numeric operators as a second group (16 entries), in the real window.

Same contract as the twelve text operators: a refusal found BEFORE the job (the value is no number) stays inside the
dialog as a label; a refusal found only in the job cannot stay (the dialog closes when the job starts), so it shows in
the status line of the window. Cells are compared with values computed in plain Python from the source rows.
"""

from __future__ import annotations

from decimal import Decimal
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
from tests.store_value_step_support import py_filter

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

TEXT_LABELS = ["equals", "does not equal", "contains", "does not contain", "begins with", "does not begin with",
               "ends with", "does not end with", "is blank", "is not blank", "is null", "is not null"]
NUMBER_LABELS = ["is greater than", "is greater than or equal to", "is less than", "is less than or equal to"]
NO_VALUE = ["is_blank", "is_not_blank", "is_null", "is_not_null"]
ALL_OPERATORS = list(pq_plan.TEXT_FILTER_OPERATORS) + list(pq_plan.NUMERIC_FILTER_OPERATORS)
ALL_LABELS = TEXT_LABELS + NUMBER_LABELS
VALUE_OF = {"equals": "Ann", "not_equals": "Ann", "contains": "n", "does_not_contain": "n", "begins_with": "A",
            "does_not_begin_with": "A", "ends_with": "b", "does_not_end_with": "b", "greater_than": "20",
            "greater_than_or_equal": "30", "less_than": "30", "less_than_or_equal": "30"}
QTY = 1  # the whole number column of the test table
NAME = 0


def _open_filter(window: Window, index: int) -> None:
    window.right_click_header(index)
    trigger(window, index, "filter")
    assert visible(window, "dataViewFilterRowsDialog")


def _wait(window: Window, controller) -> None:
    wait_for_job(controller)
    window.process()


def _py_numeric_qty(operator: str, value: str) -> list[list]:
    import operator as op

    compare = {"greater_than": op.gt, "greater_than_or_equal": op.ge, "less_than": op.lt, "less_than_or_equal": op.le}
    return [r for r in ROWS_V if compare[operator](Decimal(str(r[QTY]).strip()), Decimal(value.strip()))]


def _expected(operator: str, value: str) -> list[list]:
    if operator in pq_plan.NUMERIC_FILTER_OPERATORS:
        return _py_numeric_qty(operator, value)
    return py_filter(ROWS_V, "name", operator, value)


# ------------------------------------------------------------------------------------------ the operator list


def test_the_operator_list_is_the_plans_text_operators_then_its_numeric_operators_in_order(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        choices = [dict(c) for c in controller.storeFilterOperators()]
        assert len(choices) == 22  # S5b: the six date operators are a third group
        assert [c["name"] for c in choices][:16] == list(pq_plan.TEXT_FILTER_OPERATORS) + list(pq_plan.NUMERIC_FILTER_OPERATORS)
        assert [c["label"] for c in choices][:16] == ALL_LABELS
        assert [c["name"] for c in choices if not c["takesValue"]] == NO_VALUE + ["is_earliest", "is_latest"]
        assert [c["group"] for c in choices] == ["text"] * 12 + ["number"] * 4 + ["date"] * 6
        assert [i for i, c in enumerate(choices) if c["startsGroup"]] == [12, 16]
        _open_filter(window, NAME)
        shown = in_item(window, "dataViewFilterRowsOperator",
                        "(function() { const r = []; for (let i = 0; i < count; i++) r.push(textAt(i)); return r })()")
        assert list(shown)[:16] == ALL_LABELS and len(list(shown)) == 22
        assert [dict(c)["name"] for c in child(window, "dataViewFilterRowsDialog").property("operatorChoices")][:16] == ALL_OPERATORS
    finally:
        finish(window, controller)


def test_the_numeric_group_is_set_apart_by_a_divider_above_its_first_entry(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, NAME)
        shown = in_item(window, "dataViewFilterRowsOperator", """(function() {
            popup.open()
            const view = popup.contentItem
            const dividers = []
            for (let i = 0; i < count; i++) {
                const item = view.itemAtIndex(i)
                if (item === null) { return [-1] }
                for (let k = 0; k < item.children.length; k++) {
                    if (item.children[k].objectName === "dataViewFilterRowsOperatorDivider_" + i && item.children[k].visible) {
                        dividers.push(i)
                    }
                }
            }
            popup.close()
            return dividers })()""")
        assert list(shown) == [12, 16], f"the divider must show above entries 12 and 16 only, got {list(shown)}"
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ all sixteen operators


@pytest.mark.parametrize("operator,label", list(zip(ALL_OPERATORS, ALL_LABELS)))
def test_each_of_the_sixteen_operators_through_the_dialog_gives_the_rows_of_the_controller_command(
    tmp_path: Path, operator: str, label: str
) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        set_measure(controller, "Count", "COUNTROWS(sales) + 0")
        column = QTY if operator in pq_plan.NUMERIC_FILTER_OPERATORS else NAME
        column_name = HEADERS_V[column]
        value = VALUE_OF.get(operator, "")
        _open_filter(window, column)
        choose_operator(window, label)
        assert visible(window, "dataViewFilterRowsValue") is (operator not in NO_VALUE)
        if operator not in NO_VALUE:
            type_into(window, "dataViewFilterRowsValue", value)
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False, controller.statusMessage
        via_dialog = table_rows(controller)
        step = record(controller)["derived"]["steps"][0]
        assert step == {"op": "filter_rows", "column": column_name, "operator": operator, "value": value}
        expected = _expected(operator, value)
        assert via_dialog == cells_of(expected)
        assert controller._measure_values["Count"] == str(len(expected))
        # The same command called directly gives the same rows (undo first, so both start from the full table).
        assert controller.undoLastStoreStep(sid) is True
        assert controller.filterStoreRows(sid, column_name, operator, value) is True
        wait_for_job(controller)
        assert table_rows(controller) == via_dialog
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ the value field


@pytest.mark.parametrize("label", NUMBER_LABELS)
def test_the_numeric_operators_show_the_value_field_and_an_empty_value_is_refused_inside_the_dialog(
    tmp_path: Path, label: str
) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, QTY)
        choose_operator(window, label)
        assert visible(window, "dataViewFilterRowsValue") is True
        click(window, "dataViewFilterRowsOk")
        window.process()
        assert visible(window, "dataViewFilterRowsDialog") is True
        assert text_of(window, "dataViewFilterRowsRefusal") == "Expected a finite number."
        assert controller.statusMessage == "Expected a finite number."
        assert "derived" not in record(controller)
    finally:
        finish(window, controller)


def test_a_value_that_is_no_number_keeps_the_dialog_open_and_typing_clears_the_text(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, QTY)
        choose_operator(window, "is less than")
        type_into(window, "dataViewFilterRowsValue", "abc")
        click(window, "dataViewFilterRowsOk")
        window.process()
        assert visible(window, "dataViewFilterRowsDialog") is True
        assert text_of(window, "dataViewFilterRowsRefusal") == "Expected a finite number."
        assert controller._large_import_job is None
        type_into(window, "dataViewFilterRowsValue", "1")
        assert visible(window, "dataViewFilterRowsRefusal") is False
        assert visible(window, "dataViewFilterRowsDialog") is True
    finally:
        finish(window, controller)


def test_the_four_blank_and_null_operators_are_still_the_only_ones_that_hide_the_value_field(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, NAME)
        hidden = []
        for operator, label in zip(ALL_OPERATORS, ALL_LABELS):
            choose_operator(window, label)
            if not visible(window, "dataViewFilterRowsValue"):
                hidden.append(operator)
        assert hidden == NO_VALUE
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ a refusal found in the job


def test_a_refusal_found_only_in_the_job_closes_the_dialog_and_shows_in_the_status_line(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        before = table_rows(controller)
        _open_filter(window, NAME)  # the name column holds text: the first cell is not a number
        choose_operator(window, "is greater than")
        type_into(window, "dataViewFilterRowsValue", "5")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        text = "Value ' Ann' in row 1 of column 'name' is not a valid number."
        assert visible(window, "dataViewFilterRowsDialog") is False, "the dialog closed when the job started"
        assert controller.statusMessage == text
        assert status_bar_shows(window, text), "the text must be visible in the real status line"
        assert "derived" not in record(controller) and table_rows(controller) == before
        assert controller._large_import_job is None and controller._project_store.is_commit_pending is False
        assert no_modal_window_left(window)
        # The dialog opens again with no old text in it.
        _open_filter(window, QTY)
        assert visible(window, "dataViewFilterRowsRefusal") is False
    finally:
        finish(window, controller)


def test_a_numeric_filter_through_the_dialog_can_be_undone_from_the_menu(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, QTY)
        choose_operator(window, "is greater than or equal to")
        type_into(window, "dataViewFilterRowsValue", "30")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert count_rows(controller) == len(_py_numeric_qty("greater_than_or_equal", "30"))
        open_menu(window, 0)
        trigger(window, 0, "undo")
        window.process()
        assert count_rows(controller) == len(ROWS_V) and "derived" not in record(controller)
    finally:
        finish(window, controller)
