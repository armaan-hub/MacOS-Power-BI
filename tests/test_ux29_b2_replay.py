"""UX29.B2 OI-728, OI-689, OI-657: Close & Apply replays a changed query once. The saved steps (the baseline) are
replayed only when a later query of the same session reads them. Real editor; expected cells are plain Python."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import controller as controller_module
from analytics_studio import file_import, local_table_dialogs

ROWS = 40
OPTIONS = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
SOURCE = [{"t": f"G{i % 5}", "n": i} for i in range(2 * ROWS)]  # left is the first half, right the second


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def studio(tmp_path, monkeypatch, app):
    """Two CSV files (left, right) and their saved Append query."""
    controller = controller_module.StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "app")
    for name, first in (("left", 0), ("right", ROWS)):
        path = tmp_path / f"{name}.csv"
        path.write_text("t,n\n" + "".join(f"{r['t']},{r['n']}\n" for r in SOURCE[first:first + ROWS]))
        assert controller._commit_import(path, file_import.parse_file(path, dict(OPTIONS)))

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    return controller


def query_id(controller, prefix):
    return next(str(s["id"]) for s in controller._project["data_sources"]
                if str(s.get("query_name") or s.get("name")).startswith(prefix))


def show(dialog, prefix):
    names = [dialog._query_states[i]["name"] for i in dialog._query_order]
    dialog.query_list.setCurrentRow(next(i for i, n in enumerate(names) if n.startswith(prefix)))


def session(controller, monkeypatch, edits, finish="apply_button"):
    """Transform data with ``edits`` as (query name prefix, step), then Close & Apply (or Cancel). Returns
    (the dialog's answer, the apply_transformations calls made by Close & Apply as (rows, steps))."""
    calls: list[tuple[int, int]] = []
    real = controller_module.apply_transformations

    def counted(candidate, steps, *args, **kwargs):
        calls.append((len(candidate.rows), len(steps)))
        return real(candidate, steps, *args, **kwargs)

    def run(dialog):
        dialog.show()
        for prefix, step in edits:
            show(dialog, prefix)
            assert dialog._add_step(dict(step)), dialog.error_label.text()
        monkeypatch.setattr(controller_module, "apply_transformations", counted)
        if finish == "apply_button":
            dialog.apply_button.click()
        else:
            dialog.reject()
        return dialog.result()

    assert controller.selectTable(query_id(controller, "left"))
    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    answer = controller.transform_data_dialog()
    monkeypatch.setattr(controller_module, "apply_transformations", real)
    return answer, calls


def cells(controller, prefix):
    return controller._loaded_candidates[query_id(controller, prefix)].rows


def shown(rows, *columns):
    """Cells as text: an import keeps the file's text until a step reads it."""
    return [tuple(str(r[c]) for c in columns) for r in rows]


def plain(rows):
    return [(r["t"], str(r["n"])) for r in rows]


def doubled(rows):
    return [(r["t"], str(r["n"]), str(2 * r["n"])) for r in rows]


def custom(expression="[n] * 2"):
    return {"op": "add_custom_column", "name": "C", "expression": expression}


STEPS = {
    "custom": (custom(), lambda rows: [(r["t"], r["n"], str(2 * r["n"])) for r in rows]),
    "sort": ({"op": "sort_rows", "column": "n", "direction": "desc"},
             lambda rows: [(r["t"], r["n"]) for r in sorted(rows, key=lambda r: -r["n"])]),
    "filter": ({"op": "filter_rows", "column": "n", "operator": "greater_than", "value": "30"},
               lambda rows: [(r["t"], r["n"]) for r in rows if r["n"] > 30]),
    "duplicates": ({"op": "remove_duplicates", "columns": ["t"]},
                   lambda rows: [(r["t"], r["n"]) for r in rows[:5]]),
    "change_type": ({"op": "convert_type", "column": "n", "type": "text"},
                    lambda rows: [(r["t"], str(r["n"])) for r in rows]),
    "unpivot": ({"op": "unpivot_columns", "columns": ["n"], "attribute_name": "A", "value_name": "V"},
                lambda rows: [(r["t"], "n", r["n"]) for r in rows]),
}


@pytest.mark.parametrize("name", list(STEPS))
def test_close_and_apply_replays_the_changed_query_once(studio, monkeypatch, name):
    step, expected = STEPS[name]
    applied, calls = session(studio, monkeypatch, [("Append", step)])
    assert applied, studio.statusMessage
    assert [rows for rows, _steps in calls if rows == 2 * ROWS] == [2 * ROWS], calls
    headers = studio._loaded_candidates[query_id(studio, "Append")].headers
    assert shown(cells(studio, "Append"), *headers) == [tuple(map(str, row)) for row in expected(SOURCE)]
    assert shown(cells(studio, "left"), "t", "n") == plain(SOURCE[:ROWS])


KEEP = {"op": "filter_rows", "column": "n", "operator": "greater_than", "value": "9"}


def test_a_parent_and_its_append_edited_together_are_refused_as_before(studio, monkeypatch):
    applied, _calls = session(studio, monkeypatch, [("left", KEEP), ("Append", custom())])
    assert not applied
    assert studio.statusMessage.startswith("Apply transformations to dependent queries one at a time")
    assert shown(cells(studio, "Append"), "t", "n") == plain(SOURCE)


def test_a_parent_edited_alone_rebuilds_its_append(studio, monkeypatch):
    applied, _calls = session(studio, monkeypatch, [("left", KEEP)])
    assert applied, studio.statusMessage
    expected = [r for r in SOURCE if r["n"] > 9 or r["n"] >= ROWS]
    assert shown(cells(studio, "Append"), "t", "n") == plain(expected)
    assert shown(cells(studio, "left"), "t", "n") == plain([r for r in SOURCE[:ROWS] if r["n"] > 9])


def test_two_edits_of_one_query(studio, monkeypatch):
    applied, _calls = session(studio, monkeypatch, [
        ("Append", custom()), ("Append", {"op": "keep_top_rows", "count": 3})])
    assert applied, studio.statusMessage
    assert shown(cells(studio, "Append"), "t", "n", "C") == doubled(SOURCE[:3])


def test_cancel_keeps_the_saved_cells(studio, monkeypatch):
    applied, calls = session(studio, monkeypatch, [("Append", custom())], finish="reject")
    assert not applied and not calls
    assert shown(cells(studio, "Append"), "t", "n") == plain(SOURCE)


def test_a_step_removed_again_changes_nothing(studio, monkeypatch):
    def run(dialog):
        dialog.show()
        show(dialog, "Append")
        assert dialog._add_step(custom()), dialog.error_label.text()
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        dialog._remove_step()
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    assert studio.transform_data_dialog(), studio.statusMessage
    rows = cells(studio, "Append")
    assert list(rows[0]) == ["t", "n"] and shown(rows, "t", "n") == plain(SOURCE)
