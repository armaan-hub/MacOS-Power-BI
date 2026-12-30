"""M1: the Change-type controls work on a large-data (store) table in the real window.

The "Column type" row of the data view (typeColumnCombo, typeValueCombo, typeApplyButton) and the ribbon combo
columnToolsDataType call setColumnType; on a store table that runs the same store convert as the grid menu. A column
that already holds converted cells gets a disabled combo and Apply, with the tooltip text from the controller; "Convert
to text" is hidden for it in the grid header menu. Each test drives the real window (offscreen) and reads its state.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store import pq_facts
from analytics_studio.store.pq_plan import CONVERT_RUN_CAP_TEXT, convert_type_label
from tests.store_convert_types_support import (
    CHANGED,
    FIVE,
    HEADERS_K,
    ROWS_K,
    cells_text,
    convert,
    engine_text_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    store_cells,
    types_everywhere,
    wait_for_job,
)
from tests.store_undo_support import undo
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (qapp, no_blocking_dialogs)

COLUMN_OF = {"date": "day", "datetime": "stamp", "whole_number": "whole", "decimal_number": "price", "boolean": "flag"}
TYPE_ORDER = ["text", "any", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
RIBBON_ORDER = ["text", "whole_number", "decimal_number", "boolean", "date", "datetime", "time"]
HINT = (
    "This column was already converted. Undo the last step if it is still available, or use Reload table to "
    "start over (this clears all steps)."
)
BAD_VALUES = "The column holds values in a form the store cannot convert exactly yet."
CONVERT_POSITION = 16
INDEX_OF = {name: index for index, name in enumerate(HEADERS_K)}


def _on(window: Window, name: str, source: str) -> Any:
    """Evaluate a JavaScript expression with the object named ``name`` as its scope (a bounded, checked read)."""
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    expression = QQmlExpression(window.engine.contextForObject(item), item, source)
    value, _failed = expression.evaluate()  # a call that returns nothing reports "failed"; the error is what counts
    assert not expression.hasError(), f"{name}: {source!r}: {expression.error().toString()}"
    return value


def _click(window: Window, name: str) -> None:
    """A real left click on the control named ``name`` (a disabled control gets no click, as for a user)."""
    item = window.child(name)
    assert item is not None, f"{name} must exist in the window"
    center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    window.process()


def _click_header(window: Window, index: int) -> None:
    _click(window, f"dataColumnHeaderName_{index}")


def _pick_and_apply(window: Window, column: str, type_name: str) -> None:
    _on(window, "typeColumnCombo", f"currentIndex = {INDEX_OF[column]}")
    window.process()
    _on(window, "typeValueCombo", f"currentIndex = {TYPE_ORDER.index(type_name)}")
    _click(window, "typeApplyButton")


def _menu_entry_visible(window: Window, index: int) -> bool:
    window.right_click_header(index)
    window.wait_header(index, "headerColumnMenu.opened", True)
    visible = window.in_header(index, f"headerColumnMenu.itemAt({CONVERT_POSITION}).visible")
    window.in_header(index, "(function() { headerColumnMenu.close(); return true })()")
    window.process()
    return bool(visible)


def _text_first(controller: StudioController, sid: str, column: str) -> None:
    """The app types these columns; a convert to text first makes the model type text (an untracked step), so the
    Change-type controls have a text column to convert."""
    if controller._active_store_candidate.model_types[column] == "text":
        return  # the app already types this column text (whole and price in the fixture)
    assert convert(controller, sid, column, "text") is True, controller.statusMessage


def _bury(controller: StudioController, sid: str, window: Window) -> None:
    """A later step that changes no cell. While a Change Type is the LAST step a second one is answered (OI-762, as a
    small table replaces the step) and the controls stay open; after this step they lock."""
    assert controller.keepTopStoreRows(sid, len(ROWS_K)) is True, controller.statusMessage
    wait_for_job(controller)
    window.process()


def _make(tmp_path: Path, rows: list[list[Any]] | None = None) -> tuple[StudioController, str]:
    controller, sid = make_controller(tmp_path, HEADERS_K, rows or ROWS_K)
    return controller, sid


@pytest.mark.parametrize("type_name", FIVE)
def test_the_combo_and_apply_convert_a_store_column_to_each_new_type(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    column = COLUMN_OF[type_name]
    try:
        _text_first(controller, sid, column)
        _pick_and_apply(window, column, type_name)
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == CHANGED.format(column=column, type=convert_type_label(type_name), rows=len(ROWS_K))
        assert controller.columnTypes[INDEX_OF[column]] == {"column": column, "type": type_name}
        assert all(types[column] == type_name for types in types_everywhere(controller))
        steps = record(controller)["derived"]["steps"]
        assert steps[-1] == {"op": "convert_type", "column": column, "type": type_name}
        assert store_cells(controller) == engine_text_rows(ROWS_K, steps), "the cells equal the engine's"
    finally:
        window.close()
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_the_ribbon_combo_converts_a_store_column_to_each_new_type(tmp_path: Path, type_name: str) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    column = COLUMN_OF[type_name]
    try:
        _text_first(controller, sid, column)
        window.process()
        _click_header(window, INDEX_OF[column])
        assert _on(window, "columnToolsDataType", "enabled") is True
        ribbon = RIBBON_ORDER.index(type_name)
        _on(window, "columnToolsDataType", f"currentIndex = {ribbon}")
        _on(window, "columnToolsDataType", f"activated({ribbon})")
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == CHANGED.format(column=column, type=convert_type_label(type_name), rows=len(ROWS_K))
        assert all(types[column] == type_name for types in types_everywhere(controller))
    finally:
        window.close()
        controller._close_project_store()


@pytest.mark.parametrize("type_name", FIVE)
def test_a_converted_column_has_a_disabled_combo_apply_and_menu_entry_and_undo_enables_them(
    tmp_path: Path, type_name: str
) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    column = COLUMN_OF[type_name]
    index = INDEX_OF[column]
    try:
        _text_first(controller, sid, column)
        _pick_and_apply(window, column, type_name)
        wait_for_job(controller)
        window.process()
        assert controller.storeConvertedColumns == []  # the last step: a second type is answered
        _on(window, "typeColumnCombo", f"currentIndex = {index}")
        window.process()
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "enabled") is True)
        assert _on(window, "typeApplyButton", "enabled") is True
        _bury(controller, sid, window)
        assert controller.storeConvertedColumns == [column]
        assert controller.storeConvertedHint == HINT
        _on(window, "typeColumnCombo", f"currentIndex = {index}")
        window.process()
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "enabled") is False)
        assert _on(window, "typeApplyButton", "enabled") is False
        assert _menu_entry_visible(window, index) is False
        assert undo(controller, sid) is True
        window.process()
        alone = len(record(controller)["derived"]["steps"]) == 1  # the raw table answers; a text step before: not
        assert controller.storeConvertedColumns == ([] if alone else [column])
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "enabled") is alone)
        assert _on(window, "typeApplyButton", "enabled") is alone
    finally:
        window.close()
        controller._close_project_store()


def test_the_ribbon_combo_is_disabled_for_a_converted_column_and_enabled_after_undo(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    try:
        _text_first(controller, sid, "whole")
        assert convert(controller, sid, "whole", "whole_number") is True
        window.process()
        _click_header(window, INDEX_OF["whole"])
        assert window.wait_until(lambda: _on(window, "columnToolsDataType", "enabled") is True)
        _bury(controller, sid, window)
        _click_header(window, INDEX_OF["whole"])
        assert window.wait_until(lambda: _on(window, "columnToolsDataType", "enabled") is False)
        assert undo(controller, sid) is True
        window.process()
        _click_header(window, INDEX_OF["whole"])
        assert window.wait_until(lambda: _on(window, "columnToolsDataType", "enabled") is True)
    finally:
        window.close()
        controller._close_project_store()


def test_a_refused_change_shows_the_refusal_leaves_everything_and_restores_the_combo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [list(row) for row in ROWS_K]
    rows[0][INDEX_OF["stamp"]] = "2026-01-05T10:00:30+04:00"  # an aware datetime: an odd cell
    controller, sid = _make(tmp_path, rows)
    window = Window(controller)
    try:
        _text_first(controller, sid, "stamp")
        monkeypatch.setattr(pq_facts, "CONVERT_RUN_CAP", 0)  # UX31 OI-755: the refusal left is the odd cell cap
        before = store_cells(controller)
        types_before = types_everywhere(controller)
        _pick_and_apply(window, "stamp", "datetime")
        wait_for_job(controller)
        window.process()
        assert controller.statusMessage == CONVERT_RUN_CAP_TEXT
        # OI-632: plan 36.3 (5), the column already changed to Text holds the en-US text of each value; the aware cell is no value
        stamp, expected = INDEX_OF["stamp"], cells_text(rows)
        undecided = set()  # what a fraction of a second reads as is not decided here: that cell is compared to `before` only
        for number, row in enumerate(expected):
            try:
                value = datetime.fromisoformat(row[stamp])
            except ValueError:
                continue
            if value.microsecond:
                undecided.add(number)
            elif value.tzinfo is None:
                row[stamp] = f"{value.month}/{value.day}/{value.year:04d} {value.hour % 12 or 12}:{value:%M:%S} {'PM' if value.hour >= 12 else 'AM'}"
        assert store_cells(controller) == before
        decided = lambda cells: [[cell for at, cell in enumerate(row) if not (at == stamp and number in undecided)]
                                 for number, row in enumerate(cells)]
        assert decided(before) == decided(expected)
        assert types_everywhere(controller) == types_before
        assert window.wait_until(lambda: _on(window, "typeValueCombo", "currentValue") == "text")
    finally:
        window.close()
        controller._close_project_store()


def test_a_time_or_any_pick_gets_the_plans_named_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    try:
        _text_first(controller, sid, "day")
        _pick_and_apply(window, "day", "time")
        assert controller.statusMessage == "Convert to Time is not available for large tables yet."
        assert record(controller)["derived"]["steps"] == [
            {"op": "convert_type", "column": "day", "type": "text", "cells": "pbi_decimal"}  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md): a to-text step added now is marked pbi_decimal
        ]
    finally:
        window.close()
        controller._close_project_store()


def test_set_column_type_on_a_store_table_runs_the_store_convert_or_names_the_refusal(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert controller.setColumnType("whole", "bogus") is False
        assert controller.statusMessage == "That column type is not supported."
        assert controller.setColumnType("day", "time") is False
        assert controller.statusMessage == "Convert to Time is not available for large tables yet."
        assert controller.setColumnType("whole", "whole_number") is True
        wait_for_job(controller)
        assert controller.statusMessage == CHANGED.format(column="whole", type="Whole number", rows=len(ROWS_K))
    finally:
        controller._close_project_store()


def test_convert_to_text_is_shown_for_a_typed_column_and_hidden_once_it_is_converted(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    window = Window(controller)
    try:
        assert _menu_entry_visible(window, INDEX_OF["day"]) is True  # typed date, not converted: shown
        assert convert(controller, sid, "day", "date") is True, controller.statusMessage
        window.process()
        assert _menu_entry_visible(window, INDEX_OF["day"]) is True  # the last step: Text reads the file's cell
        _bury(controller, sid, window)
        assert _menu_entry_visible(window, INDEX_OF["day"]) is False  # converted: hidden
        other = next(
            name for name, kind in controller._active_store_candidate.model_types.items()
            if kind != "text" and name != "day"
        )
        assert _menu_entry_visible(window, INDEX_OF[other]) is True  # another typed column: still shown
    finally:
        window.close()
        controller._close_project_store()
