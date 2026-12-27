"""UX25.B4 OI-642: Change Type on text true/false of a JSON, XML, folder or web import gives 1 and 0 (saved Power BI
answer tests/pq_change_type_answers.json c0603). Every writer of a step marks it ``cells: power_bi`` (UX25.B2)."""
from __future__ import annotations

import pytest

from analytics_studio.file_import import parse_file
from analytics_studio.folder_import import parse_folder
from analytics_studio.web_import import WebPayload, parse_web_payload
from analytics_studio.import_preview_dialog import FileImportPreviewDialog

from tests.test_ux25_b2_writers import add, app, column, edit, studio, to  # noqa: F401

FILES = {
    "json": '[{"f":"true","k":1},{"f":"false","k":2},{"f":"true","k":3}]',
    "xml": "<r><i><f>true</f><k>1</k></i><i><f>false</f><k>2</k></i><i><f>true</f><k>3</k></i></r>",
}


@pytest.mark.parametrize("kind", list(FILES))
def test_change_type_of_text_true_false_gives_one_and_zero(studio, tmp_path, kind):
    path = tmp_path / f"t.{kind}"
    path.write_text(FILES[kind])
    dialog = FileImportPreviewDialog(path, False)
    options = dict(dialog._base_options)
    dialog.deleteLater()
    controller = studio()
    assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    table = controller._project["model"]["tables"][0]
    assert table["column_types"]["f"] == "boolean", table["column_types"]
    edit(controller, lambda editor: add(editor, to("f", "whole_number")))
    assert column(controller, "f") == [1, 0, 1]
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert column(again, "f") == [1, 0, 1]


@pytest.mark.parametrize("kind", ["json", "xml", "folder", "web json"])
def test_the_report_views_change_type_of_text_true_false_gives_one_and_zero(studio, tmp_path, monkeypatch, kind):
    controller = studio()
    if kind in ("json", "xml"):
        path = tmp_path / f"t.{kind}"
        path.write_text(FILES[kind])
        dialog = FileImportPreviewDialog(path, False)
        options = dict(dialog._base_options)
        dialog.deleteLater()
        assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    elif kind == "folder":
        folder = tmp_path / "in"
        folder.mkdir()
        (folder / "a.csv").write_text("f,k\ntrue,1\nfalse,2\ntrue,3\n")
        assert controller._commit_import(folder, parse_folder(folder)), controller.statusMessage
    else:
        options = {"resource_type": "json", "json_path": []}
        url = "https://example.invalid/t.json"
        payload = WebPayload(url, url, "application/json", None, FILES["json"].encode())
        monkeypatch.setattr("analytics_studio.web_import.fetch_web_payload", lambda *args, **kwargs: payload)
        parsed = parse_web_payload(payload, options)
        assert controller._commit_web_import({"url": url}, parsed), controller.statusMessage
    types = controller._project["model"]["tables"][0]["column_types"]
    assert types["f"] == "boolean", types
    assert controller.setColumnType("f", "whole_number"), controller.statusMessage
    assert column(controller, "f") == [1, 0, 1]
