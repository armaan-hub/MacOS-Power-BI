"""UX27.B3 OI-724: a new folder, JSON, XML or web import does not read "1_000" as a number, as CSV and Excel (OI-570)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import folder_import_dialog, web_import, web_import_dialog
from analytics_studio.file_import import parse_file
from analytics_studio.folder_import import parse_folder
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.power_query_values import PowerQueryCellError

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401

FILES = {
    "json": '[{"u":"1_000","k":1},{"u":"2","k":2}]',
    "xml": "<r><i><u>1_000</u><k>1</k></i><i><u>2</u><k>2</k></i></r>",
    "folder": "u,k\n1_000,1\n2,2\n",
    "web": '[{"u":"1_000","k":1},{"u":"2","k":2}]',
}
URL = "https://example.invalid/t.json"


def wait(ready):
    for _ in range(1000):
        if ready():
            return
        QApplication.processEvents()
        QApplication.instance().thread().msleep(5)
    raise AssertionError("the dialog did not get ready")


def import_new(controller, tmp_path, monkeypatch, kind):
    """Through the import window of each kind, fed by a local file or a fixed response (no network)."""
    if kind in ("json", "xml"):
        path = tmp_path / f"t.{kind}"
        path.write_text(FILES[kind])
        window = FileImportPreviewDialog(path, replacing=False)
        wait(lambda: window._preview_candidate is not None)
        window.transform_button.click()
        assert controller._commit_import(path, window.candidate), controller.statusMessage
    elif kind == "folder":
        folder = tmp_path / "in"
        folder.mkdir()
        (folder / "a.csv").write_text(FILES[kind])

        def drive(window):
            wait(lambda: window._files and window._active_discovery_id is None and not window._file_refresh_timer.isActive())
            window._preview_combined()
            wait(lambda: window._candidate is not None)
            window._accept_candidate("load")
            return window.result()

        monkeypatch.setattr(folder_import_dialog.FolderImportDialog, "exec", drive)
        assert controller.import_folder_path(folder), controller.statusMessage
    else:
        payload = web_import.WebPayload(URL, URL, "application/json", None, FILES[kind].encode())
        for module in (web_import, web_import_dialog):
            monkeypatch.setattr(module, "fetch_web_payload", lambda *args, **kwargs: payload)

        def drive(window):
            window.url_edit.setText(URL)
            window._connect()
            window._accept_import("load")
            return window.result()

        monkeypatch.setattr(web_import_dialog.WebImportDialog, "exec", drive)
        assert controller._import_web_dialog(), controller.statusMessage


@pytest.mark.parametrize("kind", list(FILES))
def test_a_new_import_keeps_the_column_as_text_and_change_type_gives_an_error(studio, tmp_path, monkeypatch, kind):
    controller = studio()
    import_new(controller, tmp_path, monkeypatch, kind)
    assert controller._project["model"]["tables"][-1]["column_types"]["u"] == "text"

    def then(dialog):
        add(dialog, {"op": "convert_type", "column": "u", "type": "whole_number"})
        cells = [row["u"] for row in dialog._preview_candidate.rows]
        assert isinstance(cells[0], PowerQueryCellError) and cells[1] == 2, cells

    edit(controller, then)
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert [row["u"] for row in again._loaded_candidates[again._active_source_id].rows] == [None, 2]  # an error loads blank


@pytest.mark.parametrize("kind", ["json", "xml", "folder"])
def test_a_source_saved_without_the_option_reads_as_before(studio, tmp_path, kind):
    controller = studio()
    if kind == "folder":
        path = tmp_path / "in"
        path.mkdir()
        (path / "a.csv").write_text(FILES[kind])
        parsed = parse_folder(path)
    else:
        path = tmp_path / f"t.{kind}"
        path.write_text(FILES[kind])
        parsed = parse_file(path, {})
    assert controller._commit_import(path, parsed), controller.statusMessage
    assert controller._project["model"]["tables"][-1]["column_types"]["u"] != "text"  # "1_000" is read as before
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    assert "power_bi_numbers" not in saved.read_text()


def test_importing_a_saved_web_source_again_keeps_its_reading(studio, tmp_path, monkeypatch):
    payload = web_import.WebPayload(URL, URL, "application/json", None, FILES["web"].encode())
    controller = studio()
    old = web_import.parse_web_payload(payload, {"resource_type": "json", "json_path": []})
    assert controller._commit_web_import({"url": URL}, old), controller.statusMessage
    import_new(controller, tmp_path, monkeypatch, "web")
    assert len(controller._project["data_sources"]) == 1
    assert controller._project["model"]["tables"][-1]["column_types"]["u"] != "text"
