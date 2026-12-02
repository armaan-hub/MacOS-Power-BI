"""A modal dialog left open by an earlier test must not stop the grid header menu from opening.

A progress dialog of a large import is application modal. While one is still open Qt drops every mouse event sent to
another window, so a right click on a column header does nothing. This happened in the full parallel run when an
earlier test of the same process left such a dialog behind.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QProgressDialog

from tests.store_column_step_support import FIXTURES, make_controller, no_blocking_dialogs, qapp
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


def _leave_a_modal_progress_dialog_open() -> QProgressDialog:
    dialog = QProgressDialog("Importing left_over.csv...", "Cancel", 0, 0)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.show()
    QGuiApplication.processEvents()
    assert dialog.isVisible() is True
    assert QGuiApplication.modalWindow() is not None
    return dialog


def test_a_stale_modal_progress_dialog_does_not_block_the_header_menu(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path)
    dialog = _leave_a_modal_progress_dialog_open()
    window = Window(controller)
    try:
        window.right_click_header(1)
        window.wait_header(1, "headerColumnMenu.opened", True)
        assert dialog.isVisible() is False
        assert QGuiApplication.modalWindow() is None
    finally:
        window.close()
        dialog.deleteLater()
        controller._close_project_store()


def test_the_window_under_test_is_never_closed_by_the_cleanup(tmp_path: Path) -> None:
    controller, _sid = make_controller(tmp_path)
    window = Window(controller)
    try:
        # the window under test is the application-modal one here, so the cleanup's own-window guard is what keeps it open
        window.window.hide()
        window.window.setModality(Qt.WindowModality.ApplicationModal)
        window.window.show()
        QTest.qWaitForWindowExposed(window.window)
        window.app.processEvents()
        assert QGuiApplication.modalWindow() is window.window
        assert window.close_stale_modal_windows() == []
        assert window.window.isVisible() is True
    finally:
        window.close()
        controller._close_project_store()
