"""UX2.6: every disabled control says why (UI-026 ribbon, UI-027 dialogs, UI-028 Model view, UI-029 Get Data, UI-031 default
button). For each control: disabled -> a non-empty, true reason; do what it says -> enabled and the reason is empty.
Synthetic data only; runs offscreen."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402

from analytics_studio.calculated_column_dialog import CalculatedColumnDialog  # noqa: E402
from analytics_studio.date_table_dialog import DateTableDialog  # noqa: E402
from analytics_studio.file_import import ImportCandidate  # noqa: E402
from analytics_studio.folder_import_dialog import FolderImportDialog  # noqa: E402
from analytics_studio.local_table_dialogs import (  # noqa: E402
    AppendQueriesDialog,
    SplitColumnByDelimiterDialog,
    TransformDataDialog,
    _PowerQueryConditionDialog,
)
from analytics_studio.measure_dialog import MeasureDialog  # noqa: E402
from analytics_studio.odata_dialog import ODataFeedImportDialog  # noqa: E402
from analytics_studio.sql_server_dialog import SQLServerImportDialog  # noqa: E402
from analytics_studio.web_import_dialog import WebImportDialog  # noqa: E402

from studio_drive import DriveError, StudioDriver  # noqa: E402


def _discard(dialog: QDialog) -> None:
    dialog.hide()
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


def _walk(node: dict):
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


def _tables() -> tuple[list[dict], dict[str, ImportCandidate]]:
    sales = ImportCandidate("inline", ["Region", "Amount"], [
        {"Region": "North", "Amount": "100"}, {"Region": "South", "Amount": "200"}], {}, [])
    targets = ImportCandidate("inline", ["Region", "Target"], [
        {"Region": "North", "Target": "500"}, {"Region": "South", "Target": "400"}], {}, [])
    tables = [
        {"id": "sales", "sourceId": "sales", "name": "Sales", "displayName": "Sales", "kind": "inline", "loaded": True,
         "loadEnabled": True, "headers": ["Region", "Amount"], "columnTypes": {"Region": "text", "Amount": "whole_number"},
         "calculatedColumns": [], "queryOperation": ""},
        {"id": "targets", "sourceId": "targets", "name": "Targets", "displayName": "Targets", "kind": "inline",
         "loaded": True, "loadEnabled": True, "headers": ["Region", "Target"],
         "columnTypes": {"Region": "text", "Target": "whole_number"}, "calculatedColumns": [], "queryOperation": ""},
    ]
    return tables, {"sales": sales, "targets": targets}


class DialogReasonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self.app.processEvents()

    def assertBlocked(self, button, label=None, *, contains: str = "") -> str:
        self.assertFalse(button.isEnabled(), button.text())
        reason = button.toolTip()
        self.assertTrue(reason.strip(), f"{button.text()!r} is disabled with no tooltip")
        if contains:
            self.assertIn(contains.lower(), reason.lower())
        if label is not None:
            self.assertEqual(label.text(), reason)
            self.assertFalse(label.isHidden())
        return reason

    def assertAllowed(self, button, label=None) -> None:
        self.assertTrue(button.isEnabled(), f"{button.text()!r} still disabled: {button.toolTip()!r}")
        self.assertEqual(button.toolTip(), "")
        if label is not None:
            self.assertEqual(label.text(), "")
            self.assertTrue(label.isHidden())

    def test_condition_ok(self) -> None:
        dialog = _PowerQueryConditionDialog("Region", "Equals", 1)
        self.assertBlocked(dialog.ok_button, dialog.ok_reason_label, contains="enter a value")
        dialog.edits[0].setText("North")
        self.assertAllowed(dialog.ok_button, dialog.ok_reason_label)
        numeric = _PowerQueryConditionDialog("Amount", "Greater than", 2, numeric=True)
        numeric.edits[0].setText("10")
        self.assertBlocked(numeric.ok_button, numeric.ok_reason_label, contains="'To'")
        numeric.edits[1].setText("abc")
        self.assertBlocked(numeric.ok_button, numeric.ok_reason_label, contains="must be a number")
        numeric.edits[1].setText("20")
        self.assertAllowed(numeric.ok_button, numeric.ok_reason_label)
        _discard(dialog)
        _discard(numeric)

    def test_split_column_ok(self) -> None:
        dialog = SplitColumnByDelimiterDialog("Region")
        dialog.show()
        custom = dialog.splitDelimiterCombo.findData("--custom--")
        dialog.splitDelimiterCombo.setCurrentIndex(custom)
        dialog.splitCustomDelimiterEdit.setText("")
        self.assertBlocked(dialog.ok_button, dialog.ok_reason_label, contains="delimiter")
        dialog.splitCustomDelimiterEdit.setText("|")
        self.assertAllowed(dialog.ok_button, dialog.ok_reason_label)
        _discard(dialog)

    def test_append_create_query(self) -> None:
        tables, candidates = _tables()
        dialog = AppendQueriesDialog(tables, candidates)
        dialog.show()
        dialog.first_combo.setCurrentIndex(0)
        dialog.second_combo.setCurrentIndex(0)
        self.assertBlocked(dialog.create_button, contains="two different")
        self.assertEqual(dialog.error_label.text(), dialog.create_button.toolTip())
        dialog.query_name_edit.setText("")
        self.assertBlocked(dialog.create_button, contains="name")
        dialog.query_name_edit.setText("Both")
        dialog.second_combo.setCurrentIndex(1)
        self.assertBlocked(dialog.create_button, contains="column")  # Sales and Targets have different columns
        merged = ImportCandidate("inline", ["Region", "Amount"], [{"Region": "East", "Amount": "5"}], {}, [])
        dialog._candidates["targets"] = merged
        dialog.second_combo.setCurrentIndex(0)
        dialog.second_combo.setCurrentIndex(1)
        self.assertAllowed(dialog.create_button)
        _discard(dialog)

    def test_calculated_column_save_and_delete(self) -> None:
        definitions = [{"name": "Double", "expression": "[Amount] * 2"}]
        dialog = CalculatedColumnDialog(definitions)
        dialog.show()
        self.assertBlocked(dialog.save_button)
        self.assertBlocked(dialog.delete_button, contains="existing calculated column")
        dialog.name_edit.setText("Triple")
        dialog.expression_edit.setPlainText("[Amount] * 3")
        self.assertAllowed(dialog.save_button)
        dialog.saved_combo.setCurrentIndex(1)
        self.assertAllowed(dialog.delete_button)
        dialog.saved_combo.setCurrentIndex(0)
        self.assertBlocked(dialog.delete_button, contains="existing calculated column")
        _discard(dialog)

    def test_date_table_mark_and_clear(self) -> None:
        days = [{"Day": f"2024-01-0{n}"} for n in range(1, 6)]
        candidate = ImportCandidate("inline", ["Day"], days, {}, [])
        tables = [{"id": "cal", "sourceId": "cal", "name": "Cal", "displayName": "Cal", "kind": "inline", "loaded": True,
                   "loadEnabled": True, "headers": ["Day"], "columnTypes": {"Day": "text"}, "calculatedColumns": []}]
        dialog = DateTableDialog(tables, {"cal": candidate})
        dialog.show()
        self.assertBlocked(dialog.mark_button, contains="date")
        self.assertBlocked(dialog.clear_button, contains="not marked")
        tables[0]["columnTypes"] = {"Day": "date"}
        fixed = DateTableDialog(tables, {"cal": candidate})
        fixed.show()
        self.assertAllowed(fixed.mark_button)
        self.assertBlocked(fixed.clear_button, contains="not marked")
        gap = ImportCandidate("inline", ["Day"], [{"Day": "2024-01-01"}, {"Day": "2024-01-05"}], {}, [])
        broken = DateTableDialog(tables, {"cal": gap})
        broken.show()
        self.assertBlocked(broken.mark_button)
        marked = [dict(tables[0], dateColumn="Day")]
        again = DateTableDialog(marked, {"cal": candidate})
        again.show()
        self.assertAllowed(again.clear_button)
        for item in (dialog, fixed, broken, again):
            _discard(item)

    def test_folder_load_and_transform(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ux26_folder_") as tmp:
            Path(tmp, "a.csv").write_text("Region,Amount\nNorth,1\nSouth,2\n", encoding="utf-8")
            Path(tmp, "b.csv").write_text("Region,Amount\nEast,3\n", encoding="utf-8")
            dialog = FolderImportDialog(Path(tmp), replacing=False)
            dialog.show()
            self.app.processEvents()
            self.assertBlocked(dialog.import_button, dialog.action_reason_label, contains="Preview combined data")
            self.assertBlocked(dialog.transform_button, contains="Preview combined data")
            self.assertTrue(dialog.action_reason_label.wordWrap())
            end = QTest  # noqa: F841  (keeps the import used when the wait below is skipped)
            import time
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not dialog._files:
                self.app.processEvents()
                time.sleep(0.02)
            self.assertTrue(dialog._files, "folder scan found no files")
            dialog.preview_button.click()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and dialog._candidate is None:
                self.app.processEvents()
                time.sleep(0.02)
            self.assertIsNotNone(dialog._candidate, "preview did not finish")
            self.assertAllowed(dialog.import_button, dialog.action_reason_label)
            self.assertAllowed(dialog.transform_button)
            _discard(dialog)

    def _network_dialog(self, dialog, words: str) -> None:
        dialog.show()
        self.assertBlocked(dialog.import_button, dialog.action_reason_label, contains=words)
        self.assertBlocked(dialog.transform_button, contains=words)
        # What the reason asks for ends in a previewed candidate; the dialogs call this hook when the preview arrives.
        dialog._set_action_buttons_enabled(True)
        self.assertAllowed(dialog.import_button, dialog.action_reason_label)
        self.assertAllowed(dialog.transform_button)
        dialog._busy = True
        dialog._set_action_buttons_enabled(False)
        self.assertBlocked(dialog.import_button, dialog.action_reason_label, contains="wait")
        _discard(dialog)

    def test_odata_load_and_transform(self) -> None:
        self._network_dialog(ODataFeedImportDialog(), "Connect")

    def test_sql_server_load_and_transform(self) -> None:
        self._network_dialog(SQLServerImportDialog(), "Connect")

    def test_web_load_and_transform(self) -> None:
        self._network_dialog(WebImportDialog(), "Connect")

    def test_measure_create(self) -> None:
        dialog = MeasureDialog(["Amount"], [])
        dialog.show()
        self.assertBlocked(dialog.save_button)
        self.assertEqual(dialog.error_label.text(), dialog.save_button.toolTip())
        dialog.name_edit.setText("Total")
        dialog.expression_edit.setPlainText("SUM([Amount])")
        self.assertAllowed(dialog.save_button)
        _discard(dialog)

    def test_no_disabled_dialog_button_is_unexplained(self) -> None:
        tables, candidates = _tables()
        dialogs = [
            _PowerQueryConditionDialog("Region", "Equals", 1), SplitColumnByDelimiterDialog("Region"),
            AppendQueriesDialog(tables, candidates), CalculatedColumnDialog([]), MeasureDialog(["Amount"], []),
            ODataFeedImportDialog(), SQLServerImportDialog(), WebImportDialog(),
        ]
        from PySide6.QtWidgets import QAbstractButton
        for dialog in dialogs:
            dialog.show()
            for button in dialog.findChildren(QAbstractButton):
                if button.isVisible() and not button.isEnabled():
                    explained = bool(button.toolTip().strip())
                    self.assertTrue(explained, f"{type(dialog).__name__}: {button.text()!r} disabled with no reason")
            _discard(dialog)


class PowerQueryDefaultButtonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_close_and_apply_is_the_default_and_enter_in_a_field_keeps_the_editor_open(self) -> None:
        source = ImportCandidate("inline", ["Region", "Amount"], [
            {"Region": "North", "Amount": "100"}, {"Region": "South", "Amount": "200"}], {}, [])
        dialog = TransformDataDialog(source, query_name="Sales")
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.apply_button.isDefault())
        self.assertEqual(" ".join(dialog.apply_button.text().split()).replace("&&", "&"), "Close & Apply")
        self.assertEqual(dialog.result(), 0)
        for field in (dialog.formula_bar,):
            field.setFocus()
            self.app.processEvents()
            QTest.keyClick(field, Qt.Key.Key_Return)
            QTest.keyClick(field, Qt.Key.Key_Enter)
            self.app.processEvents()
            self.assertTrue(dialog.isVisible(), "Enter in the formula bar closed the Power Query editor")
            self.assertEqual(dialog.result(), 0)
        _discard(dialog)


class QmlReasonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="ux26_qml_")
        out = Path(cls.tmp.name)
        cls.csvs = []
        for name, body in (("sales", "Region,Units\nNorth,10\nSouth,7\n"), ("targets", "Region,Target\nNorth,50\nSouth,40\n")):
            path = out / f"{name}.csv"
            path.write_text(body, encoding="utf-8")
            cls.csvs.append(path)
        cls.driver = StudioDriver(palette="light", out=out)
        cls.driver.start()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def _nodes(self, scope: str | None = None) -> list[dict]:
        tree = self.driver.snapshot(scope=scope, json=True)["tree"]
        return [node for root in tree for node in _walk(root)]

    def _unexplained(self) -> list[str]:
        findings = self.driver.snapshot()["findings"]
        return [f"{item.get('objectName') or item.get('path')}" for item in findings
                if item["kind"] == "disabled_without_reason"]

    def _ribbon(self, tab: str) -> dict[str, dict]:
        self.driver.click(f"name=ribbonTab_{tab}")
        self.driver.wait("idle", timeout=10)
        return {node["objectName"]: node for node in self._nodes()
                if str(node.get("objectName", "")).startswith("ribbonCommand_")}

    def _load(self, csv: Path) -> None:
        driver = self.driver
        driver.click("name=ribbonCommandPrimary_data.openPicker")
        driver.files(csv)
        driver.click("name=getDataSource_Text/CSV")
        driver.click("name=getDataConnectButton")
        driver.wait("idle", timeout=20)
        driver.click("name=navigatorLoadButton")
        driver.wait("idle", timeout=20)

    def _views(self) -> None:
        for view in ("Report", "Data", "Model"):
            self.driver.click(f"name=workspaceNavigationButton_{view}")
            self.driver.wait("idle", timeout=10)
            self.assertEqual(self._unexplained(), [], f"{view} view")
        self.driver.click("name=workspaceNavigationButton_Report")

    def test_1_empty_project_every_disabled_ribbon_command_says_why(self) -> None:
        for tab in ("Home", "Insert", "Modeling", "View", "Optimize", "Help"):
            commands = self._ribbon(tab)
            self.assertTrue(commands, tab)
            for name, node in commands.items():
                if node["enabled"] is False and node["visible"] is not False:
                    self.assertTrue(node["toolTip"].strip(), f"{tab}: {name} is disabled with no reason")
        modeling = self._ribbon("Modeling")
        self.assertIn("two tables", modeling["ribbonCommand_model.manageRelationships"]["toolTip"].lower())
        placeholders = {name: node for tab in ("Home", "Insert", "Modeling", "Optimize")
                        for name, node in self._ribbon(tab).items() if name.startswith("ribbonCommand_disabled.")}
        for key in ("oneLake", "dataverse", "visualCalculation", "sensitivity"):
            node = placeholders.get(f"ribbonCommand_disabled.{key}")
            self.assertIsNotNone(node, key)
            self.assertEqual(node["toolTip"], "Not available in Analytics Studio.")

    def test_2_views_empty_have_no_unexplained_disabled_control(self) -> None:
        self._views()
        self.driver.click("name=workspaceNavigationButton_Model")
        self.driver.wait("idle", timeout=10)
        button = [n for n in self._nodes() if n.get("objectName") == "modelManageRelationshipsButton"]
        self.assertEqual(len(button), 1)
        self.assertFalse(button[0]["enabled"])
        self.assertIn("two tables", button[0]["toolTip"].lower())
        self.driver.click("name=workspaceNavigationButton_Report")

    def test_3_share_button_says_why(self) -> None:
        share = [node for node in self._nodes() if node.get("objectName") == "shareReportButton"]
        self.assertEqual(len(share), 1)
        self.assertFalse(share[0]["enabled"])
        self.assertTrue(share[0]["toolTip"].strip())

    def test_4_get_data_connect_says_why_then_enables(self) -> None:
        driver = self.driver
        driver.click("name=workspaceNavigationButton_Report")
        driver.click("name=ribbonTab_Home")
        driver.click("name=ribbonCommandPrimary_data.openPicker")
        connect = next(n for n in self._nodes() if n.get("objectName") == "getDataConnectButton")
        self.assertFalse(connect["enabled"])
        self.assertIn("select a data source", connect["toolTip"].lower())
        reason = [n for n in self._nodes() if n.get("objectName") == "getDataConnectReason"]
        self.assertTrue(reason and reason[0]["text"] == connect["toolTip"][:60])
        self.assertEqual(self._unexplained(), [])
        driver.click("name=getDataSource_Text/CSV")
        connect = next(n for n in self._nodes() if n.get("objectName") == "getDataConnectButton")
        self.assertTrue(connect["enabled"])
        self.assertEqual(connect["toolTip"], "")
        driver.click("name=getDataCancelButton")

    def test_5_load_two_tables_reasons_clear_and_model_view_button(self) -> None:
        before = self._ribbon("Home")["ribbonCommand_data.transform"]
        self.assertFalse(before["enabled"])
        self.assertIn("load a table", before["toolTip"].lower())
        self.driver.click("name=ribbonTab_Home")
        for csv in self.csvs:
            self._load(csv)
        after = self._ribbon("Home")["ribbonCommand_data.transform"]
        self.assertTrue(after["enabled"])
        self.assertEqual(after["toolTip"], "")
        modeling = self._ribbon("Modeling")["ribbonCommand_model.manageRelationships"]
        self.assertTrue(modeling["enabled"])
        self.assertEqual(modeling["toolTip"], "")
        self._views()
        # Model view: Manage relationships (UI-028) is on and says nothing once two tables are loaded.
        self.driver.click("name=workspaceNavigationButton_Model")
        self.driver.wait("idle", timeout=10)
        button = [n for n in self._nodes() if n.get("objectName") == "modelManageRelationshipsButton"]
        self.assertEqual(len(button), 1)
        self.assertTrue(button[0]["enabled"], "two tables are loaded; Manage relationships must be on")
        self.assertEqual(button[0]["toolTip"], "")
        self.driver.click("name=workspaceNavigationButton_Report")


if __name__ == "__main__":
    unittest.main()
