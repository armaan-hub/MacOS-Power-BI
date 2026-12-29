"""Small and large import of one CSV through the controller, the large one with the options a NEW import writes."""
import sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from analytics_studio import file_import
from analytics_studio.controller import StudioController
from test_ux22_a2_mixed import _import

def settle(app, c):
    end = time.monotonic() + 100
    while c._large_import_job is not None and time.monotonic() < end:
        app.processEvents(); time.sleep(0.01)

def pair(text):
    app = QApplication.instance() or QApplication([])
    d = Path(tempfile.mkdtemp())
    path = d / "sales.csv"
    path.write_text(text)
    def fresh(name):
        c = StudioController(app, QSettings(str(d / f"{name}.ini"), QSettings.Format.IniFormat))
        (d / name).mkdir(); c._effective_app_data_dir = lambda: str(d / name)
        return c
    with patch("analytics_studio.controller.QMessageBox"):
        small = fresh("small"); _import(small, path)
        options = dict(small._loaded_candidates[small._active_source_id].options)
    class LargeDialog:
        def __init__(self, source, **_):
            self.candidate = None; self.selected_action = "load"
            self.large_request = {"path": str(path.resolve()), "kind": "csv", "options": options, "limit_kind": "rows"}
        def exec(self): return 1
    large = fresh("large")
    with patch.object(file_import, "MAX_DATA_ROWS", 3), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda *a: None):
        assert large._import_file_path(path), large.statusMessage
        settle(app, large)
    assert large._store_tables_loaded(), large.statusMessage
    return app, small, large

def column(app, c, name):
    """The cells of a column: the model rows of a small table, the stored rows of a large one."""
    cand = c._loaded_candidates[c._active_source_id]
    if not c._store_tables_loaded():
        return [r[name] for r in cand.rows]
    with cand.session.read_lease() as reader:
        return [r[0] for r in reader.execute(f'SELECT "{name}" FROM "{cand.store_table}" ORDER BY "__rn"')]
