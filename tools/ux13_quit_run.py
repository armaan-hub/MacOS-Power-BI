"""UX13.1: run the REAL app (analytics_studio.main.main(), driver on, offscreen) and leave it in one chosen way.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 -X faulthandler tools/ux13_quit_run.py <path> [work-folder]

Paths: a_close, b_dirty_discard, c_exit_command, d_large_query, e_power_query, e_modal_dialog, f_new, f_open_second,
h_qml_fails. (The quit KEY cannot be pressed offscreen: StandardKey.Quit has no key binding on that platform, see tests/test_ux13_quit.py.
The quit key's QML Shortcut calls the same executeCommand("quit") as c_exit_command.) (g, SIGTERM, needs no wrapper: the test starts `python -m analytics_studio.main --drive` itself.)
The wrapper only starts main() and schedules the leaving step from inside the running app, one second after the window is up.
It prints `QUIT-AT <epoch seconds>` just before the step that ends the app; the test measures the seconds from there to process exit.
Synthetic data only, written into the work folder (a temp folder by default).
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

PATHS = ("a_close", "b_dirty_discard", "c_exit_command", "d_large_query", "e_power_query", "e_modal_dialog",
         "f_new", "f_open_second", "h_qml_fails")
START_DELAY_MS = 1000
LARGE_ROWS = 100_000


def mark_quit() -> None:
    print(f"QUIT-AT {time.time():.3f}", flush=True)


def write_small_csv(work: Path) -> Path:
    path = work / "small.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Region", "Amount"])
        for number in range(40):
            writer.writerow([f"R{number % 4}", number * 3])
    return path


def load_small_table(controller, work: Path) -> None:
    from PySide6.QtWidgets import QMessageBox

    from analytics_studio import file_import

    path = write_small_csv(work)
    with patch.object(QMessageBox, "critical", lambda *args: print("import error", args[2:], flush=True)):
        assert controller._commit_import(path, file_import.parse_file(path)), "the small table was not imported"


def answer_dialogs(app) -> None:
    """Click Discard (Don't Save) on any open message box, as a user would; for the 'unsaved changes' question."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    def tick() -> None:
        box = app.activeModalWidget()
        if isinstance(box, QMessageBox):
            for button in box.buttons():
                if box.standardButton(button) == QMessageBox.StandardButton.Discard:
                    print("answered the unsaved-changes question with Don't Save", flush=True)
                    button.click()
                    return

    timer = QTimer(app)
    timer.setInterval(100)
    timer.timeout.connect(tick)
    timer.start()
    app._ux13_answerer = timer  # keep it alive


def scenario(name: str, app, window, controller, work: Path) -> None:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication

    def later(ms: int, step) -> None:
        QTimer.singleShot(ms, step)

    def leave(step) -> None:
        mark_quit()
        step()

    if name == "a_close":
        leave(window.close)
    elif name == "b_dirty_discard":
        load_small_table(controller, work)
        controller._dirty = True
        answer_dialogs(app)
        leave(window.close)
    elif name == "c_exit_command":
        # the ribbon's Quit button runs this command (Main.qml: app.quit -> executeCommand("quit"))
        leave(lambda: controller.executeCommand("quit"))
    elif name == "d_large_query":
        import store_sweep as sweep
        from PySide6.QtWidgets import QMessageBox

        from analytics_studio import file_import
        from analytics_studio.controller import StudioController

        path = work / "large.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(sweep.HEADERS)
            writer.writerows(sweep.rows() * (LARGE_ROWS // sweep.ROWS))
        controller._effective_app_data_dir = lambda: str(work)  # type: ignore[method-assign]

        class LargeDialog:
            def __init__(self, source, **_kwargs) -> None:
                self.candidate = None
                self.selected_action = "load"
                self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                      "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

            def exec(self) -> int:
                return 1

        with patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
            assert controller._import_file_path(path) is True
            deadline = time.monotonic() + 120
            while controller._large_import_job is not None:
                assert time.monotonic() < deadline, "the large import did not end"
                app.processEvents()
                time.sleep(0.01)
        assert controller._store_tables_loaded(), "the 100,000-row table did not go to the store"
        controller.setActivePage(0)
        controller.create_measure("Total", "SUM(sales[Amount])")
        sweep.add(controller, "matrix", [("Rows", "Region"), ("Columns", "Product"), ("Values", "Amount")])
        controller._refresh_report()
        # read the matrix as QML does, and quit the moment the store starts answering it (the question is still running)
        deadline = time.monotonic() + 20
        while not controller.storeCalculating and time.monotonic() < deadline:
            controller.visualMatrixData("v")
            app.processEvents()
            time.sleep(0.002)
        answer_dialogs(app)  # the new measure and matrix make the project changed: Quit asks to save, the user answers Don't Save
        print("large table loaded; matrix added; store calculating:", bool(controller.storeCalculating), flush=True)
        leave(lambda: controller.executeCommand("quit"))
    elif name == "e_power_query":
        load_small_table(controller, work)
        answer_dialogs(app)

        def open_editor() -> None:
            controller.power_query_m_editor_dialog()  # runs the window's own event loop until it is closed

        def end() -> None:
            print("top-level widgets open:", [type(w).__name__ for w in QApplication.topLevelWidgets() if w.isVisible()],
                  flush=True)
            leave(lambda: controller.executeCommand("quit"))

        later(2500, end)
        open_editor()
    elif name == "e_modal_dialog":
        controller._dirty = True  # Quit then asks 'Save changes?' and waits for an answer: that question is the open modal dialog

        def end() -> None:
            print("modal widget open:", type(app.activeModalWidget()).__name__, flush=True)
            leave(QApplication.quit)

        later(1500, end)
        controller.executeCommand("quit")
    elif name == "f_new":
        load_small_table(controller, work)
        answer_dialogs(app)  # the table makes the project changed: File > New asks to save first, the user answers Don't Save
        controller.new_project_dialog()
        leave(lambda: controller.executeCommand("quit"))
    elif name == "f_open_second":
        load_small_table(controller, work)
        second = work / "second.npa"
        assert controller._save_to(second), "the second project was not saved"
        controller.new_project_dialog()
        assert controller.open_project_path(second), "the second project did not open"
        leave(lambda: controller.executeCommand("quit"))
    else:
        raise SystemExit(f"unknown path {name}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in PATHS:
        print(__doc__)
        return 2
    name = sys.argv[1]
    work = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.mkdtemp(prefix="ux13_quit_"))
    work.mkdir(parents=True, exist_ok=True)
    sys.argv = ["analytics_studio", "--drive", "--drive-socket", f"ux13q{int(time.time()) % 100000}x{name}",
                "--drive-owner", str(os.getppid())]

    import analytics_studio.main as entry
    from analytics_studio.drive import server

    if name == "h_qml_fails":
        broken = work / "Broken.qml"
        broken.write_text("import QtQuick\nItem { this is not qml }\n", encoding="utf-8")
        real_component = entry.QQmlComponent

        class BrokenComponent(real_component):
            def loadUrl(self, url, *args):  # noqa: N802
                from PySide6.QtCore import QUrl

                return super().loadUrl(QUrl.fromLocalFile(str(broken)), *args)

        entry.QQmlComponent = BrokenComponent
    else:
        real_start = server.start_driver

        def start_with_scenario(app, window, controller, socket_name):
            driver = real_start(app, window, controller, socket_name)
            from PySide6.QtCore import QTimer

            QTimer.singleShot(START_DELAY_MS, lambda: scenario(name, app, window, controller, work))
            return driver

        server.start_driver = start_with_scenario
    return entry.main()


if __name__ == "__main__":
    raise SystemExit(main())
