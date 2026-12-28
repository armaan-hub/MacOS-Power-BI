"""UX26.B3 OI-656: Close & Apply does not replay the previewed steps again, and never hands over a stale table."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog

ROWS = [(" b ", "3"), ("a", "1"), (" c", ""), ("a ", "2"), ("", "4")] * 400


@pytest.fixture()
def dialog():
    app = QApplication.instance() or QApplication([])
    source = ImportCandidate(kind="csv", headers=["t", "n"], rows=[{"t": t, "n": n} for t, n in ROWS],
                             options={}, notices=[], source_id="s")
    box = TransformDataDialog(source, query_name="Q")
    yield box
    box.deleteLater()
    app.processEvents()


def _count(monkeypatch):
    seen = []
    real = local_table_dialogs.apply_transformations
    monkeypatch.setattr(local_table_dialogs, "apply_transformations",
                        lambda *a, **k: seen.append(a[1]) or real(*a, **k))
    return seen


def _apply(box):
    box._accept_candidate()
    assert box.result() == QDialog.DialogCode.Accepted, box.error_label.text()
    query = next(iter(box.accepted_queries.values()))
    return [(row["t"], row["n"]) for row in query["candidate"].rows]


TRIM = {"op": "trim_text", "column": "t"}
UPPER = {"op": "uppercase_text", "column": "t"}
SORT = {"op": "sort_rows", "column": "t", "direction": "asc"}


def test_apply_takes_the_replayed_preview_without_a_replay(dialog, monkeypatch):
    assert dialog._add_step(dict(TRIM))
    assert dialog._add_step(dict(UPPER))
    seen = _count(monkeypatch)
    assert _apply(dialog) == [(t.strip().upper(), n) for t, n in ROWS]
    assert seen == []


@pytest.mark.parametrize("change", ["earlier step deleted", "step moved", "undo", "last step edited"])
def test_after_a_change_the_cells_are_those_of_the_steps_as_they_are(dialog, change):
    assert dialog._add_step(dict(UPPER))
    assert dialog._add_step(dict(TRIM))
    expected = [(t.strip().upper(), n) for t, n in ROWS]
    if change == "earlier step deleted":
        dialog._select_step_row(0)
        dialog._remove_step()
        expected = [(t.strip(), n) for t, n in ROWS]
    elif change == "step moved":
        dialog._select_step_row(1)
        dialog._move_step(-1)
    elif change == "undo":
        dialog._select_step_row(1)
        dialog._remove_step()
        expected = [(t.upper(), n) for t, n in ROWS]
    else:
        assert dialog._add_step(dict(SORT))
        expected = sorted(expected, key=lambda pair: pair[0])
    assert _apply(dialog) == expected


@pytest.mark.parametrize("what", ["steps", "preview", "source", "parameters", "types"])
def test_a_kept_table_is_not_used_once_anything_it_read_changed(dialog, monkeypatch, what):
    assert dialog._add_step(dict(TRIM))
    dialog._save_active_query_state()
    query_id = dialog._active_query_id
    state = dialog._query_states[query_id]
    assert dialog._replayed_preview(query_id, state["steps"]) is state["preview_candidate"]
    steps = state["steps"]
    if what == "steps":
        steps = [dict(UPPER)]
    elif what == "preview":
        state["preview_candidate"] = ImportCandidate(
            kind="csv", headers=["t", "n"], rows=[], options={}, notices=[], source_id="s")
    elif what == "source":
        state["source_candidate"] = ImportCandidate(
            kind="csv", headers=["t", "n"], rows=[{"t": "x", "n": "1"}], options={}, notices=[], source_id="s")
    elif what == "parameters":
        dialog._query_parameters = [{"name": "P", "type": "text", "current_value": "v", "description": ""}]
    else:
        state["source_column_types"] = {"t": "text", "n": "whole_number"}
    assert dialog._replayed_preview(query_id, steps) is None
