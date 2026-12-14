"""UX1.3: the Studio Driver. Locks (no --drive means no driver), the socket protocol on the real app, snapshot findings,
item= check clicks, and a command answered while a modal dialog's nested event loop is running.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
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

    def test_1_snapshot_has_the_main_window_and_many_nodes(self) -> None:
        tree = self.driver.snapshot(json=True)
        self.assertGreater(tree["nodes"], 50)
        self.assertIn("window", tree["text"].splitlines()[0])
        self.assertGreaterEqual(tree["windows"], 1)

    def test_3_click_opens_the_get_data_dialog_and_snapshot_shows_it(self) -> None:
        reply = self.driver.click("text=Get data")
        self.assertTrue(reply["opened"])
        self.assertIn("GetDataDialog", self.driver.snapshot()["text"])

    def test_4_type_into_the_dialog_field_reads_back(self) -> None:
        reply = self.driver.type("class=TextField text~=search", "Sales A", clear=True)
        self.assertEqual(reply["focus"].split("text='")[-1].rstrip("'"), "Sales A")
        scoped = self.driver.snapshot(scope="name=GetDataDialog")["text"]
        self.assertIn('"Sales A"', scoped)

    def test_6_escape_closes_the_dialog(self) -> None:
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


class ModalDialogAnswerTest(unittest.TestCase):
    def test_snapshot_and_click_are_answered_while_a_message_box_is_open(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

        from analytics_studio.drive import server as server_module

        app = QApplication.instance() or QApplication(["Studio driver tests"])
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
            main.close()
            main.deleteLater()
        self.assertEqual(len(replies), 2, "the driver did not answer while the message box was open")
        self.assertTrue(replies[0]["ok"])
        self.assertIn("probeBox", replies[0]["result"]["text"])
        self.assertTrue(replies[1]["ok"], replies[1])
        self.assertTrue(replies[1]["result"]["closed"])


if __name__ == "__main__":
    unittest.main()
