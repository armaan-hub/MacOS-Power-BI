"""UX2.7: layout leftovers from the UX1 audit. One test per item; synthetic data only; runs offscreen."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from studio_drive import DriveError, StudioDriver  # noqa: E402

from journeys import common  # noqa: E402
from journeys.synthetic import write_sales_csv  # noqa: E402


class LoadedAppTest(unittest.TestCase):
    """One real app window at 1280x800 with a synthetic sales table loaded (the driver `resize` command sets the size)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux2_layout_")
        out = Path(cls.tmp.name)
        cls.csv = out / "sales.csv"
        write_sales_csv(cls.csv)
        cls.driver = StudioDriver(palette="light", out=out)
        cls.driver.start()
        cls.driver.resize(1280, 800)
        common.open_csv(cls.driver, cls.csv)
        cls.driver.click("name=navigatorLoadButton")
        cls.driver.wait("idle")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def test_resize_changes_the_window_size(self) -> None:
        window = self.driver.snapshot(json=True)["tree"][0]
        self.assertEqual(window["geometry"][2:], [1280, 800])
        self.driver.resize(1300, 820)
        self.driver.wait("idle")
        self.assertEqual(self.driver.snapshot(json=True)["tree"][0]["geometry"][2:], [1300, 820])
        self.driver.resize(1280, 800)
        self.driver.wait("idle")

    def test_filters_pane_has_no_clipped_text_no_duplicate_combo_and_readable_contrast(self) -> None:
        text = self.driver.snapshot(scope="name=reportFiltersPane")["text"]
        self.assertNotIn("CLIPPED", text, text)
        combos = re.findall(r"ComboBox\w*#(\w+)", text)
        self.assertEqual(len(combos), len(set(combos)), f"a combo is listed twice: {combos}")
        self.assertIn("pageFilterFieldCombo", combos)
        self.assertIn("pageFilterOperatorCombo", combos)
        self.assertIn("pageFilterValueCombo", combos)
        self.assertEqual(text.count("FilterChevron"), len(combos), "every combo has one chevron, no platform up/down pair")
        for fragment in ('"Page filters"', "#pageFilterSecondConditionCheck", '"Add page filter"'):
            ratio = common.contrast_of(text, fragment)
            self.assertIsNotNone(ratio, fragment)
            self.assertGreaterEqual(ratio, 4.5, fragment)
        field = common.line_with(text, "#pageFilterFieldCombo")
        apply = common.line_with(text, "#applyFieldFilterButton")
        top = lambda line: int(re.search(r"@-?\d+,(-?\d+)", line).group(1))  # noqa: E731
        pane = common.line_with(self.driver.snapshot()["text"], "#reportFiltersPane")
        self.assertLess(top(apply) - top(field), 160, "the page-filter card is compact")
        self.assertIsNotNone(pane)


    def test_model_view_buttons_are_small_and_fields_have_type_icons(self) -> None:
        self.driver.click("name=workspaceNavigationButton_Model")
        self.driver.wait("idle")
        try:
            lines = self.driver.snapshot()["text"].splitlines()
            labels: dict[str, set[str]] = {}
            for number, line in enumerate(lines):
                found = re.search(r"#(modelDiagramFieldTypeIcon|modelDataTableFieldIcon)\b", line)
                if found:
                    label = next((re.search(r'QQuickText "([^"]*)"', later).group(1) for later in lines[number + 1:number + 4]
                                  if re.search(r'QQuickText "', later)), "date")
                    labels.setdefault(found.group(1), set()).add(label)
            self.assertEqual(labels.get("modelDiagramFieldTypeIcon"), {"ABC", "123", "date"}, labels)
            self.assertEqual(labels.get("modelDataTableFieldIcon"), {"ABC", "123", "date"}, labels)
            for name in ("modelOpenDataViewButton", "toggleModelDiagramButton", "newDaxMeasureButton"):
                line = common.line_with(self.driver.snapshot()["text"], f"#{name} ")
                size = re.search(r"@-?\d+,-?\d+ (\d+)x(\d+)", line)
                self.assertLessEqual(int(size.group(2)), 28, f"{name} is {size.group(2)} px high")
        finally:
            self.driver.click("name=workspaceNavigationButton_Report")
            self.driver.wait("idle")


class CalendarDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_date_columns_label_only_shows_with_its_summary_and_date_boxes_match(self) -> None:
        from analytics_studio.calendar_table_dialog import CalendarTableDialog

        dialog = CalendarTableDialog([], {})
        dialog.show()
        self.app.processEvents()
        self.addCleanup(lambda: (dialog.hide(), dialog.deleteLater(), self.app.processEvents()))
        label = dialog.form.labelForField(dialog.date_column_summary)
        self.assertEqual(label.text(), "Date columns included")
        self.assertEqual(dialog.range_mode_combo.currentData(), "calendar")
        self.assertFalse(label.isVisible(), "fixed range: the label must not sit above the CALENDAR formula")
        self.assertEqual(dialog.start_date_edit.width(), dialog.end_date_edit.width())
        dialog.range_mode_combo.setCurrentIndex(dialog.range_mode_combo.findData("calendar_auto"))
        self.app.processEvents()
        self.assertTrue(label.isVisible())
        self.assertTrue(dialog.date_column_summary.isVisible())
        dialog.range_mode_combo.setCurrentIndex(dialog.range_mode_combo.findData("calendar"))
        self.app.processEvents()
        self.assertFalse(label.isVisible())


class CustomColumnDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, columns=("Region", "Product", "Amount", "Date")):
        from analytics_studio.local_table_dialogs import CustomColumnDialog

        dialog = CustomColumnDialog(list(columns))
        dialog.show()
        self.app.processEvents()
        self.addCleanup(lambda: (dialog.hide(), dialog.deleteLater(), self.app.processEvents()))
        return dialog

    def _type(self, dialog, text: str, start: str = "", cursor: int | None = None) -> str:
        from PySide6.QtGui import QTextCursor
        from PySide6.QtTest import QTest

        edit = dialog.expression_edit
        edit.setPlainText(start)
        moved = edit.textCursor()
        moved.setPosition(len(start) if cursor is None else cursor)
        edit.setTextCursor(moved)
        edit.setFocus()
        QTest.keyClicks(edit, text)
        self.app.processEvents()
        return edit.toPlainText()

    def test_placeholder_uses_columns_the_table_has(self) -> None:
        import re

        dialog = self._dialog()
        placeholder = dialog.expression_edit.placeholderText()
        self.assertNotIn("Quantity", placeholder)
        names = re.findall(r"\[([^\]]+)\]", placeholder)
        self.assertTrue(names)
        for name in names:
            self.assertIn(name, ["Region", "Product", "Amount", "Date"])
        one = self._dialog(["Only"]).expression_edit.placeholderText()
        self.assertEqual(set(re.findall(r"\[([^\]]+)\]", one)), {"Only"})
        none = self._dialog([]).expression_edit.placeholderText()
        self.assertNotIn("[", none)

    def test_placeholder_puts_text_clean_on_a_text_column_only(self) -> None:
        from analytics_studio.local_table_dialogs import CustomColumnDialog, _formula_placeholder

        types = {"Region": "text", "Amount": "decimal_number", "Date": "date"}
        text = _formula_placeholder(["Amount", "Region", "Date"], types)
        self.assertIn("Text.Clean([Region])", text)
        numeric = _formula_placeholder(["Amount", "Date"], {"Amount": "whole_number", "Date": "date"})
        self.assertNotIn("Text.Clean", numeric)
        self.assertIn("[Amount]", numeric)
        self.assertNotIn("Text.Clean", _formula_placeholder(["Amount"], {"Amount": "decimal_number"}))
        dialog = CustomColumnDialog(["Amount", "Region"], column_types={"Amount": "decimal_number", "Region": "text"})
        self.addCleanup(dialog.deleteLater)
        self.assertIn("Text.Clean([Region])", dialog.expression_edit.placeholderText())

    def test_function_list_shows_whole_rows_and_a_light_scrollbar(self) -> None:
        dialog = self._dialog()
        functions = dialog.function_list
        row = functions.sizeHintForRow(0)
        inner = functions.viewport().height()
        self.assertEqual(inner % row, 0, f"viewport {inner}px is not a whole number of {row}px rows")
        self.assertIn("QScrollBar", functions.styleSheet())

    def test_auto_close_only_before_whitespace_end_of_line_or_a_closer(self) -> None:
        dialog = self._dialog()
        self.assertEqual(self._type(dialog, "(", start="foo", cursor=0), "(foo")        # was "()foo"
        self.assertEqual(self._type(dialog, '"', start="abc"), 'abc"')                  # was 'abc""'
        self.assertEqual(self._type(dialog, '"', start='"abcd"', cursor=3), '"ab"cd"')   # was '"ab""cd"'
        self.assertEqual(self._type(dialog, "("), "()")                                 # end of line still closes
        self.assertEqual(self._type(dialog, "Text.Upper(\""), 'Text.Upper("")')         # inside a closer still closes
        self.assertEqual(self._type(dialog, '[A] = "x'), '[A] = "x"')                   # the journey's own case

    def test_syntax_error_marker_covers_the_word_and_is_tinted(self) -> None:
        dialog = self._dialog()
        self._type(dialog, "")
        dialog.expression_edit.setPlainText("[Region] = foo bar")
        self.app.processEvents()
        dialog._syntax_error = type("E", (), {"position": 11})()
        dialog._mark_syntax_error()
        selection = dialog.expression_edit.extraSelections()[0]
        self.assertEqual(selection.cursor.selectedText(), "foo")
        self.assertGreater(selection.format.background().color().alpha(), 0)


def _item_named(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = _item_named(child, name)
        if found is not None:
            return found
    return None


class TableCardBorderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_cell_borders_span_every_column_to_the_right_edge(self) -> None:
        from PySide6.QtCore import QPointF, QUrl
        from PySide6.QtQuick import QQuickView

        view = QQuickView()
        view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        view.setSource(QUrl.fromLocalFile(str(ROOT / "analytics_studio" / "qml" / "TableCard.qml")))
        root = view.rootObject()
        self.assertIsNotNone(root, [str(e) for e in view.errors()])
        root.setProperty("visualName", "T")
        root.setProperty("tableData", {"columns": ["Region", "Sales"], "total_rows": 3, "rows": [
            {"values": ["A", "10"], "category": "A"}, {"values": ["B", "20"], "category": "B"},
            {"values": ["C", "30"], "category": "C"}]})
        view.resize(420, 270)
        view.show()
        self.addCleanup(view.close)
        for _ in range(5):
            self.app.processEvents()
        row = _item_named(root, "tableRow_T_0")
        self.assertIsNotNone(row)
        strip = next(child for child in row.childItems() if child.metaObject().className() == "QQuickRow")
        right_edge = max(c.x() + c.width() for c in strip.childItems() if c.width() > 0)
        self.assertGreaterEqual(right_edge, row.width() - 1, f"cells end at {right_edge}, the row at {row.width()}")
        # pixels: the horizontal cell border on the row's top edge is drawn out to the right edge too
        image = view.grabWindow()
        top = int(row.mapToScene(QPointF(0, 0)).y())
        far = int(row.width()) - 20
        self.assertNotEqual(image.pixelColor(far, top).rgb(), image.pixelColor(far, top + 10).rgb(),
                            "no cell border at the right of the first data row")
        self.assertEqual(image.pixelColor(far, top).rgb(), image.pixelColor(100, top).rgb())


def _tab_stops(dialog) -> list[str]:
    """objectNames of the visible, tab-focusable widgets in the dialog's focus chain, starting at the first stop."""
    from PySide6.QtCore import Qt

    start = dialog.name_edit
    stops, widget = [], start
    while True:
        if widget.isVisible() and widget.isEnabled() and widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
            stops.append(widget.objectName() or widget.metaObject().className())
        widget = widget.nextInFocusChain()
        if widget is start:
            return stops


class ConditionalColumnTabOrderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self):
        from analytics_studio.conditional_column_dialog import ConditionalColumnDialog

        dialog = ConditionalColumnDialog(["Region", "Product", "Sales"])
        dialog.show()
        self.app.processEvents()
        self.addCleanup(lambda: (dialog.hide(), dialog.deleteLater(), self.app.processEvents()))
        return dialog

    def test_tab_goes_through_the_clause_fields_before_add_clause_else_ok_cancel(self) -> None:
        dialog = self._dialog()
        stops = _tab_stops(dialog)
        row = ["conditionalClauseColumn", "conditionalClauseOperator", "conditionalClauseTestKind",
               "conditionalClauseTestValue", "conditionalClauseOutputKind", "conditionalClauseOutputValue"]
        tail = ["addConditionalClauseButton", "conditionalElseKind", "conditionalElseValue",
                "conditionalColumnOkButton", "conditionalColumnCancelButton"]
        self.assertEqual(stops, ["conditionalColumnNameEdit", *row, *tail])
        dialog.add_clause()
        self.app.processEvents()
        stops = _tab_stops(dialog)
        self.assertEqual(stops, ["conditionalColumnNameEdit", *row, *row, "removeConditionalClauseRow", *tail])
        dialog._remove_clause(dialog.clause_rows[1])
        self.app.processEvents()
        self.assertEqual(_tab_stops(dialog), ["conditionalColumnNameEdit", *row, *tail])

    def test_no_empty_gap_between_the_clause_row_and_add_clause(self) -> None:
        dialog = self._dialog()
        row = dialog.clause_rows[0]
        gap = dialog.add_clause_button.geometry().top() - dialog.rows_scroll.mapTo(dialog, row.geometry().bottomLeft()).y()
        self.assertLess(gap, 24, f"{gap}px of empty space above Add Clause")

    def test_scroll_area_fits_one_to_four_rows_without_a_horizontal_bar(self) -> None:
        self._check_rows_fit(0)

    def test_scroll_area_fits_rows_wider_than_the_dialog_minimum(self) -> None:
        # Real fonts made a row wider than the dialog's 820 px minimum (the journey app did); the dialog must grow.
        self._check_rows_fit(120)

    def _check_rows_fit(self, extra_width: int) -> None:
        from unittest import mock

        from analytics_studio import conditional_column_dialog as module

        original = module.ConditionalClauseRow.__init__

        def wide_row(row, *args, **kwargs):
            original(row, *args, **kwargs)
            row.column_combo.setMinimumWidth(120 + extra_width)

        patcher = mock.patch.object(module.ConditionalClauseRow, "__init__", wide_row)
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = module.ConditionalColumnDialog(["Region", "Product", "Sales"])
        dialog.show()
        self.app.processEvents()
        self.addCleanup(lambda: (dialog.hide(), dialog.deleteLater(), self.app.processEvents()))
        for count in (1, 2, 3, 4):
            while len(dialog.clause_rows) < count:
                dialog.add_clause()
            self.app.processEvents()
            self.assertEqual(len(dialog.clause_rows), count)
            for index, row in enumerate(dialog.clause_rows):
                self.assertGreaterEqual(row.height(), row.sizeHint().height(), f"row {index + 1} of {count} is cut")
                top = row.mapTo(dialog.rows_scroll.viewport(), row.rect().topLeft()).y()
                self.assertGreaterEqual(top, 0, f"row {index + 1} of {count} starts above the view")
                self.assertLessEqual(top + row.height(), dialog.rows_scroll.viewport().height(),
                                     f"row {index + 1} of {count} is cut at the bottom")
            self.assertFalse(dialog.rows_scroll.horizontalScrollBar().isVisible(), f"h-scrollbar with {count} rows")
            self.assertFalse(dialog.rows_scroll.verticalScrollBar().isVisible(), f"v-scrollbar with {count} rows")
            last = dialog.clause_rows[-1]
            gap = dialog.add_clause_button.geometry().top() - dialog.rows_scroll.mapTo(
                dialog, last.geometry().bottomLeft()).y()
            self.assertLess(gap, 24, f"{gap}px of empty space above Add Clause with {count} rows")
        row = ["conditionalClauseColumn", "conditionalClauseOperator", "conditionalClauseTestKind",
               "conditionalClauseTestValue", "conditionalClauseOutputKind", "conditionalClauseOutputValue"]
        tail = ["addConditionalClauseButton", "conditionalElseKind", "conditionalElseValue",
                "conditionalColumnOkButton", "conditionalColumnCancelButton"]
        self.assertEqual(_tab_stops(dialog), ["conditionalColumnNameEdit", *row, *row, "removeConditionalClauseRow",
                                              *row, "removeConditionalClauseRow", *row, "removeConditionalClauseRow",
                                              *tail])


if __name__ == "__main__":
    unittest.main()
