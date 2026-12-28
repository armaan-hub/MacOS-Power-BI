"""UX21.B2 OI-448: the column profile is asked for by the Data page only while it is shown.

Expected values: plain Python on the synthetic rows.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from analytics_studio import file_import
from analytics_studio.controller import StudioController
from analytics_studio.store import duck_store
from tests.test_controller_store_remove_column_menu import Window  # noqa: F401
from tests.test_controller_store_remove_column import no_blocking_dialogs, qapp  # noqa: F401

ROWS = 2_000


def test_a_load_in_report_view_asks_no_profile(qapp: QApplication, tmp_path: Path) -> None:
    path = tmp_path / "big.csv"
    path.write_text("Id,Region\n" + "".join(f"{i},R{i % 4}\n" for i in range(ROWS)), encoding="utf-8")
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    (tmp_path / "appdata").mkdir()
    window = Window(controller)
    controller.setCurrentView("Report")
    window.process()

    class LargeDialog:  # the Load button of the large-file preview
        def __init__(self, source, **_kwargs) -> None:
            self.candidate = None
            self.selected_action = "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

        def exec(self) -> int:
            return 1

    seen: list[str] = []
    original = duck_store._validate_select

    def counting(cursor, sql):
        if threading.current_thread() is threading.main_thread() and ("__pv_c" in sql or "COUNT(*) >= " in sql):
            seen.append(sql)
        return original(cursor, sql)

    with patch.object(duck_store, "_validate_select", counting), \
            patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(type(controller), "_run_store_summary_dialog", lambda self, candidate: None):
        assert controller._import_file_path(path) is True
        deadline = time.monotonic() + 60
        while controller._large_import_job is not None:
            assert time.monotonic() < deadline, controller.statusMessage
            qapp.processEvents()
            time.sleep(0.01)
        window.process()
        assert controller.currentView == "Report"
        print(f"profile statements in Report view: {len(seen)}")
        assert seen == []

        controller.setCurrentView("Data")
        page = window.window.findChild(QObject, "dataPage")
        assert window.wait_until(lambda: seen and page.property("activeColumnProfile"))
    shown = page.property("activeColumnProfile")
    shown = shown.toVariant() if hasattr(shown, "toVariant") else shown
    assert (shown["rowCount"], shown["distinctCount"]) == (ROWS, ROWS)  # the first column, Id
    window.close()
    controller._close_project_store()


def test_a_type_change_and_a_refresh_made_while_the_page_is_hidden_show_on_return(qapp: QApplication, tmp_path: Path) -> None:
    """UX28.A3 OI-502. N = 1.2, 1.4, 2.0: three distinct decimals, two distinct whole numbers (1 and 2)."""
    path = tmp_path / "small.csv"
    path.write_text("N\n1.2\n1.4\n2.0\n", encoding="utf-8")
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")  # type: ignore[method-assign]
    (tmp_path / "appdata").mkdir()
    window = Window(controller)
    assert controller._commit_import(path, file_import.parse_file(path)), controller.statusMessage

    def shown() -> tuple:
        value = window.window.findChild(QObject, "dataPage").property("activeColumnProfile")
        value = value.toVariant() if hasattr(value, "toVariant") else value
        return value.get("rowCount"), value.get("distinctCount")

    def go(view: str) -> None:
        controller.setCurrentView(view)
        window.process()

    go("Data")
    assert window.wait_until(lambda: shown() == (3, 3)), shown()
    go("Report")
    assert controller.setColumnType("N", "whole_number"), controller.statusMessage
    window.process()
    go("Data")
    assert window.wait_until(lambda: shown() == (3, 2)), shown()
    go("Report")
    path.write_text("N\n1.2\n1.4\n2.0\n5.0\n7.0\n", encoding="utf-8")
    controller.refresh_all_sources()
    window.process()
    go("Data")
    assert window.wait_until(lambda: shown() == (5, 4)), shown()
    window.close()
