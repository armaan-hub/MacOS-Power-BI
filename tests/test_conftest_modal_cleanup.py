"""An edited Advanced Editor left open by a test must not hang the teardown that closes leftover modal windows.

The test below leaves the editor open with unapplied edits and returns. The autouse fixture in tests/conftest.py
then runs after it; if that fixture closed the window, closeEvent would open the "Discard changes?" box and the
teardown would wait for ever. The test passes only when the run gets past its teardown.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from analytics_studio.power_query_m import PowerQueryMEditorDialog
from tests.test_advanced_editor import make_source


# Kept alive on purpose: a local would be destroyed when the test returns, and then nothing would be left open.
_LEFT_OPEN: list[PowerQueryMEditorDialog] = []


def test_an_edited_editor_left_open_does_not_hang_the_teardown() -> None:
    app = QApplication.instance() or QApplication(["modal cleanup tests"])
    dialog = PowerQueryMEditorDialog(make_source(), [], "Sheet_1", initial_script=None)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)  # as exec() shows it in the app
    _LEFT_OPEN.append(dialog)
    dialog.show()
    dialog.editor.setPlainText(dialog.editor.toPlainText() + "\n// left open, edited")
    app.processEvents()
    assert dialog.is_edited()
    assert dialog.isVisible()
    assert QApplication.activeModalWidget() is dialog
