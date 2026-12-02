"""E1a-1: the grid header menu item "Remove column" (DataView.qml) in the real window.

The item must show for a CSV table held in the large-data store and be hidden for an in-memory table and
for a Parquet store table. Triggering it must remove the column through the real controller command.
"""

from __future__ import annotations

import os
import time
import warnings
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tests.test_controller_store_remove_column import (
    make_controller,
    no_blocking_dialogs,
    qapp,
    wait_for_job,
    write_csv,
)

# The fixtures (the autouse one blocks real dialogs) are re-used from the sibling test module by name.
FIXTURES = (qapp, no_blocking_dialogs)

QQuickStyle.setStyle("Basic")
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"

# Titles of the leftover modal windows that close_stale_modal_windows closed (every one also raises a UserWarning).
STALE_MODAL_CLOSED: list[str] = []


class Window:
    def __init__(self, controller: StudioController) -> None:
        self.app = QApplication.instance()
        self.controller = controller
        self.engine = QQmlEngine()
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(QML)))
        self.window = self.component.createWithInitialProperties({"studioController": controller})
        assert self.window is not None, "\n".join(e.toString() for e in self.component.errors())
        self.window.resize(1500, 900)
        self.window.show()
        self.window.requestActivate()
        QTest.qWaitForWindowExposed(self.window)
        controller.setCurrentView("Data")
        self.process()

    def process(self) -> None:
        for _ in range(4):
            self.app.processEvents()
            QTest.qWait(10)

    def wait_until(self, condition, timeout_s: float = 10.0) -> bool:
        """Pump the event loop until ``condition()`` is true or ``timeout_s`` passes (bounded; a loaded machine only
        makes it take longer). Returns the last value of the condition."""
        deadline = time.monotonic() + timeout_s
        value = bool(condition())
        while not value and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
            value = bool(condition())
        return value

    def wait_header(self, index: int, source: str, expected: Any = True) -> None:
        """Wait until a JavaScript expression in the header delegate of column ``index`` gives ``expected``."""
        assert self.wait_until(lambda: self.in_header(index, source) == expected), f"{source} never became {expected!r}"

    def child(self, name: str) -> QObject | None:
        item = self.window.findChild(QObject, name)
        if item is not None:
            return item
        matches: list[QObject] = []

        def walk(parent) -> None:
            for candidate in parent.childItems():
                if candidate.objectName() == name:
                    matches.append(candidate)
                walk(candidate)

        walk(self.window.contentItem())
        return matches[0] if matches else None

    def in_header(self, index: int, source: str):
        """Evaluate a JavaScript expression in the context of the header delegate of column ``index``
        (the Menu is declared inside the delegate, so its id `headerColumnMenu` is visible there)."""
        header = self.child(f"dataColumnHeaderName_{index}")
        assert header is not None, "the column header must exist"
        expression = QQmlExpression(self.engine.contextForObject(header), header, source)
        value, failed = expression.evaluate()
        assert not failed and not expression.hasError(), expression.error().toString()
        return value

    def close_stale_modal_windows(self) -> list[str]:
        """Close application-modal windows that an earlier test left open (returns their titles).

        Such a window (for example the progress dialog of a large import) makes Qt drop every mouse event sent to
        another window, so a click never reaches the grid. It is closed here, not worked around, and only a modal
        window other than this one is touched.
        """
        closed: list[str] = []
        for _ in range(10):
            self.app.processEvents()
            modal = QGuiApplication.modalWindow()
            if modal is None or modal is self.window:
                break
            title = modal.title() or modal.objectName() or type(modal).__name__
            closed.append(title)
            STALE_MODAL_CLOSED.append(title)
            warnings.warn(f"closed a leftover application-modal window left by an earlier test: {title!r}", stacklevel=2)
            modal.close()
        return closed

    def right_click_header(self, index: int = 0) -> None:
        self.close_stale_modal_windows()
        header = self.child(f"dataColumnHeaderName_{index}")
        assert header is not None, "the column header must exist"
        center = header.mapToScene(QPointF(header.width() / 2, header.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, center)
        self.process()

    def close(self) -> None:
        self.controller._dirty = False
        self.window.close()
        self.window.deleteLater()
        self.component.deleteLater()
        self.engine.deleteLater()


def test_menu_item_is_shown_for_a_store_csv_table_and_removes_the_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        assert controller.canRemoveStoreColumn is True
        window.right_click_header(1)  # the "region" header
        window.wait_header(1, "headerColumnMenu.opened", True)
        window.wait_header(1, "headerColumnMenu.itemAt(0).height > 0", True)
        assert window.in_header(1, "headerColumnMenu.itemAt(0).text") == "Remove column"
        assert window.in_header(1, "headerColumnMenu.itemAt(0).visible") is True
        window.in_header(1, "(function() { headerColumnMenu.itemAt(0).triggered(); return true })()")
        wait_for_job(controller)
        window.process()
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
        assert controller.statusMessage == "Removed column 'region': 3 columns, 7 rows."
        assert controller._project["data_sources"][0]["store"]["derived"]["steps"] == [
            {"op": "remove_column", "column": "region"}]
    finally:
        window.close()
        controller._close_project_store()


def test_menu_item_is_hidden_and_the_menu_stays_closed_for_an_in_memory_table(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    assert controller._commit_import(source, parse_file(source)) is True
    window = Window(controller)
    try:
        assert controller.canRemoveStoreColumn is False
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False  # the right click did not open the menu
        assert window.in_header(0, "headerColumnMenu.itemAt(0).text") == "Remove column"
        # Open it by hand: the item must still be hidden (an open menu shows every visible item).
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert window.in_header(0, "headerColumnMenu.opened") is True
        assert window.in_header(0, "headerColumnMenu.itemAt(0).visible") is False
        assert window.in_header(0, "headerColumnMenu.itemAt(0).height") == 0
        before = controller._project["data_sources"][0]
        window.in_header(0, "(function() { headerColumnMenu.itemAt(0).triggered(); return true })()")
        window.process()
        assert controller.statusMessage == "Remove column is available only for large-data tables imported from CSV."
        assert controller._project["data_sources"][0] is before
        assert "derived" not in (controller._project["data_sources"][0].get("store") or {})
    finally:
        window.close()
        controller._close_project_store()


def test_menu_item_is_hidden_for_a_parquet_store_table(tmp_path: Path) -> None:
    import duckdb

    path = tmp_path / "p.parquet"
    connection = duckdb.connect()
    connection.execute(f"COPY (SELECT 1 AS a, 'x' AS b UNION ALL SELECT 2, 'y') TO '{path}' (FORMAT parquet)")
    connection.close()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller._import_large(path, {"kind": "parquet", "options": {}}) is True
    wait_for_job(controller)
    window = Window(controller)
    try:
        assert controller.largeTableLoaded is True
        assert controller.canRemoveStoreColumn is False
        window.right_click_header(0)
        assert window.in_header(0, "headerColumnMenu.opened") is False
        window.in_header(0, "(function() { headerColumnMenu.popup(); return true })()")
        window.process()
        assert window.in_header(0, "headerColumnMenu.opened") is True
        assert window.in_header(0, "headerColumnMenu.itemAt(0).visible") is False
        assert window.in_header(0, "headerColumnMenu.itemAt(0).height") == 0
    finally:
        window.close()
        controller._close_project_store()


def test_a_leftover_modal_window_is_closed_and_reported(tmp_path: Path) -> None:
    controller = StudioController()
    window = Window(controller)
    leftover = QDialog()
    leftover.setWindowTitle("Leftover progress window")
    leftover.setWindowModality(Qt.WindowModality.ApplicationModal)
    leftover.show()
    try:
        del STALE_MODAL_CLOSED[:]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            closed = window.close_stale_modal_windows()
        assert closed == ["Leftover progress window"]
        assert STALE_MODAL_CLOSED == ["Leftover progress window"]
        assert any("Leftover progress window" in str(w.message) and issubclass(w.category, UserWarning) for w in caught)
        assert not leftover.isVisible(), "the leftover modal window must be closed"
        assert QGuiApplication.modalWindow() is None
        assert window.close_stale_modal_windows() == []  # nothing left to close: no second report
    finally:
        leftover.close()
        leftover.deleteLater()
        window.window.close()
        window.window.deleteLater()
        window.engine.deleteLater()
        controller._close_project_store()
