"""UX2.5: ribbon and chrome polish (synthetic data, offscreen).

Main window (real QML app through the drive tool): the Get data label is one line inside its row, its tooltip opens
below the button (inside the window), one File entry for the user (the ribbon File tab; the menu bar has none), the three
pane headers share one size token. Power Query editor: "Close && Apply" renders "Close & Apply", every tab (Tools and
Help too) has width and shows its page, nine commands have distinct icons, the File button has an icon, the column
profile header is tall enough for its three text lines plus the bars, and the renamed labels.
"""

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
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QFontMetrics, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from studio_drive import DriveError, StudioDriver  # noqa: E402

QML = ROOT / "analytics_studio" / "qml"


def _walk(node: dict):
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


class MainWindowPolishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux2_5_main_")
        cls.driver = StudioDriver(palette="light", out=Path(cls.tmp.name))
        cls.driver.start()
        cls.tree = cls.driver.snapshot(json=True)["tree"]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def nodes(self):
        return [node for root in self.tree for node in _walk(root)]

    def test_get_data_label_is_one_line_inside_its_row(self) -> None:
        label = next(n for n in self.nodes() if n.get("objectName") == "ribbonGetDataLabel")
        menu = next(n for n in self.nodes() if n.get("objectName") == "ribbonCommandMenu_data.openPicker")
        self.assertEqual(label["text"], "Get data")
        font_height = 9 * 1.5  # a 9 px label: one line is at most about 14 px, two lines are about 22 px
        self.assertLessEqual(label["geometry"][3], font_height, f"label is more than one line: {label['geometry']}")
        self.assertLessEqual(label["geometry"][3], menu["geometry"][3], "label taller than its row")
        source = (QML / "RibbonCommand.qml").read_text(encoding="utf-8")
        self.assertIn("maximumLineCount: 1", source)
        self.assertNotIn('text: "Get\\ndata"', source)

    def test_tooltip_opens_below_the_button_inside_the_window(self) -> None:
        source = (QML / "RibbonCommand.qml").read_text(encoding="utf-8")
        self.assertRegex(source, r"ToolTip \{[^}]*y: root\.height \+ 2")
        window = self.tree[0]["geometry"]
        button = next(n for n in self.nodes() if n.get("objectName") == "ribbonCommandPrimary_data.openPicker")
        tooltip_top = button["geometry"][1] + 68 + 2
        three_lines = 3 * 18 + 12
        self.assertGreaterEqual(tooltip_top, 0)
        self.assertLessEqual(tooltip_top + three_lines, window[3])

    def test_exactly_one_file_entry(self) -> None:
        file_entries = [n for n in self.nodes()
                        if n.get("visible") is not False and n.get("text") == "File"
                        and "MenuBar" in str(n.get("class")) + str(n.get("objectName"))]
        self.assertEqual(file_entries, [])
        tabs = [n for n in self.nodes() if n.get("objectName") == "ribbonTab_File"]
        self.assertEqual(len(tabs), 1)
        main = (QML / "Main.qml").read_text(encoding="utf-8")
        self.assertNotRegex(main, r'menuBar: MenuBar \{\s*Menu \{\s*title: "File"')
        self.assertEqual(len(re.findall(r'title: "File"', main)), 0)
        self.driver.click("name=ribbonTab_File")
        for locator in ("ribbonCommand_project.new", "ribbonCommand_project.open", "ribbonCommand_project.save",
                        "ribbonCommand_project.saveAs", "ribbonCommand_data.importFile", "ribbonCommand_app.quit"):
            self.driver.snapshot(scope=f"name={locator}")
        self.driver.click("name=ribbonTab_Home")

    def test_pane_headers_share_one_size_token(self) -> None:
        main = (QML / "Main.qml").read_text(encoding="utf-8")
        for title in ("Filters", "Visualizations", "Data"):
            self.assertRegex(
                main, rf'text: "{title}"; color: "#[0-9a-fA-F]{{6}}"; font\.pixelSize: ThemeTokens\.paneHeaderSize;'
            )
        tokens = (QML / "ThemeTokens.qml").read_text(encoding="utf-8")
        self.assertRegex(tokens, r"readonly property int paneHeaderSize: \d+")


def _source() -> ImportCandidate:
    return ImportCandidate(
        "inline",
        ["Region", "Amount", "Day"],
        [
            {"Region": "East", "Amount": "10", "Day": "2026-01-01"},
            {"Region": "West", "Amount": "20", "Day": "2026-01-02"},
            {"Region": "East", "Amount": "30", "Day": "2026-01-03"},
        ],
        {},
        [],
    )


def _flat(text: str) -> str:
    return " ".join(text.split())


class PowerQueryPolishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["ux2 ribbon polish"])

    def setUp(self) -> None:
        self._strict = local_table_dialogs.STRICT_RIBBON_ICONS
        local_table_dialogs.STRICT_RIBBON_ICONS = True
        self.dialog = TransformDataDialog(_source(), query_name="Sales")
        self.addCleanup(self.dialog.deleteLater)
        self.dialog.resize(1280, 800)
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        local_table_dialogs.STRICT_RIBBON_ICONS = self._strict

    def buttons(self) -> list[tuple[str, QToolButton]]:
        found = []
        for index in range(self.dialog.ribbon_tabs.count()):
            tab = self.dialog.ribbon_tabs.tabText(index)
            for button in self.dialog.ribbon_tabs.widget(index).findChildren(QToolButton):
                found.append((tab, button))
        return found

    def button(self, label: str, tab: str | None = None) -> QToolButton:
        for tab_name, button in self.buttons():
            if _flat(button.text()) == label and tab in (None, tab_name):
                return button
        self.fail(f"no ribbon button {label!r}")

    # --- item 3
    def test_close_and_apply_is_drawn_with_the_ampersand(self) -> None:
        button = self.dialog.findChild(QToolButton, "powerQueryCloseApplyButton")
        self.assertEqual(_flat(button.text()), "Close && Apply")
        # Qt turns "&&" into one "&" and keeps no mnemonic: the drawn text has the ampersand and the word Apply.
        for action in button.menu().actions():
            self.assertNotRegex(action.text(), r"(?<!&)&(?!&)", action.text())
        self.assertEqual([a.text() for a in button.menu().actions()][0], "Close && Apply")
        for _tab, other in self.buttons():
            self.assertNotRegex(other.text(), r"(?<!&)&(?!&)", other.text())

    # --- item 4
    def test_every_tab_has_width_and_shows_its_page(self) -> None:
        tabs = self.dialog.ribbon_tabs
        bar = tabs.tabBar()
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["Home", "Transform", "Add Column", "View", "Tools", "Help"])
        for index in range(tabs.count()):
            with self.subTest(tab=tabs.tabText(index)):
                self.assertTrue(bar.isTabVisible(index))
                rect = bar.tabRect(index)
                self.assertGreater(rect.width(), 0)
                QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center())
                self.app.processEvents()
                self.assertEqual(tabs.currentIndex(), index)
                self.assertTrue(tabs.currentWidget().isVisible())
        tabs.setCurrentIndex(tabs.indexOf(tabs.widget(4)))
        self.app.processEvents()
        names = [_flat(b.text()) for b in tabs.currentWidget().findChildren(QToolButton)]
        self.assertIn("Move Step Up", names)
        tabs.setCurrentIndex(5)
        self.app.processEvents()
        names = [_flat(b.text()) for b in tabs.currentWidget().findChildren(QToolButton)]
        self.assertIn("Feature Guide", names)

    # --- item 5
    def test_nine_commands_have_distinct_icons(self) -> None:
        labels = ["Fill Down", "Fill Up", "Count Rows", "Sort Rows", "Sort by Columns", "Move Step Up",
                  "Move Step Down", "Column Quality", "Column Profile"]
        keys: dict[str, bytes] = {}
        for label in labels:
            button = self.button(label)
            icon = button.icon()
            self.assertFalse(icon.isNull(), label)
            image = icon.pixmap(QSize(32, 32)).toImage().convertToFormat(QImage.Format.Format_ARGB32)
            keys[label] = bytes(image.constBits())
        self.assertEqual(len(set(keys.values())), len(labels), "two commands share one icon")

    def test_file_button_has_an_icon(self) -> None:
        button = self.dialog.file_button
        self.assertFalse(button.icon().isNull())
        self.assertGreaterEqual(button.width(), button.sizeHint().width())

    # --- item 6
    def test_profile_header_fits_three_text_lines_and_the_bars(self) -> None:
        header = self.dialog.preview_header
        metrics = QFontMetrics(header.font())
        line = header._QUALITY_LINE_HEIGHT
        self.assertLessEqual(metrics.height(), line, "a text line is taller than its row")
        self.assertGreaterEqual(header._QUALITY_VALUE_WIDTH, metrics.horizontalAdvance("100%") + 4)
        text_end = header._HEADER_ROW_HEIGHT + header._QUALITY_TOP_GAP + 3 * line
        self.assertGreaterEqual(header._QUALITY_BLOCK_END, text_end)
        bars_top = header._QUALITY_BLOCK_END + 8
        self.assertGreaterEqual(bars_top, text_end)
        distinct_line_end = bars_top + header._BARS_HEIGHT + 3 + metrics.height()
        self.assertGreaterEqual(header.height(), distinct_line_end)
        header.set_quality_visible(True)
        header.set_distribution_visible(False)
        self.assertGreaterEqual(header.height(), text_end)
        header.set_distribution_visible(True)
        self.assertGreaterEqual(header.height(), distinct_line_end)

    # --- item 7
    def test_ribbon_labels_use_power_bi_wording(self) -> None:
        names = {_flat(b.text()) for _tab, b in self.buttons()}
        for wanted in ("Using Locale", "Move", "Text Before/After Delimiter", "Text Between Delimiters"):
            self.assertIn(wanted, names)
        for gone in ("Type w/ Locale", "Reorder", "Move Columns", "Capitalize", "Extract Delim.", "Between Delims"):
            self.assertNotIn(gone, names)
        # The Transform tab's Text Column group shows the full Power BI wording, unclipped.
        transform = {_flat(b.text()) for tab, b in self.buttons() if tab == "Transform"}
        self.assertIn("Capitalize Each Word", transform)
        self.assertIn("Text Before/After Delimiter", transform)
        self.assertIn("Text Between Delimiters", transform)
        self.assertIn("Move", transform)
        for tab, button in self.buttons():
            if tab == "Transform" and button.isVisible():
                hint = button.sizeHint().width()
                self.assertGreaterEqual(button.width(), hint, _flat(button.text()))
        self.assertIn("Uppercase", transform)
        for _tab, button in self.buttons():
            self.assertTrue(button.objectName(), "object names are kept")
        self.assertIn("reorder_columns", self.dialog.ribbon_command_buttons)
        self.assertIn("proper_case_text", self.dialog.ribbon_command_buttons)
        self.assertIn("convert_type_using_locale", self.dialog.ribbon_command_buttons)
        self.assertIn("extract_text_by_delimiter", self.dialog.ribbon_command_buttons)


if __name__ == "__main__":
    unittest.main()
