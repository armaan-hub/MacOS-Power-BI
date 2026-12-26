"""UX1.3: the Studio Driver. Locks (no --drive means no driver), the socket protocol on the real app, snapshot findings,
item= check clicks, and a command answered while a modal dialog's nested event loop is running.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analytics_studio.drive.args import parse_drive_args  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
from studio_drive import DriveError, StudioDriver  # noqa: E402

LOCK_WRAPPER = r"""
import atexit, sys
sys.argv = ["analytics_studio", *sys.argv[1:]]
import analytics_studio.main as entry
from PySide6.QtGui import QPalette
recorded = []
Real = entry.QApplication
class Recording(Real):
    def __init__(self, *args):
        super().__init__(*args)
        recorded.append(self)
entry.QApplication = Recording
def report():
    loaded = "analytics_studio.drive.server" in sys.modules
    network = "PySide6.QtNetwork" in sys.modules
    window = recorded[0].palette().color(QPalette.ColorRole.Window).name() if recorded else "none"
    print(f"LOCKS driver={loaded} network={network} window={window}", flush=True)
atexit.register(report)
raise SystemExit(entry.main())
"""


def _run_lock(argv: list[str]) -> str:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run([sys.executable, "-c", LOCK_WRAPPER, *argv], cwd=str(ROOT), env=env,
                            capture_output=True, text=True, timeout=240)
    return result.stdout + result.stderr


class DriveArgsTest(unittest.TestCase):
    def test_flags_are_stripped_and_project_path_kept(self) -> None:
        argv = ["main.py", "--drive", "--drive-socket", "s1", "--drive-palette", "dark", "Project.ast"]
        options = parse_drive_args(argv)
        self.assertEqual(argv, ["main.py", "Project.ast"])
        self.assertEqual((options.socket, options.palette), ("s1", "dark"))

    def test_without_drive_nothing_is_read_but_flags_are_removed(self) -> None:
        argv = ["main.py", "--drive-palette", "light", "Project.ast"]
        self.assertIsNone(parse_drive_args(argv))
        self.assertEqual(argv, ["main.py", "Project.ast"])


class LockTest(unittest.TestCase):
    def test_no_drive_flag_loads_no_driver_and_opens_no_socket(self) -> None:
        output = _run_lock(["--smoke-test"])
        self.assertIn("SMOKE OK", output)
        self.assertIn("LOCKS driver=False", output)
        self.assertNotIn("DRIVE READY", output)

    def test_drive_palette_without_drive_is_ignored(self) -> None:
        plain = _run_lock(["--smoke-test"])
        palette = _run_lock(["--drive-palette", "dark", "--smoke-test"])
        self.assertIn("SMOKE OK", palette)
        self.assertIn("LOCKS driver=False", palette)
        self.assertNotIn("DRIVE READY", palette)
        window_plain = plain.split("window=")[1].split()[0]
        window_palette = palette.split("window=")[1].split()[0]
        self.assertEqual(window_plain, window_palette)


class ProtocolTest(unittest.TestCase):
    """The tests run in name order (1 to 9) against one app: each step leaves the app in the state the next expects."""

    driver: StudioDriver
    out: Path
    tmp: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="studio_drive_test_")
        cls.out = Path(cls.tmp.name)
        cls.driver = StudioDriver(palette="dark", out=cls.out)
        cls.driver.start()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    opened = False  # test_3 ran in this worker
    typed = False  # test_4 ran in this worker

    def _open_dialog(self, typed: bool = False) -> None:
        """Builds the state of test_3 (and test_4) only when that test ran in another xdist worker (OI-097): in the same
        worker the state is left as the earlier tests left it, so a later test still checks that it survived."""
        cls = type(self)
        if not (cls.opened or cls.typed):
            self.driver.click("text=Get data")
            cls.opened = True
        if typed and not cls.typed:
            self.driver.type("class=TextField text~=search", "Sales A", clear=True)
            cls.typed = True

    def test_1_snapshot_has_the_main_window_and_many_nodes(self) -> None:
        tree = self.driver.snapshot(json=True)
        self.assertGreater(tree["nodes"], 50)
        self.assertIn("window", tree["text"].splitlines()[0])
        self.assertGreaterEqual(tree["windows"], 1)

    def test_3_click_opens_the_get_data_dialog_and_snapshot_shows_it(self) -> None:
        type(self).opened = True
        reply = self.driver.click("text=Get data")
        self.assertTrue(reply["opened"])
        self.assertIn("GetDataDialog", self.driver.snapshot()["text"])

    def test_4_type_into_the_dialog_field_reads_back(self) -> None:
        self._open_dialog()
        type(self).typed = True
        reply = self.driver.type("class=TextField text~=search", "Sales A", clear=True)
        self.assertEqual(reply["focus"].split("text='")[-1].rstrip("'"), "Sales A")
        scoped = self.driver.snapshot(scope="name=GetDataDialog")["text"]
        self.assertIn('"Sales A"', scoped)

    def test_6_escape_closes_the_dialog(self) -> None:
        self._open_dialog()
        reply = self.driver.key("Escape")
        self.assertTrue(reply["closed"])
        self.assertNotIn("GetDataDialog", self.driver.snapshot()["text"])

    def test_7_shot_writes_a_png_of_the_window_size(self) -> None:
        path = self.out / "main.png"
        reply = self.driver.shot(path)
        self.assertTrue(path.exists())
        self.assertGreater(path.stat().st_size, 1000)
        window = self.driver.snapshot(json=True)["tree"][0]
        self.assertEqual([reply["width"], reply["height"]], window["geometry"][2:])

    def test_8_logs_returns_a_list(self) -> None:
        self.assertIsInstance(self.driver.logs(), list)

    def test_2_unknown_locator_fails_with_candidates(self) -> None:
        with self.assertRaises(DriveError) as caught:
            self.driver.click("text=No such control anywhere")
        self.assertTrue(caught.exception.candidates)

    def test_5_command_during_a_popup_is_answered(self) -> None:
        self._open_dialog(typed=True)
        self.assertIn("GetDataDialog", self.driver.snapshot()["text"])
        self.assertIn("Sales A", self.driver.snapshot(scope="name=GetDataDialog")["text"])

    def test_9_stop_ends_the_process_with_exit_code_zero(self) -> None:
        result = self.driver.stop()
        self.assertEqual(result["exit_code"], 0)


class SnapshotFindingsTest(unittest.TestCase):
    def test_findings_for_contrast_disabled_and_clipped_text(self) -> None:
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

        from analytics_studio.drive import snapshot as snap

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("findingsWindow")
        layout = QVBoxLayout(window)
        dark = QLabel("Dark blue on black")
        dark.setObjectName("darkBlue")
        dark.setStyleSheet("QLabel { color: #000080; background-color: #000000; font-size: 24pt; font-weight: bold; }")
        layout.addWidget(dark)
        alone = QWidget()
        alone_layout = QVBoxLayout(alone)
        disabled = QPushButton("Apply")
        disabled.setObjectName("disabledApply")
        disabled.setEnabled(False)
        alone_layout.addWidget(disabled)
        layout.addWidget(alone)
        elided = QLabel("This label is much too long for its fixed narrow width to show")
        elided.setObjectName("elidedLabel")
        elided.setFixedWidth(60)
        layout.addWidget(elided)
        window.resize(400, 300)
        window.show()
        app.processEvents()
        try:
            result = snap.snapshot(scope=None, findings=True)
            found = {(item["kind"], item["objectName"]): item for item in result["findings"]}
            self.assertIn(("low_contrast", "darkBlue"), found)
            self.assertLess(found[("low_contrast", "darkBlue")]["evidence"]["ratio"], 2)
            self.assertIn(("disabled_without_reason", "disabledApply"), found)
            self.assertIn(("clipped_text", "elidedLabel"), found)
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()


class ItemCheckClickTest(unittest.TestCase):
    def test_click_on_the_check_indicator_ticks_the_box(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem

        from analytics_studio.drive import actions

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        tree = QTreeWidget()
        tree.setObjectName("sheetTree")
        tree.setHeaderHidden(True)
        parent = QTreeWidgetItem(["Sales"])
        tree.addTopLevelItem(parent)
        child = QTreeWidgetItem(["Orders"])
        child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        child.setCheckState(0, Qt.CheckState.Unchecked)
        parent.addChild(child)
        parent.setExpanded(True)
        tree.resize(300, 200)
        tree.show()
        app.processEvents()

        class Context:
            def __init__(self) -> None:
                self.app = app
                self.last = 0.0
                self._last_busy = 0.0  # the click reports busy_s from it (OI-214)

            def window_ids(self, popups: bool = True) -> dict:
                return {}

            def touch(self) -> None:
                self.last = 0.0

            def is_idle(self, quiet_ms: int) -> bool:
                return True

            def quick_windows(self) -> list:
                return []

        results: list = []
        try:
            before = child.checkState(0)
            actions.cmd_click(Context(), {"locator": "name=sheetTree item=Sales/Orders part=check"},
                              lambda result=None, error=None, ok=None, candidates=None: results.append((result, error)))
            started = time.monotonic()
            while not results and time.monotonic() - started < 10:
                app.processEvents()
                time.sleep(0.01)
            self.assertTrue(results)
            self.assertIsNone(results[0][1])
            self.assertNotEqual(before, child.checkState(0))
            self.assertEqual(child.checkState(0), Qt.CheckState.Checked)
        finally:
            tree.close()
            tree.deleteLater()
            app.processEvents()


def _clear_quit_flag() -> None:
    """Run one application loop: after this test's app.exec(), Qt's "quit now" flag stays set in the process, so every later
    QDialog.exec() / QEventLoop.exec() returns at once (OI-224). Qt clears the flag when an application loop returns."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    QTimer.singleShot(0, app.quit)
    app.exec()


class ModalDialogAnswerTest(unittest.TestCase):
    def test_snapshot_and_click_are_answered_while_a_message_box_is_open(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

        from analytics_studio.drive import server as server_module

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        self.addCleanup(_clear_quit_flag)
        main = QWidget()
        main.resize(300, 200)
        main.show()
        driver = server_module.DriveServer(app, main, None, f"sd-modal-{os.getpid()}")
        replies: list[dict] = []

        def ask(cmd: str, **args) -> None:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(30)
                sock.connect(driver.full_name)
                sock.sendall((json.dumps({"id": len(replies) + 1, "cmd": cmd, **args}) + "\n").encode())
                buffer = b""
                while b"\n" not in buffer:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
            replies.append(json.loads(buffer.split(b"\n", 1)[0]))

        def client() -> None:
            ask("snapshot")
            ask("click", locator="text=OK")

        box = QMessageBox(QMessageBox.Icon.Information, "Modal probe", "Driver probe body")
        box.setObjectName("probeBox")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)

        def open_box() -> None:
            threading.Thread(target=client, daemon=True).start()
            box.exec()

        QTimer.singleShot(0, open_box)
        QTimer.singleShot(20000, app.quit)
        try:
            app.exec()
        finally:
            driver.server.close()
            driver._busy_timer.stop()
            main.close()
            main.deleteLater()
        self.assertEqual(len(replies), 2, "the driver did not answer while the message box was open")
        self.assertTrue(replies[0]["ok"])
        self.assertIn("probeBox", replies[0]["result"]["text"])
        self.assertTrue(replies[1]["ok"], replies[1])
        self.assertTrue(replies[1]["result"]["closed"])


def _write_one_sheet_workbook(path: Path) -> None:
    """A synthetic one-sheet .xlsx (sheet Sales: Qty, Price, Region), written with the standard library only."""
    rows = [["Qty", "Price", "Region"], [2, 3.5, "North"], [4, 1.25, "South"]]
    cells = []
    for row_number, row in enumerate(rows, start=1):
        items = []
        for column, value in enumerate(row):
            reference = f"{'ABC'[column]}{row_number}"
            if isinstance(value, str):
                items.append(f'<c r="{reference}" t="inlineStr"><is><t>{value}</t></is></c>')
            else:
                items.append(f'<c r="{reference}"><v>{value}</v></c>')
        cells.append(f'<row r="{row_number}">{"".join(items)}</row>')
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f'<sheetData>{"".join(cells)}</sheetData></worksheet>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
             '<Override PartName="/xl/worksheets/sheet1.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
             '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                 'officeDocument" Target="xl/workbook.xml"/></Relationships>')
    book_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                 'worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", types)
        package.writestr("_rels/.rels", root_rels)
        package.writestr("xl/workbook.xml", workbook)
        package.writestr("xl/_rels/workbook.xml.rels", book_rels)
        package.writestr("xl/worksheets/sheet1.xml", sheet)


class NavigatorJourneyTest(unittest.TestCase):
    """The user's own steps on the real app: Get data, Excel, the Navigator, ticking a sheet, reading it back."""

    driver: StudioDriver
    tmp: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="studio_drive_nav_")
        out = Path(cls.tmp.name)
        cls.workbook = out / "synthetic_sales.xlsx"
        _write_one_sheet_workbook(cls.workbook)
        cls.driver = StudioDriver(palette="dark", out=out)
        cls.driver.start()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.driver.stop()
        except DriveError:
            pass
        cls.tmp.cleanup()

    def test_excel_navigator_sheet_is_ticked_and_read_back(self) -> None:
        driver = self.driver
        driver.click("text=Get data")
        driver.click("text=File index=0")
        driver.files(self.workbook)
        driver.click("class=Button text=Excel Workbook")
        driver.click("class=Button text=Connect")
        driver.wait("visible", "name=navigatorTree", timeout=60)
        driver.click("name=navigatorSelectMultiple")
        before = _sales_state(driver.snapshot(scope="name=navigatorTree")["text"])
        driver.click("name=navigatorTree item=synthetic_sales.xlsx [1]/Sales part=check")
        after = _sales_state(driver.snapshot(scope="name=navigatorTree")["text"])
        self.assertNotEqual(before, after)
        self.assertIn('row "2"', driver.snapshot()["text"])


def _sales_state(text: str) -> str:
    found = re.search(r'row "Sales" (checked|unchecked)', text)
    if found is None:
        raise AssertionError(f"no Sales row in the snapshot:\n{text}")
    return found.group(1)


class InProcessContext:
    """The minimum the actions need from the driver, for tests that run in the test process."""

    def __init__(self, app) -> None:
        from analytics_studio.drive.server import LogBuffer

        self.app = app
        self.logs = LogBuffer()
        self._last_busy = 0.0  # a click reports busy_s from it (OI-214)

    def window_ids(self, popups: bool = True) -> dict:
        return {}

    def touch(self) -> None:
        pass

    def is_idle(self, quiet_ms: int) -> bool:
        return True

    def quick_windows(self) -> list:
        return []


def _run_action(app, command: str, args: dict) -> dict:
    from analytics_studio.drive import actions

    replies: list[dict] = []

    def finish(result=None, error=None, ok=None, candidates=None) -> None:
        replies.append({"result": result, "error": error, "ok": (error is None) if ok is None else ok,
                        "candidates": candidates or []})

    actions.COMMANDS[command](InProcessContext(app), args, finish)
    started = time.monotonic()
    while not replies and time.monotonic() - started < 10:
        app.processEvents()
        time.sleep(0.01)
    if not replies:
        raise AssertionError(f"{command} was not answered")
    return replies[0]


class ResizeAndAmpersandTest(unittest.TestCase):
    """UX2.7: `resize` sets a window size; typed text keeps its `&` in the readout (mnemonics are cleaned on buttons only)."""

    def test_resize_changes_a_named_window_and_rejects_tiny_sizes(self) -> None:
        from PySide6.QtWidgets import QApplication, QWidget

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setWindowTitle("Resize probe")
        window.resize(400, 300)
        window.show()
        app.processEvents()
        try:
            reply = _run_action(app, "resize", {"width": 640, "height": 480, "target": "window=Resize probe"})
            self.assertTrue(reply["ok"], reply)
            app.processEvents()
            self.assertEqual((window.width(), window.height()), (640, 480))
            with self.assertRaises(ValueError):
                _run_action(app, "resize", {"width": 10, "height": 10, "target": "window=Resize probe"})
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    def test_ampersand_typed_into_the_formula_editor_is_kept_and_read_back(self) -> None:
        from PySide6.QtWidgets import QApplication

        from analytics_studio.local_table_dialogs import CustomColumnDialog

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        dialog = CustomColumnDialog(["A", "B"])
        dialog.show()
        app.processEvents()
        try:
            reply = _run_action(app, "type", {"locator": "name=customColumnFormulaEdit", "text": "[A] & [B]", "clear": True})
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(dialog.expression_edit.toPlainText(), "[A] & [B]")
            self.assertIn("[A] & [B]", reply["result"]["focus"])
        finally:
            dialog.hide()
            dialog.deleteLater()
            app.processEvents()


class ItemViewSnapshotTest(unittest.TestCase):
    """Regression: snapshot called hasChildren(), a private Qt method, and crashed on any visible item view."""

    def test_multi_level_checkable_tree_is_in_the_snapshot(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QStandardItem, QStandardItemModel
        from PySide6.QtWidgets import QApplication, QTreeView, QVBoxLayout, QWidget

        from analytics_studio.drive import snapshot as snap

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("navigatorProbe")
        window.setWindowTitle("Navigator probe")
        layout = QVBoxLayout(window)
        view = QTreeView()
        view.setObjectName("navigatorTree")
        model = QStandardItemModel()
        sheet = QStandardItem("Workbook")
        sheet.setCheckable(True)
        sheet.setCheckState(Qt.CheckState.Checked)
        model.appendRow(sheet)
        for name in ("Sales", "Orders"):
            table = QStandardItem(name)
            table.setCheckable(True)
            table.setCheckState(Qt.CheckState.Unchecked)
            sheet.appendRow(table)
            detail = QStandardItem(f"{name} detail")
            detail.setCheckable(True)
            table.appendRow(detail)
        view.setModel(model)
        view.expandAll()
        layout.addWidget(view)
        window.resize(400, 300)
        window.show()
        app.processEvents()
        try:
            result = snap.snapshot(scope=None, findings=True)
            text = result["text"]
            for label in ("Workbook", "Sales", "Orders", "Sales detail", "Orders detail"):
                self.assertIn(f'"{label}"', text)
            self.assertIn("checked", text)
            self.assertIn("unchecked", text)
            scoped = snap.snapshot(scope="name=navigatorTree")["text"]
            self.assertIn('"Sales detail"', scoped)
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()


class _Node:
    def __init__(self, label: str, checked: bool | None, parent, row: int) -> None:
        self.label = label
        self.checked = checked
        self.parent = parent
        self.row = row
        self.children: list[_Node] = []


def _python_tree_model(QAbstractItemModel, Qt, QModelIndex):
    """A Python subclass of QAbstractItemModel: the kind of model whose hasChildren(index) raises in PySide6."""

    class SheetTree(QAbstractItemModel):
        def __init__(self) -> None:
            super().__init__()
            self.root = _Node("", None, None, 0)
            workbook = _Node("Workbook", True, self.root, 0)
            self.root.children.append(workbook)
            for row, name in enumerate(("Sales", "Orders")):
                table = _Node(name, False, workbook, row)
                workbook.children.append(table)
                table.children.append(_Node(f"{name} detail", None, table, 0))

        def _node(self, index):
            return index.internalPointer() if index.isValid() else self.root

        def index(self, row, column, parent=QModelIndex()):
            node = self._node(parent)
            if row < 0 or row >= len(node.children):
                return QModelIndex()
            return self.createIndex(row, column, node.children[row])

        def parent(self, index=QModelIndex()):
            node = self._node(index)
            if node.parent is None or node.parent is self.root:
                return QModelIndex()
            return self.createIndex(node.parent.row, 0, node.parent)

        def rowCount(self, parent=QModelIndex()):
            return len(self._node(parent).children)

        def columnCount(self, parent=QModelIndex()):
            return 1

        def data(self, index, role=Qt.ItemDataRole.DisplayRole):
            node = self._node(index)
            if role == Qt.ItemDataRole.DisplayRole:
                return node.label
            if role == Qt.ItemDataRole.CheckStateRole and node.checked is not None:
                return Qt.CheckState.Checked if node.checked else Qt.CheckState.Unchecked
            return None

        def flags(self, index):
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if self._node(index).checked is not None:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            return flags

    return SheetTree()


class PythonModelSnapshotTest(unittest.TestCase):
    """Regression: snapshot called model.hasChildren(index) and PySide6 raises for Python table and tree models."""

    def test_python_subclassed_models_in_tree_and_table_views(self) -> None:
        from PySide6.QtCore import QAbstractItemModel, QAbstractTableModel, QModelIndex, Qt
        from PySide6.QtWidgets import QApplication, QHBoxLayout, QTableView, QTreeView, QWidget

        from analytics_studio.drive import snapshot as snap

        class ProbeTable(QAbstractTableModel):
            def rowCount(self, parent=QModelIndex()):
                return 0 if parent.isValid() else 2

            def columnCount(self, parent=QModelIndex()):
                return 1

            def data(self, index, role=Qt.ItemDataRole.DisplayRole):
                return f"table row {index.row()}" if role == Qt.ItemDataRole.DisplayRole else None

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("pythonModelProbe")
        window.setWindowTitle("Python model probe")
        layout = QHBoxLayout(window)
        tree = QTreeView()
        tree.setObjectName("sheetTreeModel")
        tree_model = _python_tree_model(QAbstractItemModel, Qt, QModelIndex)
        tree.setModel(tree_model)
        tree.expandAll()
        table = QTableView()
        table.setObjectName("previewTable")
        table.setModel(ProbeTable())
        layout.addWidget(tree)
        layout.addWidget(table)
        window.resize(600, 300)
        window.show()
        app.processEvents()
        try:
            text = snap.snapshot(scope=None, findings=True)["text"]
            for label in ("Workbook", "Sales", "Orders", "Sales detail", "Orders detail", "table row 1"):
                self.assertIn(f'"{label}"', text)
            scoped = snap.snapshot(scope="name=sheetTreeModel")["text"]
            self.assertIn('"Orders detail"', scoped)
            self.assertIn("checked", scoped)
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()


class SnapshotTypedTextTest(unittest.TestCase):
    def test_typed_text_in_plain_text_line_and_combo_is_read_back(self) -> None:
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

        from analytics_studio.drive import snapshot as snap

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("typedProbe")
        layout = QVBoxLayout(window)
        formula = QPlainTextEdit()
        formula.setObjectName("customColumnFormulaEdit")
        line = QLineEdit()
        line.setObjectName("typedLine")
        combo = QComboBox()
        combo.setObjectName("typedCombo")
        combo.addItems(["Sum", "Average"])
        for widget in (formula, line, combo):
            layout.addWidget(widget)
        window.resize(400, 300)
        window.show()
        app.processEvents()
        try:
            self.assertTrue(_run_action(app, "click", {"locator": "name=customColumnFormulaEdit"})["ok"])
            reply = _run_action(app, "type", {"locator": "name=customColumnFormulaEdit", "text": "[Qty] * [Price"})
            self.assertIsNone(reply["error"])
            _run_action(app, "type", {"locator": "name=typedLine", "text": "Sales A"})
            text = snap.snapshot(scope="name=typedProbe")["text"]
            self.assertIn('value="[Qty] * [Price"', text)
            self.assertIn('value="Sales A"', text)
            self.assertIn('value="Sum"', text)
            self.assertEqual(formula.toPlainText(), "[Qty] * [Price")
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()


class TabAndWindowLocatorTest(unittest.TestCase):
    def test_tabs_are_snapshot_nodes_and_click_targets(self) -> None:
        from PySide6.QtWidgets import QApplication, QTabWidget, QVBoxLayout, QWidget

        from analytics_studio.drive import snapshot as snap

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("tabProbe")
        window.setWindowTitle("Tab probe window")
        tabs = QTabWidget()
        tabs.setObjectName("ribbonTabs")
        for name in ("Home", "Add Column", "View"):
            tabs.addTab(QWidget(), name)
        layout = QVBoxLayout(window)
        layout.addWidget(tabs)
        window.resize(500, 300)
        window.show()
        app.processEvents()
        try:
            text = snap.snapshot(scope="name=tabProbe")["text"]
            self.assertIn('tab "Add Column"', text)
            self.assertIn('tab "Home" selected', text)
            self.assertIn("tab \"Add Column\" @", text)
            reply = _run_action(app, "click", {"locator": "text=Add Column"})
            self.assertIsNone(reply["error"])
            self.assertEqual(tabs.currentIndex(), 1)
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    def test_window_locator_matches_the_window_itself(self) -> None:
        from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

        from analytics_studio.drive import locators

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("windowProbe")
        window.setWindowTitle("Window locator probe")
        layout = QVBoxLayout(window)
        layout.addWidget(QLabel("inside"))
        window.resize(300, 200)
        window.show()
        app.processEvents()
        try:
            found = locators.matches("window=Window locator probe")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].kind, "window")
            inside = locators.matches("window=Window locator probe text=inside")
            self.assertEqual(len(inside), 1)
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    def test_click_on_disabled_control_is_reported_as_disabled(self) -> None:
        from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        window.setObjectName("disabledProbe")
        layout = QVBoxLayout(window)
        button = QPushButton("Transform data")
        button.setObjectName("transformButton")
        button.setEnabled(False)
        layout.addWidget(button)
        window.resize(300, 200)
        window.show()
        app.processEvents()
        try:
            reply = _run_action(app, "click", {"locator": "name=transformButton"})
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["result"]["disabled"])
            self.assertIn("disabled", reply["result"]["warning"])
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    def test_click_offset_and_hover_reach_the_chosen_point(self) -> None:
        """UX8.2 A: click `offset` (x, y from the target's top-left) lands there; `hover` moves the mouse without a press."""
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

        class Probe(QWidget):
            def __init__(self) -> None:
                super().__init__()
                self.setObjectName("offsetProbe")
                self.setMouseTracking(True)
                self.clicks: list[tuple[int, int]] = []
                self.moves: list[tuple[int, int]] = []

            def mousePressEvent(self, event) -> None:
                self.clicks.append((event.position().toPoint().x(), event.position().toPoint().y()))

            def mouseMoveEvent(self, event) -> None:
                self.moves.append((event.position().toPoint().x(), event.position().toPoint().y()))

        app = QApplication.instance() or QApplication(["Studio driver tests"])
        window = QWidget()
        layout = QVBoxLayout(window)
        probe = Probe()
        probe.setMinimumSize(200, 120)
        layout.addWidget(probe)
        window.resize(300, 200)
        window.show()
        window.raise_()  # windows left by earlier tests must not sit above this one (OI-097)
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowExposed(window))
        app.processEvents()
        try:
            reply = _run_action(app, "click", {"locator": "name=offsetProbe", "offset": [17, 23]})
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(probe.clicks, [(17, 23)])
            self.assertEqual(reply["result"]["offset"], [17, 23])
            reply = _run_action(app, "hover", {"locator": "name=offsetProbe", "offset": [40, 50]})
            self.assertTrue(reply["ok"], reply)
            for _ in range(100):  # wait for the move to arrive, not for a fixed time
                if (40, 50) in probe.moves:
                    break
                QTest.qWait(20)
            self.assertEqual(probe.moves[-1], (40, 50))
            self.assertEqual(probe.clicks, [(17, 23)])  # a hover presses nothing
            _run_action(app, "click", {"locator": "name=offsetProbe"})  # no offset: still the centre
            self.assertEqual(probe.clicks[-1], (probe.rect().center().x(), probe.rect().center().y()))
            with self.assertRaises(ValueError):
                _run_action(app, "click", {"locator": "name=offsetProbe", "offset": [1]})
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    def test_client_click_and_hover_send_the_offset(self) -> None:
        from tools.studio_drive import StudioDriver

        sent: list[tuple[str, dict]] = []
        driver = StudioDriver()
        driver.request = lambda cmd, **args: sent.append((cmd, args)) or {}  # type: ignore[method-assign]
        driver.click("name=x", offset=(3, 4))
        driver.click("name=x")
        driver.hover("name=x", offset=(5, 6))
        self.assertEqual(sent[0][1]["offset"], [3, 4])
        self.assertNotIn("offset", sent[1][1])
        self.assertEqual(sent[2], ("hover", {"locator": "name=x", "offset": [5, 6]}))


if __name__ == "__main__":
    unittest.main()
