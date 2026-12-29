"""UX29.B2 OI-728, OI-689, OI-657: Close & Apply replays a changed query once. The saved steps (the baseline) are
replayed only when a later query of the same session reads them. Real editor; expected cells are plain Python."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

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
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: print("WARNING", a[1:]))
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


def reference(controller, monkeypatch, parent_prefix):
    """The editor's Reference command on a query, then Close & Apply."""
    before = {str(s["id"]) for s in controller._project["data_sources"]}

    def run(dialog):
        dialog.show()
        show(dialog, parent_prefix)
        dialog._create_reference_query()
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    assert controller.transform_data_dialog(), controller.statusMessage
    return next(str(s["id"]) for s in controller._project["data_sources"] if str(s["id"]) not in before)


def rows_of(controller, source_id, *columns):
    return shown(controller._loaded_candidates[source_id].rows, *columns)


def test_a_chain_of_three_follows_an_edited_first_parent(studio, monkeypatch):
    first = reference(studio, monkeypatch, "Append")
    second = reference(studio, monkeypatch, "Append")
    applied, _calls = session(studio, monkeypatch, [("left", KEEP)])
    assert applied, studio.statusMessage
    expected = plain([r for r in SOURCE if r["n"] > 9 or r["n"] >= ROWS])
    assert shown(cells(studio, "Append"), "t", "n") == expected
    assert rows_of(studio, first, "t", "n") == expected
    assert rows_of(studio, second, "t", "n") == expected


def test_a_reference_follows_its_edited_append(studio, monkeypatch):
    child = reference(studio, monkeypatch, "Append")
    applied, calls = session(studio, monkeypatch, [("Append", custom())])
    assert applied, studio.statusMessage
    assert shown(cells(studio, "Append"), "t", "n", "C") == doubled(SOURCE)
    assert rows_of(studio, child, "t", "n", "C") == doubled(SOURCE)


def test_a_new_reference_takes_its_parents_edit_of_the_same_session(studio, monkeypatch):
    def run(dialog):
        dialog.show()
        show(dialog, "Append")
        assert dialog._add_step(custom()), dialog.error_label.text()
        dialog._create_reference_query()
        dialog.apply_button.click()
        return dialog.result()

    before = {str(s["id"]) for s in studio._project["data_sources"]}
    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    assert studio.transform_data_dialog(), studio.statusMessage
    child = next(str(s["id"]) for s in studio._project["data_sources"] if str(s["id"]) not in before)
    assert rows_of(studio, child, "t", "n", "C") == doubled(SOURCE)


def test_a_merge_follows_an_edited_parent(studio, monkeypatch):
    def accept(dialog):
        dialog._key_pair_rows[0]["left"].setCurrentText("n")
        dialog._key_pair_rows[0]["right"].setCurrentText("n")
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", accept)
    assert studio.merge_queries_dialog(), studio.statusMessage
    merge = str(studio._project["data_sources"][-1]["id"])
    applied, _calls = session(studio, monkeypatch, [("left", KEEP)])
    assert applied, studio.statusMessage
    # a left outer join of left (0-39) on right (40-79): every left row, no match
    assert rows_of(studio, merge, "t", "n") == plain([r for r in SOURCE[:ROWS] if r["n"] > 9])


def test_a_calculated_table_follows_its_edited_query(studio, monkeypatch):
    assert studio.save_calculated_table_formula("Uniq", "DISTINCT('left'[n])") == "", studio.statusMessage
    applied, _calls = session(studio, monkeypatch, [("left", KEEP)])
    assert applied, studio.statusMessage
    assert [str(r["n"]) for r in cells(studio, "Uniq")] == [str(r["n"]) for r in SOURCE[:ROWS] if r["n"] > 9]


def test_an_excluded_query_keeps_its_cells_and_takes_its_own_edit(studio, monkeypatch):
    append = query_id(studio, "Append")
    assert studio.setQueryRefreshIncluded(append, False), studio.statusMessage
    applied, _calls = session(studio, monkeypatch, [("Append", custom())])
    assert applied, studio.statusMessage
    assert rows_of(studio, append, "t", "n", "C") == doubled(SOURCE)


def test_a_script_query_keeps_its_cells_when_another_query_changes(studio, monkeypatch):
    script = 'let\n    Source = #table({"k"}, {{"a"}, {"b"}})\nin\n    Source'
    assert studio.create_query_from_script("Scripted", script), studio.statusMessage
    applied, _calls = session(studio, monkeypatch, [("Append", custom())])
    assert applied, studio.statusMessage
    assert shown(cells(studio, "Scripted"), "k") == [("a",), ("b",)]
    assert shown(cells(studio, "Append"), "t", "n", "C") == doubled(SOURCE)


def test_a_changed_parameter_reaches_the_step_that_reads_it(studio, monkeypatch):
    def parameters(low):
        return [{"name": "Low", "type": "whole_number", "current_value": low}]

    def with_parameter(low, add_step):
        def run(dialog):
            dialog.show()
            show(dialog, "Append")
            def manage(manager):
                manager._accepted_parameters = parameters(low)
                return QDialog.DialogCode.Accepted

            monkeypatch.setattr(local_table_dialogs.ManageQueryParametersDialog, "exec", manage)
            dialog._manage_query_parameters()
            if add_step:
                assert dialog._add_step({"op": "filter_rows", "column": "n", "operator": "greater_than",
                                         "parameter": "Low"}), dialog.error_label.text()
            dialog.apply_button.click()
            return dialog.result()

        monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
        assert studio.transform_data_dialog(), studio.statusMessage

    child = reference(studio, monkeypatch, "Append")
    with_parameter("70", True)
    assert shown(cells(studio, "Append"), "t", "n") == plain(SOURCE[71:])
    with_parameter("75", False)
    assert shown(cells(studio, "Append"), "t", "n") == plain(SOURCE[76:])
    assert rows_of(studio, child, "t", "n") == plain(SOURCE[76:])


def break_saved_step(controller):
    append = next(s for s in controller._project["data_sources"] if str(s["id"]) == query_id(controller, "Append"))
    append["transform_steps"] = [*append["transform_steps"], {"op": "remove_column", "column": "gone"}]


def repaired_session(controller, monkeypatch):
    """What the editor hands to Apply after ``custom()`` on the Append, taken before its saved steps break. The
    editor itself cannot repair a query that failed to load (it skips it at Apply), so the commit is called with it."""
    taken: list[tuple[tuple, dict]] = []
    real = controller._commit_transform_session
    monkeypatch.setattr(controller, "_commit_transform_session",
                        lambda *args, **kwargs: (taken.append((args, kwargs)), False)[1])
    session(controller, monkeypatch, [("Append", custom())])
    monkeypatch.setattr(controller, "_commit_transform_session", real)
    break_saved_step(controller)
    args, kwargs = taken[0]
    return real(*args, **kwargs)


def test_a_saved_step_that_no_longer_runs_can_be_repaired(studio, monkeypatch):
    assert repaired_session(studio, monkeypatch), studio.statusMessage
    assert shown(cells(studio, "Append"), "t", "n", "C") == doubled(SOURCE)


def test_a_reader_of_a_broken_query_still_stops_apply_and_names_the_query(studio, monkeypatch):
    reference(studio, monkeypatch, "Append")
    assert not repaired_session(studio, monkeypatch)
    assert studio.statusMessage.startswith("Could not validate the preview for 'Append"), studio.statusMessage
