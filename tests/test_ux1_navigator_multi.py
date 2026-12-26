"""UX1.9: Navigator "Select multiple items" shows tick boxes, loads and transforms every ticked sheet (Power BI behaviour).

Every tick here is a real mouse click on the tick box, as the user makes it.
"""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QStyle, QStyleOptionViewItem, QTreeWidgetItem

from analytics_studio.app_theme import apply_app_theme
from analytics_studio.controller import StudioController
from analytics_studio.drive.palettes import apply_simulated_palette
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.file_import import parse_file
from tests.hide_windows import restore_style_sheet  # noqa: F401  (autouse)

SHEETS = {"Sales": 2, "Regions": 2, "Third": 1}


def _contrast(c1, c2) -> float:
    def lum(colour) -> float:
        def chan(v: int) -> float:
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        return 0.2126 * chan(colour.red()) + 0.7152 * chan(colour.green()) + 0.0722 * chan(colour.blue())

    hi, lo = sorted((lum(c1), lum(c2)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class NavigatorMultiSelectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def setUp(self) -> None:
        apply_app_theme(self.app)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.path = self.root / "multi-sheet.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sales"
        ws.append(["Name", "Amount"])
        ws.append(["n0", 0])
        ws.append(["n1", 1])
        ws = wb.create_sheet("Regions")
        ws.append(["Region"])
        ws.append(["r0"])
        ws.append(["r1"])
        ws = wb.create_sheet("Third")
        ws.append(["ColA"])
        ws.append(["Val1"])
        wb.save(self.path)

    def tearDown(self) -> None:
        apply_app_theme(self.app)
        self.temp_dir.cleanup()

    def wait_for_preview(self, dialog: FileImportPreviewDialog) -> None:
        deadline = time.monotonic() + 15
        while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        for _ in range(5):
            self.app.processEvents()
        self.assertTrue(dialog.import_button.isEnabled())

    def _item(self, dialog: FileImportPreviewDialog, name: str) -> QTreeWidgetItem:
        root = dialog.navigator_tree.topLevelItem(0)
        return next(root.child(i) for i in range(root.childCount()) if root.child(i).text(0) == name)

    def _row_rect(self, dialog: FileImportPreviewDialog, name: str):
        tree = dialog.navigator_tree
        item = self._item(dialog, name)
        tree.scrollToItem(item)
        self.app.processEvents()
        return tree.visualItemRect(item)

    def _indicator_rect(self, dialog: FileImportPreviewDialog, name: str):
        tree = dialog.navigator_tree
        option = QStyleOptionViewItem()
        option.rect = self._row_rect(dialog, name)
        option.features = QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        return tree.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree)

    def click_tick_box(self, dialog: FileImportPreviewDialog, name: str) -> None:
        QTest.mouseClick(
            dialog.navigator_tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            self._indicator_rect(dialog, name).center(),
        )
        for _ in range(3):
            self.app.processEvents()

    def click_sheet_name(self, dialog: FileImportPreviewDialog, name: str) -> None:
        QTest.mouseClick(
            dialog.navigator_tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            self._row_rect(dialog, name).center(),
        )
        self.app.processEvents()

    def checked_names(self, dialog: FileImportPreviewDialog) -> set[str]:
        root = dialog.navigator_tree.topLevelItem(0)
        return {
            root.child(i).text(0)
            for i in range(root.childCount())
            if root.child(i).checkState(0) == Qt.CheckState.Checked
        }

    def test_three_ticked_by_mouse_load_three_tables_with_row_counts(self) -> None:
        controller = StudioController()

        def tick_and_load(dialog: FileImportPreviewDialog) -> int:
            dialog.show()
            self.wait_for_preview(dialog)
            dialog.navigator_select_multiple.setChecked(True)
            for name in SHEETS:
                self.click_tick_box(dialog, name)
            self.assertEqual(self.checked_names(dialog), set(SHEETS))
            dialog.import_button.click()
            return QDialog.DialogCode.Accepted

        with patch.object(FileImportPreviewDialog, "exec", new=tick_and_load):
            self.assertTrue(controller.import_excel_path(self.path))

        tables = {table["name"]: table for table in controller._project["model"]["tables"]}
        self.assertEqual(set(tables), set(SHEETS))
        for name, rows in SHEETS.items():
            source = next(s for s in controller._project["data_sources"] if s["id"] == tables[name]["source_id"])
            self.assertEqual(source["parser_options"]["sheet_name"], name)
            self.assertEqual(parse_file(self.path, options={"sheet_name": name}).row_count, rows, name)

    def test_ticks_survive_other_sheet_click_search_and_show_selected_only(self) -> None:
        dialog = FileImportPreviewDialog(self.path, replacing=False)
        dialog.show()
        self.wait_for_preview(dialog)
        dialog.navigator_select_multiple.setChecked(True)
        self.click_tick_box(dialog, "Regions")
        self.click_tick_box(dialog, "Third")
        self.assertEqual(self.checked_names(dialog), {"Regions", "Third"})

        self.click_sheet_name(dialog, "Sales")
        self.wait_for_preview(dialog)
        self.assertEqual(self.checked_names(dialog), {"Regions", "Third"})

        dialog.navigator_search.setText("Reg")
        self.app.processEvents()
        dialog.navigator_search.setText("")
        self.app.processEvents()
        self.assertEqual(self.checked_names(dialog), {"Regions", "Third"})

        dialog._action_show_selected.setChecked(True)
        self.app.processEvents()
        visible = {name for name in SHEETS if not self._item(dialog, name).isHidden()}
        self.assertEqual(visible, {"Regions", "Third"})
        self.assertEqual(self.checked_names(dialog), {"Regions", "Third"})
        dialog.reject()

    def test_tick_box_contrast_at_least_3_to_1_in_both_palettes(self) -> None:
        for palette in ("dark", "light"):
            with self.subTest(palette=palette):
                apply_app_theme(self.app)
                apply_simulated_palette(self.app, palette)
                apply_app_theme(self.app)
                dialog = FileImportPreviewDialog(self.path, replacing=False)
                dialog.show()
                self.wait_for_preview(dialog)
                dialog.navigator_select_multiple.setChecked(True)
                self.app.processEvents()
                image = dialog.navigator_tree.viewport().grab().toImage()
                rect = self._indicator_rect(dialog, "Regions")
                y = rect.center().y()
                edge = image.pixelColor(rect.left(), y)
                background = image.pixelColor(rect.left() - 2, y)
                self.assertGreaterEqual(
                    _contrast(edge, background), 3.0,
                    f"{palette}: tick box edge {edge.name()} on row {background.name()}",
                )
                dialog.reject()

    def test_transform_with_two_ticked_sheets_opens_both_queries(self) -> None:
        controller = StudioController()
        seen: dict[str, object] = {}

        def tick_two_and_transform(dialog: FileImportPreviewDialog) -> int:
            dialog.show()
            self.wait_for_preview(dialog)
            dialog.navigator_select_multiple.setChecked(True)
            self.click_tick_box(dialog, "Sales")
            self.click_tick_box(dialog, "Third")
            self.assertTrue(dialog.transform_button.isEnabled())
            dialog.transform_button.click()
            deadline = time.monotonic() + 15
            while dialog.selected_action != "transform" and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.assertEqual(dialog.selected_action, "transform")
            return QDialog.DialogCode.Accepted

        def record_editor(editor: TransformDataDialog) -> int:
            seen["names"] = sorted(state["name"] for state in editor._query_states.values())
            return QDialog.DialogCode.Rejected

        with (
            patch.object(FileImportPreviewDialog, "exec", new=tick_two_and_transform),
            patch.object(TransformDataDialog, "exec", new=record_editor),
        ):
            controller._import_file_path(self.path, expected_kind="excel")

        self.assertEqual(seen.get("names"), ["Sales", "Third"])

    def test_transform_with_two_ticked_sheets_accepted_commits_both_tables(self) -> None:
        controller = StudioController()

        def tick_two_and_transform(dialog: FileImportPreviewDialog) -> int:
            dialog.show()
            self.wait_for_preview(dialog)
            dialog.navigator_select_multiple.setChecked(True)
            self.click_tick_box(dialog, "Sales")
            self.click_tick_box(dialog, "Third")
            dialog.transform_button.click()
            deadline = time.monotonic() + 15
            while dialog.selected_action != "transform" and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            return QDialog.DialogCode.Accepted

        def accept_editor(editor: TransformDataDialog) -> int:
            editor._accept_candidate()
            return QDialog.DialogCode.Accepted if editor.accepted_queries is not None else QDialog.DialogCode.Rejected

        with (
            patch.object(FileImportPreviewDialog, "exec", new=tick_two_and_transform),
            patch.object(TransformDataDialog, "exec", new=accept_editor),
        ):
            self.assertTrue(controller._import_file_path(self.path, expected_kind="excel"))

        self.assertEqual(
            sorted(table["name"] for table in controller._project["model"]["tables"]),
            ["Sales", "Third"],
        )

    def test_clearing_select_multiple_returns_to_single_selection_without_stale_ticks(self) -> None:
        dialog = FileImportPreviewDialog(self.path, replacing=False)
        dialog.show()
        self.wait_for_preview(dialog)
        self.click_sheet_name(dialog, "Regions")
        self.wait_for_preview(dialog)
        dialog.navigator_select_multiple.setChecked(True)
        self.click_tick_box(dialog, "Sales")
        self.click_tick_box(dialog, "Third")
        self.assertEqual(self.checked_names(dialog), {"Sales", "Third"})

        dialog.navigator_select_multiple.setChecked(False)
        self.app.processEvents()
        self.assertEqual(dialog.checked_sheets, [dialog.sheet_combo.currentText()])
        self.assertTrue(dialog.transform_button.isEnabled())

        dialog.navigator_select_multiple.setChecked(True)
        self.app.processEvents()
        self.assertEqual(self.checked_names(dialog), set())
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
