"""UX29.B3 OI-768: a saved query whose step no longer runs (source column renamed) can be repaired in Transform data.

Expected rows are plain Python on the source rows."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import openpyxl
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio import file_import, local_table_dialogs
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import TransformationError

_APP = QApplication.instance() or QApplication([])
ROWS = [["a", "x1"], ["b", "y2"]]


def _controller(tmp_path: Path, name: str) -> StudioController:
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / name)
    return controller


def _write(path: Path, first: str) -> None:
    path.write_text(f"{first},k\n" + "".join(",".join(row) + "\n" for row in ROWS))


def _session(monkeypatch, controller: StudioController, drive) -> None:
    def run(dialog):
        drive(dialog)
        result = dialog.result()
        dialog.hide()  # a dialog a test only looked at is not left on screen
        return result

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    controller.transform_data_dialog()


def _select(dialog, name_part: str) -> str:
    query_id = next(i for i in dialog._query_order if name_part in dialog._query_states[i]["name"])
    dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
    return query_id


@pytest.mark.parametrize("broken", [["uppercase_text"], ["trim_text", "uppercase_text"]])
def test_a_broken_saved_step_can_be_removed(tmp_path: Path, monkeypatch, broken: list[str]) -> None:
    for box in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, box, lambda *a, **k: None)
    source = tmp_path / "src.csv"
    _write(source, "v")
    first = _controller(tmp_path, "one")
    assert first._commit_import(source, file_import.parse_file(source, {})), first.statusMessage
    base = first._active_source_id

    def make_reference(dialog):
        dialog._create_reference_query()
        for step in [{"op": op, "column": "v"} for op in broken] + [{"op": "uppercase_text", "column": "k"}]:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()

    _session(monkeypatch, first, make_reference)
    query_id = str(next(s for s in first._project["data_sources"] if s.get("kind") == "query")["id"])
    assert first.selectTable(base), first.statusMessage
    project = tmp_path / "p.npa"
    assert first._save_to(project), first.statusMessage
    _write(source, "w")  # the source column is renamed

    controller = _controller(tmp_path, "two")
    assert controller.open_project_path(project), controller.statusMessage
    assert controller.selectTable(base), controller.statusMessage
    saved = next(s for s in controller._project["data_sources"] if s["id"] == query_id)["transform_steps"]

    def repair(dialog):
        dialog.show()
        _select(dialog, str(dialog._query_states[query_id]["name"]))
        assert dialog._query_states[query_id]["is_unavailable"]
        assert dialog.steps_panel.isEnabled()
        assert not dialog.ribbon_tabs.isEnabled() and not dialog.editor_panel.isEnabled()
        for left in range(len(broken) - 1, -1, -1):
            dialog._select_step_row(next(r for r, s in enumerate(dialog._steps) if s["column"] == "v"))
            dialog._remove_step()
            assert not dialog._query_states[query_id]["is_unavailable"], dialog.error_label.text()
            assert dialog.ribbon_tabs.isEnabled() and dialog.editor_panel.isEnabled()
            if left:  # a step still fails: nothing is applied
                dialog.apply_button.click()
                assert dialog.result() != QDialog.DialogCode.Accepted
                assert "has an error" in dialog.error_label.text(), dialog.error_label.text()
                assert next(s for s in controller._project["data_sources"] if s["id"] == query_id)["transform_steps"] == saved
        assert [s["column"] for s in dialog._steps] == ["k"]
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()

    _session(monkeypatch, controller, repair)
    assert saved != next(s for s in controller._project["data_sources"] if s["id"] == query_id)["transform_steps"]
    table = controller._loaded_candidates[query_id]
    assert [[row[h] for h in table.headers] for row in table.rows] == [[v, k.upper()] for v, k in ROWS]


# UX30.B1: the plain Load source (CSV, Excel) and the query with a failed calculated column
def _source_file(path: Path, first: str) -> None:
    if path.suffix == ".xlsx":
        book = openpyxl.Workbook()
        for row in [[first, "k"], *ROWS]:
            book.active.append(row)
        book.save(path)
        book.close()
    else:
        _write(path, first)


def _cells(controller: StudioController, source_id: str) -> list[list]:
    table = controller._loaded_candidates[source_id]
    return [[row[h] for h in table.headers] for row in table.rows]


def _quiet(monkeypatch) -> None:
    for box in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, box, lambda *a, **k: None)


def _load(controller: StudioController, path: Path) -> str:
    assert controller._commit_import(path, file_import.parse_file(path, {})), controller.statusMessage
    return str(controller._active_source_id)


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_plain_load_source_that_is_not_active_is_repaired(tmp_path: Path, monkeypatch, suffix: str) -> None:
    _quiet(monkeypatch)
    source, other = tmp_path / f"src{suffix}", tmp_path / "other.csv"
    _source_file(source, "v")
    _write(other, "o")
    first = _controller(tmp_path, "one")
    broken_id = _load(first, source)

    def add_steps(dialog):
        for column in ("v", "k"):
            assert dialog._add_step({"op": "uppercase_text", "column": column}), dialog.error_label.text()
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()

    _session(monkeypatch, first, add_steps)
    other_id = _load(first, other)
    project = tmp_path / "p.npa"
    assert first._save_to(project), first.statusMessage
    _source_file(source, "w")  # the source column is renamed

    controller = _controller(tmp_path, "two")
    assert controller.open_project_path(project), controller.statusMessage
    assert controller.selectTable(other_id), controller.statusMessage
    beside = _cells(controller, other_id)
    before = deepcopy(controller._project["data_sources"])

    def remove_step(dialog):
        dialog.show()
        dialog.query_list.setCurrentRow(dialog._query_order.index(broken_id))
        assert dialog._query_states[broken_id]["is_unavailable"]
        assert dialog.steps_panel.isEnabled() and not dialog.ribbon_tabs.isEnabled()
        dialog._select_step_row(next(r for r, s in enumerate(dialog._steps) if s.get("column") == "v"
                                     and s["op"] == "uppercase_text"))
        dialog._remove_step()
        assert not dialog._query_states[broken_id]["is_unavailable"], dialog.error_label.text()

    _session(monkeypatch, controller, remove_step)  # then Cancel: nothing changes
    assert controller._project["data_sources"] == before

    def repair(dialog):
        remove_step(dialog)
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()

    _session(monkeypatch, controller, repair)
    want = [[v, k.upper()] for v, k in ROWS]
    assert _cells(controller, broken_id) == want, controller.statusMessage
    assert _cells(controller, other_id) == beside
    again_path = tmp_path / "again.npa"
    assert controller._save_to(again_path), controller.statusMessage
    again = _controller(tmp_path, "three")
    assert again.open_project_path(again_path), again.statusMessage
    assert again.selectTable(broken_id), again.statusMessage
    assert _cells(again, broken_id) == want
    assert _cells(again, other_id) == beside


def test_a_failed_calculated_column_keeps_the_step_list_closed(tmp_path: Path, monkeypatch) -> None:
    _quiet(monkeypatch)
    source = tmp_path / "src.csv"
    _write(source, "v")
    first = _controller(tmp_path, "one")
    base = _load(first, source)

    def make_reference(dialog):
        dialog._create_reference_query()
        assert dialog._add_step({"op": "uppercase_text", "column": "k"}), dialog.error_label.text()
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()

    _session(monkeypatch, first, make_reference)
    query_id = str(next(s for s in first._project["data_sources"] if s.get("kind") == "query")["id"])
    assert first.selectTable(query_id), first.statusMessage
    assert first.save_calculated_column("c", "1 + 1") == "", first.statusMessage
    assert first.selectTable(base), first.statusMessage

    def fail(source_id, *args, **kwargs):
        if source_id == query_id:
            raise TransformationError("calculated column failed")
        return apply(source_id, *args, **kwargs)

    apply = first._apply_calculated_columns
    monkeypatch.setattr(first, "_apply_calculated_columns", fail)

    def look(dialog):
        dialog.show()
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        assert dialog._query_states[query_id]["is_unavailable"]
        assert not dialog.steps_panel.isEnabled()

    _session(monkeypatch, first, look)


def test_remove_step_called_directly_on_a_query_that_did_not_load_does_not_raise(monkeypatch) -> None:
    candidate = ImportCandidate("csv", ["v"], [{"v": "a"}], {}, [])
    dialog = local_table_dialogs.TransformDataDialog(candidate, queries=[
        {"id": "a", "name": "A", "candidate": candidate, "source_candidate": candidate, "steps": []},
        {"id": "b", "name": "B", "candidate": ImportCandidate("query", [], [], {}, []), "is_unavailable": True,
         "steps": [{"op": "uppercase_text", "column": "gone"}]},
    ], active_query_id="a")
    dialog.query_list.setCurrentRow(1)
    monkeypatch.setattr(dialog, "_selected_step_index", lambda: 0)
    dialog._remove_step()
    dialog.deleteLater()
