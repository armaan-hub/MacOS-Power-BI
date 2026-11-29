"""E2a-2 S5b: the Filter rows dialog with the six date operators as a third group (22 entries), in the real window.

Same contract as the text and numeric operators: a refusal found BEFORE the job (a bad value, a text-typed column) stays
inside the dialog as a label; a refusal found only in the job (aware against naive, an unusual date form) cannot stay (the
dialog closes when the job starts), so it shows in the status line of the window. Rows are compared with the in-memory
engine's answer for the same steps.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from analytics_studio.store import pq_plan
from tests.store_date_step_support import DATE_OPERATORS, DATE_PHRASES, VALUE_OPERATORS, engine_outcome, filter_step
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

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

TEXT_LABELS = ["equals", "does not equal", "contains", "does not contain", "begins with", "does not begin with",
               "ends with", "does not end with", "is blank", "is not blank", "is null", "is not null"]
NUMBER_LABELS = ["is greater than", "is greater than or equal to", "is less than", "is less than or equal to"]
DATE_LABELS = ["is before", "is after", "is on or after", "is on or before", "is earliest", "is latest"]
ALL_OPERATORS = (list(pq_plan.TEXT_FILTER_OPERATORS) + list(pq_plan.NUMERIC_FILTER_OPERATORS)
                 + list(pq_plan.DATE_FILTER_OPERATORS))
ALL_LABELS = TEXT_LABELS + NUMBER_LABELS + DATE_LABELS
NO_VALUE = ["is_blank", "is_not_blank", "is_null", "is_not_null", "is_earliest", "is_latest"]
HINT = "yyyy-mm-dd or yyyy-mm-dd hh:mm[:ss]"
TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"
EXOTIC = "The column holds dates in a form the store cannot compare exactly yet."
NAME, QTY, DAY, NOTE = 0, 1, 2, 3  # column positions of the test table (text, number, date, text)
VALUE_TEXT = "Transformation step 1 needs a valid date (yyyy-mm-dd) or datetime value."


def _open_filter(window: Window, index: int) -> None:
    window.right_click_header(index)
    trigger(window, index, "filter")
    assert visible(window, "dataViewFilterRowsDialog")


def _wait(window: Window, controller) -> None:
    wait_for_job(controller)
    window.process()


def _value(operator: str) -> str:
    return "2026-01-03" if operator in VALUE_OPERATORS else ""


# ------------------------------------------------------------------------------------------ the operator list


def test_the_operator_list_is_text_then_numeric_then_date_operators_in_order_22_entries(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        choices = [dict(c) for c in controller.storeFilterOperators()]
        assert len(choices) == 22
        assert [c["name"] for c in choices] == ALL_OPERATORS
        assert [c["label"] for c in choices] == ALL_LABELS
        assert [c["name"] for c in choices if not c["takesValue"]] == NO_VALUE
        assert [c["group"] for c in choices] == ["text"] * 12 + ["number"] * 4 + ["date"] * 6
        assert [i for i, c in enumerate(choices) if c["startsGroup"]] == [12, 16]
        assert [c["name"] for c in choices[16:]] == ["date_before", "date_after", "date_on_or_after",
                                                     "date_on_or_before", "is_earliest", "is_latest"]
        _open_filter(window, DAY)
        shown = in_item(window, "dataViewFilterRowsOperator",
                        "(function() { const r = []; for (let i = 0; i < count; i++) r.push(textAt(i)); return r })()")
        assert list(shown) == ALL_LABELS
        assert [dict(c)["name"] for c in child(window, "dataViewFilterRowsDialog").property("operatorChoices")] == ALL_OPERATORS
    finally:
        finish(window, controller)


def test_the_date_group_is_set_apart_by_a_divider_above_its_first_entry_as_the_numeric_group_is(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        shown = in_item(window, "dataViewFilterRowsOperator", """(function() {
            popup.open()
            const view = popup.contentItem
            const dividers = []
            for (let i = 0; i < count; i++) {
                view.positionViewAtIndex(i, ListView.Contain)
                const item = view.itemAtIndex(i)
                if (item === null) { popup.close(); return [-1] }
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


# ------------------------------------------------------------------------------------------ the value field and its hint


def test_only_the_two_earliest_and_latest_operators_join_the_blank_and_null_ones_in_hiding_the_value_field(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        hidden = []
        for operator, label in zip(ALL_OPERATORS, ALL_LABELS):
            choose_operator(window, label)
            if not visible(window, "dataViewFilterRowsValue"):
                hidden.append(operator)
        assert hidden == NO_VALUE
    finally:
        finish(window, controller)


def test_the_value_hint_shows_the_date_forms_for_the_four_value_operators_and_plain_value_for_the_others(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        for operator, label in zip(ALL_OPERATORS, ALL_LABELS):
            choose_operator(window, label)
            if operator in NO_VALUE:
                continue
            hint = str(child(window, "dataViewFilterRowsValue").property("placeholderText"))
            assert hint == (HINT if operator in VALUE_OPERATORS else "Value"), (operator, hint)
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ the six operators


@pytest.mark.parametrize("operator,label", list(zip(DATE_OPERATORS, DATE_LABELS)))
def test_each_date_operator_through_the_dialog_sends_that_operator_and_gives_the_rows_of_the_controller_command_and_the_engine(
    tmp_path: Path, operator: str, label: str
) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        set_measure(controller, "Count", "COUNTROWS(sales) + 0")
        value = _value(operator)
        _open_filter(window, DAY)
        choose_operator(window, label)
        assert visible(window, "dataViewFilterRowsValue") is (operator in VALUE_OPERATORS)
        if value:
            type_into(window, "dataViewFilterRowsValue", value)
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False, controller.statusMessage
        via_dialog = table_rows(controller)
        step = record(controller)["derived"]["steps"][0]
        assert step == {"op": "filter_rows", "column": "day", "operator": operator, "value": value}
        kind, expected = engine_outcome(ROWS_V, [filter_step("day", operator, value)], HEADERS_V)
        assert kind == "ok" and via_dialog == expected
        assert controller._measure_values["Count"] == str(len(expected))
        assert controller.statusMessage.startswith(
            f"Filtered rows where 'day' {DATE_PHRASES[operator]}" + (f" '{value}'" if value else ""))
        # The same command called directly gives the same rows (undo first, so both start from the full table).
        assert controller.undoLastStoreStep(sid) is True
        assert controller.filterStoreRows(sid, "day", operator, value) is True
        wait_for_job(controller)
        assert table_rows(controller) == via_dialog
        assert no_modal_window_left(window)
    finally:
        finish(window, controller)


def test_a_date_operator_on_a_number_column_through_the_dialog_gives_the_engines_empty_table(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, QTY)
        choose_operator(window, "is after")
        type_into(window, "dataViewFilterRowsValue", "2026-01-01")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False
        assert engine_outcome(ROWS_V, [filter_step("qty", "date_after", "2026-01-01")], HEADERS_V) == ("ok", [])
        assert table_rows(controller) == []
    finally:
        finish(window, controller)


def test_enter_in_the_value_field_submits_a_date_filter(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        choose_operator(window, "is on or before")
        type_into(window, "dataViewFilterRowsValue", "2026-01-02")
        QTest.keyClick(window.window, Qt.Key.Key_Return)
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False, controller.statusMessage
        assert table_rows(controller) == engine_outcome(
            ROWS_V, [filter_step("day", "date_on_or_before", "2026-01-02")], HEADERS_V)[1]
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ refusals before the job stay inside


@pytest.mark.parametrize("label", DATE_LABELS[:4])
@pytest.mark.parametrize("typed", ["", "tomorrow", "2026-1-5"])
def test_a_missing_or_bad_date_value_is_refused_inside_the_dialog_with_the_engines_text(tmp_path: Path, label: str, typed: str) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        choose_operator(window, label)
        if typed:
            type_into(window, "dataViewFilterRowsValue", typed)
        click(window, "dataViewFilterRowsOk")
        window.process()
        assert visible(window, "dataViewFilterRowsDialog") is True
        assert text_of(window, "dataViewFilterRowsRefusal") == VALUE_TEXT
        assert controller.statusMessage == VALUE_TEXT
        assert controller._large_import_job is None and "derived" not in record(controller)
        type_into(window, "dataViewFilterRowsValue", "1")
        assert visible(window, "dataViewFilterRowsRefusal") is False, "typing clears the text"
        assert visible(window, "dataViewFilterRowsDialog") is True
    finally:
        finish(window, controller)


@pytest.mark.parametrize("label,operator", list(zip(DATE_LABELS, DATE_OPERATORS)))
def test_a_text_typed_column_is_refused_inside_the_dialog_with_the_engines_type_text(tmp_path: Path, label: str, operator: str) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, NAME)  # the name column is text
        choose_operator(window, label)
        if operator in VALUE_OPERATORS:
            type_into(window, "dataViewFilterRowsValue", "2026-01-03")
        click(window, "dataViewFilterRowsOk")
        window.process()
        text = "Date filter on column 'name' requires a date or datetime column. Place it after a type conversion."
        assert visible(window, "dataViewFilterRowsDialog") is True
        assert text_of(window, "dataViewFilterRowsRefusal") == text
        assert controller._large_import_job is None and "derived" not in record(controller)
        assert table_rows(controller) == cells_of(ROWS_V)
    finally:
        finish(window, controller)


# ------------------------------------------------------------------------------------------ a refusal found in the job


@pytest.mark.parametrize("rows,label,value,text", [
    # naive value against an aware cell: the engine's own TypeError text
    ([["a", "2026-01-05 10:00"], ["b", "2026-01-05T11:00:00Z"], ["c", "2026-01-01 00:00"]], "is before", "2026-01-05", TYPE_ERROR),
    # earliest of naive and aware cells
    ([["a", "2026-01-05 10:00"], ["b", "2026-01-05T11:00:00Z"], ["c", "2026-01-01 00:00"]], "is earliest", "", TYPE_ERROR),
    # a compact date: the engine reads it, the store refuses it by name
    ([["a", "20260105"], ["b", "2026-01-02"], ["c", "2026-01-01"]], "is after", "2026-01-01", EXOTIC),
])
def test_a_refusal_found_only_in_the_job_closes_the_dialog_and_shows_in_the_status_line(
    tmp_path: Path, rows: list, label: str, value: str, text: str
) -> None:
    controller, _sid = make_controller(tmp_path, ["id", "when"], rows)
    window = Window(controller)
    try:
        assert controller._active_store_candidate.model_types["when"] in ("date", "datetime")
        before = table_rows(controller)
        _open_filter(window, 1)
        choose_operator(window, label)
        if value:
            type_into(window, "dataViewFilterRowsValue", value)
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert visible(window, "dataViewFilterRowsDialog") is False, "the dialog closed when the job started"
        assert controller.statusMessage == text
        assert status_bar_shows(window, text), "the text must be visible in the real status line"
        assert "derived" not in record(controller) and table_rows(controller) == before
        assert controller._large_import_job is None and controller._project_store.is_commit_pending is False
        assert no_modal_window_left(window)
        # The dialog opens again with no old text in it.
        _open_filter(window, 1)
        assert visible(window, "dataViewFilterRowsRefusal") is False
    finally:
        finish(window, controller)


def test_a_date_filter_through_the_dialog_can_be_undone_from_the_menu(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_V, ROWS_V)
    window = Window(controller)
    try:
        _open_filter(window, DAY)
        choose_operator(window, "is latest")
        click(window, "dataViewFilterRowsOk")
        _wait(window, controller)
        assert count_rows(controller) == len(engine_outcome(ROWS_V, [filter_step("day", "is_latest")], HEADERS_V)[1])
        open_menu(window, 0)
        trigger(window, 0, "undo")
        window.process()
        assert count_rows(controller) == len(ROWS_V) and "derived" not in record(controller)
    finally:
        finish(window, controller)
