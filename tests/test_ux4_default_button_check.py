"""UX4.4 (UI-031): the see tool's default-button check counts the dialog's default QPushButton also when it sits on a ribbon
tab that is not shown. Rule: Power BI keeps Close & Apply on the Home tab only (from docs, not measured: Microsoft
"The Power Query editor" ribbon page). A dialog with no default anywhere is still flagged. Synthetic data; offscreen."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout  # noqa: E402

import ui_screenshots  # noqa: E402
from test_ux3_pq_editor import _discard, _session_editor  # noqa: E402


def _checks(widget) -> dict:
    QApplication.processEvents()
    return ui_screenshots.analyse(widget, widget.grab().toImage())


class DefaultButtonCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_editor_passes_on_every_ribbon_tab(self) -> None:
        editor = _session_editor("Region,Amount\nNorth,100\nSouth,200\n")
        try:
            tabs = editor.ribbon_tabs
            self.assertGreaterEqual(tabs.count(), 6)
            for index in range(tabs.count()):
                tabs.setCurrentIndex(index)
                checks = _checks(editor)
                name = tabs.tabText(index)
                self.assertEqual(ui_screenshots._count_defects(checks)["no_default_button"], 0, name)
                if name != "Home":
                    self.assertEqual(checks["default_button"]["is_default"], [], name)
                    self.assertEqual(len(checks["default_button"]["ribbon_page_default"]), 1, name)
        finally:
            _discard(editor)

    def test_dialog_with_no_default_anywhere_is_still_flagged(self) -> None:
        dialog = QDialog()
        layout = QVBoxLayout(dialog)
        for label in ("One", "Two"):
            button = QPushButton(label)
            button.setAutoDefault(False)
            layout.addWidget(button)
        dialog.show()
        try:
            checks = _checks(dialog)
            self.assertFalse(ui_screenshots.dialog_has_default(checks))
            self.assertEqual(ui_screenshots._count_defects(checks)["no_default_button"], 1)
        finally:
            _discard(dialog)

    def test_a_hidden_default_outside_the_ribbon_does_not_count(self) -> None:
        dialog = QDialog()
        layout = QVBoxLayout(dialog)
        shown = QPushButton("Shown")
        shown.setAutoDefault(False)
        hidden = QPushButton("Hidden")
        hidden.setDefault(True)
        layout.addWidget(shown)
        layout.addWidget(hidden)
        dialog.show()
        hidden.setVisible(False)
        try:
            self.assertEqual(ui_screenshots._count_defects(_checks(dialog))["no_default_button"], 1)
        finally:
            _discard(dialog)


if __name__ == "__main__":
    unittest.main()
