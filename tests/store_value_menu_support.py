"""Shared helpers for the tests of the six value-step entries of the grid header menu (E2a-1 part B2).

Everything runs in the real window (Main.qml, offscreen): the right click opens the real Menu, items are triggered the
way the menu triggers them, dialog fields are filled with real key events and the buttons are clicked with real mouse
events. Expected cells come from the plain Python helpers of tests/store_value_step_support.py.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQml import QJSValue
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

from analytics_studio.controller import StudioController
from tests.store_value_step_support import (  # noqa: F401  (re-exported for the test files)
    FIXTURES,
    HEADERS_V,
    ROWS_V,
    cells_of,
    export_rows,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    set_measure,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_remove_column_menu import Window

# Menu positions after the eight column and row entries (Remove column ... Remove top rows).
POSITIONS = {
    "filter": 8, "duplicates": 9, "duplicates_by_column": 10, "blank": 11, "trim": 12, "clean": 13, "replace": 14,
    "sort": 15, "convert": 16, "undo": 19,  # 17, 18: Fill down, Fill up (UX21.A2)
}
NAMES = {
    "filter": "FilterRows", "duplicates": "RemoveDuplicates", "duplicates_by_column": "RemoveDuplicatesByColumn",
    "blank": "RemoveBlankRows", "trim": "TrimText", "clean": "CleanText", "replace": "ReplaceValues",
    "sort": "SortRows", "undo": "UndoLastStep",
}
TEXTS = {
    "filter": "Filter rows…", "duplicates": "Remove duplicates",
    "duplicates_by_column": "Remove duplicates by this column", "blank": "Remove blank rows", "trim": "Trim text",
    "clean": "Clean text", "replace": "Replace values…",
    "sort": "Sort rows (permanent step)…",
}
DIALOGLESS = ("duplicates", "duplicates_by_column", "blank", "trim", "clean")


def item(window: Window, index: int, position: int, what: str) -> Any:
    return window.in_header(index, f"headerColumnMenu.itemAt({position}).{what}")


def open_menu(window: Window, index: int) -> None:
    """Right click the header of column ``index`` and wait until the menu shows its last value entry."""
    window.right_click_header(index)
    window.wait_header(index, "headerColumnMenu.opened", True)
    window.wait_header(index, f"headerColumnMenu.itemAt({POSITIONS['replace']}).height > 0", True)


def trigger(window: Window, index: int, key: str, open_first: bool = True) -> None:
    """Trigger the menu entry ``key`` of column ``index`` (the menu is opened first when it is not open)."""
    if open_first and window.in_header(index, "headerColumnMenu.opened") is not True:
        open_menu(window, index)
    window.in_header(index, f"(function() {{ headerColumnMenu.itemAt({POSITIONS[key]}).triggered(); return true }})()")
    window.process()


def child(window: Window, name: str) -> QObject:
    found = window.child(name)
    assert found is not None, f"{name} must exist"
    return found


def click(window: Window, name: str) -> None:
    """A real left mouse click in the middle of the button called ``name``."""
    button = child(window, name)
    centre = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
    QTest.mouseClick(window.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
    window.process()


def type_into(window: Window, name: str, text: str) -> None:
    """Give the field focus and type ``text`` with real key events (this emits textEdited, as a user would)."""
    field = child(window, name)
    field.forceActiveFocus()
    window.process()
    for character in text:
        QTest.keyClick(window.window, character)
    window.process()


def in_item(window: Window, name: str, source: str) -> Any:
    """Evaluate a JavaScript expression with the item called ``name`` as its scope (ids of DataView.qml are visible)."""
    target = child(window, name)
    expression = QQmlExpression(window.engine.contextForObject(target), target, source)
    value, failed = expression.evaluate()
    assert not failed and not expression.hasError(), expression.error().toString()
    return value.toVariant() if isinstance(value, QJSValue) else value


def choose_operator(window: Window, label: str) -> None:
    """Pick the operator with the shown ``label`` in the Filter rows dialog, as a user selecting it in the list."""
    labels = in_item(window, "dataViewFilterRowsOperator", "(function() { const r = []; for (let i = 0; i < count; i++) r.push(textAt(i)); return r })()")
    index = list(labels).index(label)
    in_item(window, "dataViewFilterRowsOperator", f"(function() {{ currentIndex = {index}; activated({index}); return true }})()")
    window.process()


def visible(window: Window, name: str) -> bool:
    return bool(child(window, name).property("visible"))


def text_of(window: Window, name: str) -> str:
    return str(child(window, name).property("text"))


def status_bar_shows(window: Window, message: str) -> bool:
    """True when the status line of the real window shows ``message`` (a visible Text item with room for text)."""
    def walk(parent: Any) -> bool:
        for candidate in parent.childItems():
            if (candidate.metaObject().className().startswith("QQuickText") and candidate.property("text") == message
                    and candidate.isVisible() and candidate.width() > 0 and candidate.height() > 0):
                return True
            if walk(candidate):
                return True
        return False

    return walk(window.window.contentItem())


def no_modal_window_left(window: Window) -> bool:
    window.process()
    modal = QGuiApplication.modalWindow()
    return modal is None or modal is window.window


def count_rows(controller: StudioController) -> int:
    return controller._active_store_candidate.row_count


def finish(window: Window, controller: StudioController) -> None:
    window.close()
    controller._close_project_store()


__all__ = [
    "DIALOGLESS", "FIXTURES", "HEADERS_V", "NAMES", "POSITIONS", "ROWS_V", "TEXTS", "Window", "cells_of", "child",
    "choose_operator", "click", "count_rows", "export_rows", "finish", "in_item", "item", "make_controller",
    "no_blocking_dialogs", "no_modal_window_left", "open_menu", "qapp", "record", "set_measure", "status_bar_shows",
    "table_rows", "tables", "text_of", "trigger", "type_into", "visible", "wait_for_job", "write_csv",
]
