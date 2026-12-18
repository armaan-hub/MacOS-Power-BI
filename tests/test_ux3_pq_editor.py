"""UX3.5: Power Query editor leftovers. A visible default "Close & Apply" QPushButton (UI-031), Query Settings buttons
that have an icon or are text links (UI-014), and the Custom Column placeholder that follows the real column types
(UX2.7). The editor is built the way the controller builds a session (queries with their source types); synthetic data
only; runs offscreen."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton  # noqa: E402

from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.local_table_dialogs import CustomColumnDialog, TransformDataDialog  # noqa: E402
from analytics_studio.transformations import source_column_types  # noqa: E402


def _discard(dialog) -> None:
    dialog.hide()
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


def _session_editor(csv_text: str, name: str = "Sales") -> TransformDataDialog:
    """The editor on a CSV the way the controller opens a new import: one staged query that carries the source types."""
    tmp = tempfile.TemporaryDirectory(prefix="ux35_")
    path = Path(tmp.name) / f"{name}.csv"
    path.write_text(csv_text, encoding="utf-8")
    source = parse_file(str(path))
    types = source_column_types(source)
    query = {
        "id": "q1", "name": name, "display_name": name, "candidate": source, "source_candidate": source,
        "source_column_types": types, "column_types": dict(types), "steps": [],
        "is_new_query": True, "is_new_source": True, "source_record": {},
    }
    dialog = TransformDataDialog(source, [], query_name=name, queries=[query], active_query_id="q1")
    dialog._tmp = tmp  # keep the folder until the dialog goes
    dialog.resize(1200, 760)
    dialog.show()
    QApplication.processEvents()
    return dialog


def _placeholder_of_custom_column_dialog(editor: TransformDataDialog) -> str:
    """Open the Custom Column dialog from the editor (as the ribbon does) and read its example formula."""
    seen: list[str] = []
    original = CustomColumnDialog.exec

    def fake_exec(self) -> int:
        seen.append(self.expression_edit.placeholderText())
        return 0

    CustomColumnDialog.exec = fake_exec  # type: ignore[method-assign]
    try:
        editor._launch_custom_column_dialog()
    finally:
        CustomColumnDialog.exec = original  # type: ignore[method-assign]
    return seen[0]


class TestUX35CloseAndApplyDefault(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.editor = _session_editor("Region,Amount\nNorth,100\nSouth,200\n")

    def tearDown(self) -> None:
        _discard(self.editor)

    def test_close_and_apply_is_a_visible_default_push_button(self) -> None:
        button = self.editor.findChild(QPushButton, "powerQueryCloseApplyButton")
        self.assertIsNotNone(button)
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isDefault())
        self.assertEqual(" ".join(button.text().split()).replace("&&", "&"), "Close & Apply")
        self.assertFalse(button.icon().isNull())
        self.assertIs(button, self.editor.apply_button)
        # the one default is this visible button; the hidden button box keeps no Ok/default button
        defaults = [b for b in self.editor.findChildren(QPushButton) if b.isDefault() and b.isVisible()]
        self.assertEqual(defaults, [button])
        self.assertTrue(all(not b.isDefault() for b in self.editor.buttons.buttons()))
        # it is as tall as the large ribbon buttons beside it
        refresh = self.editor.findChild(QToolButton, "powerQueryRefreshPreviewButton")
        self.assertEqual(button.height(), refresh.height())

    def test_the_default_ring_has_3_to_1_contrast_against_the_ribbon_in_both_palettes(self) -> None:
        """UX4.4 (UI-031): the ring is measured from the offscreen render of the button, not read from a colour constant."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QColor, QPalette

        from analytics_studio.drive.palettes import apply_simulated_palette

        def luminance(colour: QColor) -> float:
            def channel(value: int) -> float:
                v = value / 255
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            return 0.2126 * channel(colour.red()) + 0.7152 * channel(colour.green()) + 0.0722 * channel(colour.blue())

        saved = self.app.palette()
        try:
            for palette in ("light", "dark"):
                apply_simulated_palette(self.app, palette)
                self.app.processEvents()
                button = self.editor.apply_button
                self.assertTrue(button.isDefault())
                ring = button.grab().toImage().pixelColor(button.width() // 2, 0)
                origin = button.mapTo(self.editor, QPoint(0, 0))
                ribbon = self.editor.grab().toImage().pixelColor(origin.x() - 3, origin.y() + 30)
                high, low = sorted((luminance(ring), luminance(ribbon)), reverse=True)
                ratio = (high + 0.05) / (low + 0.05)
                self.assertGreaterEqual(ratio, 3.0, f"{palette}: ring {ring.name()} on ribbon {ribbon.name()} is {ratio:.2f}:1")
        finally:
            self.app.setPalette(saved)

    def test_clicking_it_applies_and_closes(self) -> None:
        button = self.editor.apply_button
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(self.editor.result(), 1)
        self.assertIsNotNone(self.editor.accepted_queries)

    def test_enter_in_the_formula_bar_or_a_rename_box_does_not_close_the_editor(self) -> None:
        fields = [self.editor.query_name_edit, self.editor.formula_bar]
        for field in fields:
            field.setEnabled(True)
            field.setFocus()
            self.app.processEvents()
            QTest.keyClick(field, Qt.Key.Key_Return)
            QTest.keyClick(field, Qt.Key.Key_Enter)
            self.app.processEvents()
            self.assertTrue(self.editor.isVisible(), f"Enter in {field.objectName() or field} closed the editor")
            self.assertEqual(self.editor.result(), 0)

    def test_enter_on_the_tab_bar_or_preview_does_not_close_the_editor(self) -> None:
        for widget in (self.editor.ribbon_tabs.tabBar(), self.editor.preview):
            widget.setFocus()
            QTest.keyClick(widget, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertTrue(self.editor.isVisible())
            self.assertEqual(self.editor.result(), 0)


class TestUX35QuerySettingsButtons(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_every_query_settings_button_has_an_icon_or_is_a_text_link(self) -> None:
        editor = _session_editor("Region,Amount\nNorth,100\n")
        try:
            panel = editor.query_settings_panel
            found = [b for b in panel.findChildren(QToolButton) + panel.findChildren(QPushButton) if b.isVisible()]
            names = {b.objectName() for b in found}
            self.assertIn("powerQuerySettingsCloseButton", names)
            self.assertIn("powerQueryAllPropertiesButton", names)
            for button in found:
                if isinstance(button, QToolButton):
                    self.assertFalse(button.icon().isNull(), f"{button.objectName()} is a tool button without an icon")
                else:  # a flat text link
                    self.assertTrue(button.isFlat() and button.text(), f"{button.objectName()} is not a text link")
            close = editor.settings_close_button
            self.assertEqual(close.text(), "")
            self.assertTrue(close.toolTip())
            link = editor.all_properties_button
            self.assertIsInstance(link, QPushButton)
            self.assertEqual(link.text(), "All Properties")
        finally:
            _discard(editor)


class TestUX35CustomColumnPlaceholder(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_mixed_table_puts_text_clean_on_the_text_column_only(self) -> None:
        editor = _session_editor("Region,Amount\nNorth,100\nSouth,200\n")
        try:
            placeholder = _placeholder_of_custom_column_dialog(editor)
            self.assertIn("Text.Clean([Region])", placeholder)
            self.assertNotIn("Text.Clean([Amount])", placeholder)
            self.assertEqual(set(re.findall(r"Text\.Clean\(\[([^\]]+)\]\)", placeholder)), {"Region"})
        finally:
            _discard(editor)

    def test_numeric_only_table_gets_arithmetic_not_text_clean(self) -> None:
        editor = _session_editor("Units,Amount\n1,100\n2,200\n")
        try:
            placeholder = _placeholder_of_custom_column_dialog(editor)
            self.assertNotIn("Text.Clean", placeholder)
            self.assertIn("[Units] * 2", placeholder)
        finally:
            _discard(editor)

    def test_an_all_text_table_still_gets_text_clean(self) -> None:
        editor = _session_editor("Region,City\nNorth,Dubai\nSouth,Abu Dhabi\n")
        try:
            self.assertIn("Text.Clean([Region])", _placeholder_of_custom_column_dialog(editor))
        finally:
            _discard(editor)


if __name__ == "__main__":
    unittest.main()
