"""M2: the words a user reads for a large-table Change type.

* the tooltip of a converted column names the undo as "the last step if it is still available" (undo depth is one);
* the type words (Text, Whole number, Decimal number, True/False, Date, Date/time, Time, Any) come from one mapping in
  analytics_studio/store/pq_plan.py; the Change-type list in DataView.qml shows the same words;
* on a store table "any" keeps its named refusal with the human name and "number" is "not supported", as on small tables;
* the column picked in the Column type row stays selected after Apply (the header model resets after a store step);
* a store project with a SMALL table active keeps the old Power Query refusal (no step, nothing changed).
"""

from __future__ import annotations

from pathlib import Path

import copy

from PySide6.QtCore import QPointF, Qt
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.store.pq_plan import CONVERT_TYPE_LABELS, convert_type_label
from tests.store_convert_types_support import (
    CHANGED,
    HEADERS_K,
    ROWS_K,
    convert,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    wait_for_job,
)
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (qapp, no_blocking_dialogs)

TOOLTIP = (
    "This column was already converted. Undo the last step if it is still available, or use Reload table to "
    "start over (this clears all steps)."
)
OLD_REFUSAL = (
    "Power Query transformations is not available for large-data tables yet. "
    "Smaller tables (up to 100,000 rows, 500,000 cells and 10 MB) have every feature; large tables support the data grid, sort, filter, column statistics, export, reports, measures and relationships to smaller tables."
)
TYPE_ORDER = ["text", "any", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
RIBBON_ORDER = ["text", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
INDEX_OF = {name: index for index, name in enumerate(HEADERS_K)}
H3 = ["a", "b", "c"]
ROWS3 = [["1", "10", "x"], ["2", "20", "y"], ["3", "30", "z"]]


def _on(window: Window, name: str, source: str):
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    expression = QQmlExpression(window.engine.contextForObject(item), item, source)
    value, _failed = expression.evaluate()
    assert not expression.hasError(), f"{name}: {source!r}: {expression.error().toString()}"
    return value


def _click(window: Window, name: str) -> None:
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    window.process()


def _pick_and_apply(window: Window, headers: list[str], column: str, type_name: str) -> None:
    _on(window, "typeColumnCombo", f"currentIndex = {headers.index(column)}")
    window.process()
    _on(window, "typeValueCombo", f"currentIndex = {TYPE_ORDER.index(type_name)}")
    _click(window, "typeApplyButton")


def test_the_tooltip_names_the_last_step_and_reload_and_is_read_by_the_controls(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    window = Window(controller)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        assert controller.storeConvertedHint == TOOLTIP
        window.process()
        _on(window, "typeColumnCombo", f"currentIndex = {INDEX_OF['whole']}")
        window.process()
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "ToolTip.text") == TOOLTIP)
    finally:
        window.close()
        controller._close_project_store()


def test_the_success_status_and_the_undo_label_use_the_human_words(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    try:
        assert convert(controller, sid, "whole", "whole_number") is True
        assert controller.statusMessage == CHANGED.format(column="whole", type="Whole number", rows=len(ROWS_K))
        assert convert(controller, sid, "day", "date") is True
        assert controller.undoStoreStepLabel == "Undo last step: Changed the type of 'day' to Date"
        assert convert(controller, sid, "stamp", "datetime") is True
        assert controller.undoStoreStepLabel == "Undo last step: Changed the type of 'stamp' to Date/time"
        assert convert(controller, sid, "flag", "boolean") is True
        assert controller.statusMessage == CHANGED.format(column="flag", type="True/False", rows=len(ROWS_K))
        assert "id" not in controller.statusMessage
    finally:
        controller._close_project_store()


def test_the_mapping_has_the_eight_words_and_the_list_in_the_window_shows_the_same_words(tmp_path: Path) -> None:
    assert CONVERT_TYPE_LABELS == {
        "text": "Text", "whole_number": "Whole number", "decimal_number": "Decimal number", "boolean": "True/False",
        "date": "Date", "datetime": "Date/time", "time": "Time", "any": "Any",
        "fixed_decimal": "Fixed decimal number", "percentage": "Percentage",  # UX7.3 C
    }
    controller, _sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    window = Window(controller)
    try:
        listed = _on(window, "typeValueCombo", "model.map(function(e) { return e.value + '=' + e.label }).join('|')")
        pairs = dict(item.split("=", 1) for item in str(listed).split("|"))
        for type_id in TYPE_ORDER:
            if type_id == "any":
                continue  # the combo says "Any (mixed)"; the words for the refusal say "Any" (named in the report)
            assert pairs[type_id] == convert_type_label(type_id), type_id
        ribbon = _on(window, "columnToolsDataType", "model.map(function(e) { return e.value + '=' + e.label }).join('|')")
        ribbon_pairs = dict(item.split("=", 1) for item in str(ribbon).split("|"))
        for type_id in RIBBON_ORDER:
            assert ribbon_pairs[type_id] == convert_type_label(type_id), type_id
    finally:
        window.close()
        controller._close_project_store()


def test_any_keeps_its_named_refusal_with_the_human_name_and_number_is_not_supported(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    try:
        assert controller.setColumnType("day", "any") is False
        assert controller.statusMessage == "Convert to Any is not available for large tables yet."
        assert controller.setColumnType("day", "number") is False
        assert controller.statusMessage == "That column type is not supported."
        assert controller.setColumnType("day", "time") is False
        assert controller.statusMessage == "Convert to Time is not available for large tables yet."
        assert record(controller).get("derived") is None
    finally:
        controller._close_project_store()


def test_a_store_table_with_a_small_table_active_keeps_the_old_power_query_refusal(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, HEADERS_K, ROWS_K)
    try:
        small = tmp_path / "small.csv"
        small.write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
        assert controller._commit_import(small, parse_file(small)) is True
        assert controller._active_store_candidate is None
        project_before = copy.deepcopy(controller._project)
        assert controller.setColumnType("x", "decimal_number") is False
        assert controller.statusMessage == OLD_REFUSAL
        assert controller.storeConvertedColumns == []
        assert controller._project == project_before, "no step, nothing changed"
    finally:
        controller._close_project_store()


def test_the_picked_column_stays_selected_after_apply_on_a_store_table(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path, H3, ROWS3)
    window = Window(controller)
    try:
        _pick_and_apply(window, H3, "b", "decimal_number")
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == CHANGED.format(column="b", type="Decimal number", rows=len(ROWS3))
        assert window.wait_until(lambda: _on(window, "typeColumnCombo", "currentText") == "b")
        assert _on(window, "typeColumnCombo", "currentIndex") == 1
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "currentValue") == "decimal_number")
    finally:
        window.close()
        controller._close_project_store()
