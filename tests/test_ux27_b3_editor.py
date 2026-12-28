"""UX27.B3 OI-722 to OI-724: the Append step of the Advanced Editor, the XML preview after a sort, typed text of imports."""

from __future__ import annotations

import pytest

from analytics_studio import local_table_dialogs as d
from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401  (fixtures)
from tests.test_ux25_b3_combine import accept, load, select


def _append(studio, tmp_path, monkeypatch, left, right):
    monkeypatch.setattr(d.AppendQueriesDialog, "exec", accept)
    controller = studio()
    load(controller, tmp_path, "left", "v\n" + "".join(f"{v}\n" for v in left))
    load(controller, tmp_path, "right", "v\n" + "".join(f"{v}\n" for v in right))
    assert controller.append_queries_dialog(), controller.statusMessage
    return controller, next(s for s in controller._project["data_sources"] if s.get("kind") == "query")


def _advanced_skip(monkeypatch, count):
    def fill(editor):
        body, name = editor.editor.toPlainText().rsplit("\nin\n", 1)
        editor.editor.setPlainText(f"{body},\n    Ranged = Table.Skip({name.strip()}, {count})\nin\n    Ranged")
        editor._accept_query()
        return editor.result()

    monkeypatch.setattr(d.PowerQueryMEditorDialog, "exec", fill)


def test_an_advanced_editor_step_on_an_append_applies(studio, tmp_path, monkeypatch):
    left, right = list(range(80)), list(range(80, 160))
    controller, source = _append(studio, tmp_path, monkeypatch, left, right)
    _advanced_skip(monkeypatch, 10)

    def then(dialog):
        select(dialog, source["name"])
        dialog._open_advanced_editor()

    edit(controller, then)
    rows = controller._loaded_candidates[str(source["id"])].rows
    assert [row["v"] for row in rows] == (left + right)[10:]


def test_it_is_still_refused_when_the_source_file_really_changed(studio, tmp_path, monkeypatch):
    controller, _ = _append(studio, tmp_path, monkeypatch, range(20), range(20, 40))
    parent = next(s for s in controller._project["data_sources"] if s.get("name", "").startswith("left"))

    def drive(dialog):
        select(dialog, "left")
        add(dialog, {"op": "remove_top_rows", "count": 5})
        (tmp_path / "left.csv").write_text("v\n999\n")
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(d.TransformDataDialog, "exec", drive)
    assert not controller.transform_data_dialog()
    assert "changed during the Power Query session" in controller.statusMessage
