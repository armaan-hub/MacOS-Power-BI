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
SORT = {"op": "sort_rows", "column": "n", "direction": "asc"}
KEEP = {"op": "keep_top_rows", "count": 5}


def _by_n(rows):
    return sorted(rows, key=lambda pair: pair[1])


def _edit_count(box, index, count):
    """What Save in the step's settings does: the form of the selected step, then _update_selected_step."""
    box._select_step_row(index)
    assert box.operation_combo.currentData() == "keep_top_rows"
    box.value_edit.setText(str(count))
    assert box._update_selected_step(), box.error_label.text()


def test_apply_takes_the_replayed_preview_without_a_replay(dialog, monkeypatch):
    assert dialog._add_step(dict(TRIM))
    assert dialog._add_step(dict(UPPER))
    seen = _count(monkeypatch)
    assert _apply(dialog) == [(t.strip().upper(), n) for t, n in ROWS]
    assert seen == []


@pytest.mark.parametrize("change", ["earlier step deleted", "undo"])
def test_after_a_step_is_removed_the_cells_are_those_of_the_steps_left(dialog, change):
    assert dialog._add_step(dict(UPPER))
    assert dialog._add_step(dict(TRIM))
    if change == "earlier step deleted":
        dialog._select_step_row(0)
        expected = [(t.strip(), n) for t, n in ROWS]
    else:
        dialog._select_step_row(1)
        expected = [(t.upper(), n) for t, n in ROWS]
    dialog._remove_step()
    assert _apply(dialog) == expected


def test_after_a_step_is_moved_the_cells_are_those_of_the_new_order(dialog):
    assert dialog._add_step(dict(KEEP))
    assert dialog._add_step(dict(SORT))
    dialog._select_step_row(1)
    dialog._move_step(-1)
    assert _by_n(ROWS)[:5] != _by_n(ROWS[:5])
    assert _apply(dialog) == _by_n(ROWS)[:5]


def test_after_an_earlier_step_is_edited_the_cells_follow(dialog):
    assert dialog._add_step(dict(KEEP))
    assert dialog._add_step(dict(SORT))
    _edit_count(dialog, 0, 3)
    assert _apply(dialog) == _by_n(ROWS[:3])


def test_after_the_last_step_is_edited_the_cells_follow(dialog):
    assert dialog._add_step(dict(SORT))
    assert dialog._add_step(dict(KEEP))
    _edit_count(dialog, 1, 3)
    assert _apply(dialog) == _by_n(ROWS)[:3]


def test_after_a_query_switch_each_query_gets_its_own_cells(dialog, monkeypatch):
    assert dialog._add_step(dict(TRIM))
    first = dialog._active_query_id
    dialog._duplicate_selected_query()
    second = dialog._active_query_id
    assert second != first
    assert dialog._add_step(dict(UPPER))
    dialog.query_list.setCurrentRow(dialog._query_order.index(first))
    assert dialog._active_query_id == first
    seen = _count(monkeypatch)
    dialog._accept_candidate()
    assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()
    cells = {key: [(row["t"], row["n"]) for row in query["candidate"].rows]
             for key, query in dialog.accepted_queries.items()}
    assert cells == {first: [(t.strip(), n) for t, n in ROWS],
                     second: [(t.strip().upper(), n) for t, n in ROWS]}
    # only the query that is not on screen is replayed
    assert [[step["op"] for step in steps] for steps in seen] == [["trim_text", "uppercase_text"]]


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
