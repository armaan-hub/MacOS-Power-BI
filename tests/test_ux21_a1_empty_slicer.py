"""UX21.A1 OI-436: a slicer on a CSV column without any value lists (Blank) on a large table, as a small one does."""
from __future__ import annotations

import time
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import file_import
from analytics_studio.controller import StudioController
from test_ux11_store_relationship import LargeDialog, pump

# the shape of ux19_data/checklist/big.csv: an id, a date/time, a column without one value, a text
ROWS = [["Id", "Stamp", "Empty", "Region"],
        *[[str(i), f"2025-01-{1 + i % 28:02d} 08:00:00", "", "NS"[i % 2]] for i in range(900)]]


def test_a_slicer_on_an_empty_column(tmp_path):
    app = QApplication.instance() or QApplication(["ux21.a1"])
    path = tmp_path / "big.csv"
    path.write_text("".join(",".join(row) + "\n" for row in ROWS))
    found = []
    for large in (False, True):
        controller = StudioController()
        folder = tmp_path / str(large)
        folder.mkdir()
        controller._effective_app_data_dir = lambda folder=folder: str(folder)  # type: ignore[method-assign]
        if large:
            with patch.object(file_import, "MAX_DATA_ROWS", 500), \
                    patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
                    patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                    patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
                assert controller._import_file_path(path) is True
                while controller._large_import_job is not None:
                    app.processEvents()
                    time.sleep(0.01)
        else:
            assert controller._commit_import(path, file_import.parse_file(path))
        controller.add_visual("slicer", "v", 20, 20, 300, 400)
        controller.selectVisual("v")
        controller.add_field_to_well("Fields", "Empty")
        items = pump(app, controller, lambda c: c.slicerItems("v", ""))
        kind = controller._model_column_type(controller._active_model_table_id(), "Empty")
        found.append(([i["label"] for i in items], kind, controller.statusMessage))
    assert found[0][0] == [""] and found[1][0] == [""], found  # the getter spells the blank entry ""
