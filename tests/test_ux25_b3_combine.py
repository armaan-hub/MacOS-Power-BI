"""UX25.B3 OI-640, OI-604: merge, append and reference over new imports. A step on one side (Change Type, Unpivot,
Group By, a numeric Replace) leaves values there; the other side's typed cells are read as values too, so the keys
match. Expected values are plain Python on the files below."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401

NEW = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
LEFT = "num,name\n1,a\n2,b\n3,c\n"
RIGHT = "num,qty\n1,10\n2,20\n4,40\n"
STEPS = {
    "change type": {"op": "convert_type", "column": "num", "type": "whole_number"},
    "group by": {"op": "group_by", "columns": ["num"],
                 "aggregations": [{"column": "qty", "operation": "sum", "new_name": "qty"}]},
    "replace": {"op": "replace_value", "column": "num", "value": "4", "replacement": "3", "replacer": "value"},
    "unpivot": {"op": "unpivot_columns", "columns": ["num"], "attribute_name": "A", "value_name": "num"},
}
# plain Python: left outer on num, the matched qty of each left row (num is a whole number column)
QTY = {"change type": {1: 10, 2: 20, 3: None}, "group by": {1: 10, 2: 20, 3: None},
       "replace": {1: 10, 2: 20, 3: 40}, "unpivot": {1: 10, 2: 20, 3: None}}


def load(controller, tmp_path, name, text):
    path = tmp_path / f"{name}.csv"
    path.write_text(text)
    assert controller._commit_import(path, parse_file(path, dict(NEW))), controller.statusMessage


def table(controller, name):
    source = next(s for s in controller._project["data_sources"] if s.get("name", "").startswith(name))
    return controller._loaded_candidates[str(source["id"])]


def number(value):
    return None if value in (None, "") else int(value)


def accept(dialog):
    dialog._accept_query() if hasattr(dialog, "_accept_query") else dialog.accept()
    return QDialog.DialogCode.Accepted


def select(dialog, start):
    names = [dialog._query_states[i]["name"] for i in dialog._query_order]
    dialog.query_list.setCurrentRow(next(i for i, name in enumerate(names) if name.startswith(start)))


@pytest.mark.parametrize("case", list(STEPS))
def test_merge_after_a_step_on_the_right_key_matches(studio, tmp_path, monkeypatch, case) -> None:
    controller = studio()
    load(controller, tmp_path, "left", LEFT)
    load(controller, tmp_path, "right", RIGHT)
    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", accept)

    def then(dialog):
        select(dialog, "right")
        add(dialog, STEPS[case])
        select(dialog, "left")
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)

    def merged(controller):
        source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
        rows = controller._loaded_candidates[str(source["id"])].rows
        qty = next(h for h in rows[0] if h.endswith("qty"))
        return {number(row["num"]): number(row[qty]) for row in rows}

    assert merged(controller) == QTY[case], controller.statusMessage
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert merged(again) == QTY[case]


def test_reference_and_append_keep_the_option(studio, tmp_path, monkeypatch) -> None:
    controller = studio()
    load(controller, tmp_path, "left", LEFT)
    load(controller, tmp_path, "right", RIGHT)
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)

    def then(dialog):
        select(dialog, "left")
        dialog._create_reference_query()
        dialog._append_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    queries = [s for s in controller._project["data_sources"] if s.get("kind") == "query"]
    assert len(queries) == 2
    for source in queries:
        output = controller._query_input_candidates()[str(source["id"])]
        assert output.options.get("power_bi_typed"), source["name"]


@pytest.mark.parametrize("operation", ["merge", "append"])
def test_home_merge_and_append_after_a_step_on_one_side(studio, tmp_path, monkeypatch, operation) -> None:
    controller = studio()
    load(controller, tmp_path, "left", LEFT)
    load(controller, tmp_path, "right", RIGHT)

    def then(dialog):
        select(dialog, "right")
        add(dialog, STEPS["change type"])

    edit(controller, then)
    dialog_class = (local_table_dialogs.MergeQueriesDialog if operation == "merge"
                    else local_table_dialogs.AppendQueriesDialog)
    monkeypatch.setattr(dialog_class, "exec", accept)
    opened = controller.merge_queries_dialog if operation == "merge" else controller.append_queries_dialog
    assert opened(), controller.statusMessage
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
    rows = controller._loaded_candidates[str(source["id"])].rows
    if operation == "merge":
        qty = next(h for h in rows[0] if h.endswith("qty"))
        assert {number(row["num"]): number(row[qty]) for row in rows} == QTY["change type"]
    else:  # plain Python: 3 left rows then 3 right rows, num one kind of value
        assert [number(row["num"]) for row in rows] == [1, 2, 3, 1, 2, 4]
        assert len({type(row["num"]) for row in rows}) == 1, [row["num"] for row in rows]


def test_a_project_saved_before_the_typed_cell_path_merges_as_before(studio, tmp_path) -> None:
    """tests/fixtures/ux25_b3_fix37_project.npa was written by fix37 d1ae53a1: two imports without the option and a
    merge on the whole number column num."""
    text = (Path(__file__).parent / "fixtures" / "ux25_b3_fix37_project.npa").read_text()
    for name, rows in (("left", LEFT), ("right", RIGHT)):
        (tmp_path / f"{name}.csv").write_text(rows)
        text = text.replace(f'"path": "{name}.csv"', f'"path": {json.dumps(str((tmp_path / f"{name}.csv").resolve()))}')
    (tmp_path / "p.npa").write_text(text)
    controller = studio()
    assert controller.open_project_path(tmp_path / "p.npa"), controller.statusMessage
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
    rows = [dict(row) for row in controller._loaded_candidates[str(source["id"])].rows]
    assert rows == [{"num": 1, "name": "a", "right.num": 1, "qty": 10}, {"num": 2, "name": "b", "right.num": 2, "qty": 20},
                    {"num": 3, "name": "c", "right.num": None, "qty": None}]


UNPIVOT_PAIRS = {"whole and decimal": ("10.5", "20.5", "40.5"), "whole and text": ("x", "y", "z"),
                 "whole and date": ("2026-01-05", "2026-01-06", "2026-01-07")}


@pytest.mark.parametrize("case", list(UNPIVOT_PAIRS))
def test_merge_after_unpivoting_two_kinds_into_the_key_matches(studio, tmp_path, monkeypatch, case) -> None:
    controller = studio()
    load(controller, tmp_path, "left", LEFT)
    extra = UNPIVOT_PAIRS[case]
    load(controller, tmp_path, "right", f"num,extra,qty\n1,{extra[0]},10\n2,{extra[1]},20\n4,{extra[2]},40\n")
    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", accept)

    def then(dialog):
        select(dialog, "right")
        add(dialog, {"op": "unpivot_columns", "columns": ["num", "extra"], "attribute_name": "A", "value_name": "num"})
        select(dialog, "left")
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
    rows = controller._loaded_candidates[str(source["id"])].rows
    qty = next(h for h in rows[0] if h.endswith("qty"))
    assert {number(row["num"]): number(row[qty]) for row in rows} == {1: 10, 2: 20, 3: None}


@pytest.mark.parametrize("column_type,values", [("decimal_number", ("1", "2")),
                                                ("datetime", ("2026-01-05", "2026-01-06"))])
def test_append_of_a_column_and_its_changed_type_holds_no_text(studio, tmp_path, monkeypatch, column_type, values):
    controller = studio()
    text = "v\n" + "\n".join(values) + "\n"
    load(controller, tmp_path, "left", text)
    load(controller, tmp_path, "right", text)

    def then(dialog):
        select(dialog, "right")
        add(dialog, {"op": "convert_type", "column": "v", "type": column_type})

    edit(controller, then)
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")
    rows = controller._loaded_candidates[str(source["id"])].rows
    cells = [row["v"] for row in rows]
    assert len(cells) == 4 and not any(isinstance(cell, str) for cell in cells), cells


# UX25.B4 OI-640 (B3 review 2): Apply takes the session's column types, so it does not refuse "source changed".
REFUSED = {"right key to text": ("merge", "right", "num"), "left key to text": ("merge", "left", "num"),
           "append with right num to text": ("append", "right", "num"),
           "new reference parent": ("merge", None, None), "new reference parent with a step": ("merge", "ref", "num")}


@pytest.mark.parametrize("case", list(REFUSED))
def test_apply_of_a_combine_after_a_type_change_saves_and_reopens(studio, tmp_path, monkeypatch, case) -> None:
    operation, changed, column = REFUSED[case]
    controller = studio()
    load(controller, tmp_path, "left", LEFT)
    load(controller, tmp_path, "right", RIGHT)
    dialog_class = (local_table_dialogs.MergeQueriesDialog if operation == "merge"
                    else local_table_dialogs.AppendQueriesDialog)

    def pick(dialog):
        if case.startswith("new reference"):  # the new reference is the second parent
            box = dialog.right_combo
            box.setCurrentIndex(next(i for i in range(box.count()) if "Reference" in box.itemText(i)
                                     or "(2)" in box.itemText(i)))
        return accept(dialog)

    monkeypatch.setattr(dialog_class, "exec", pick)
    step = {"op": "convert_type", "column": column, "type": "text"}

    def then(dialog):
        if changed in ("left", "right"):
            select(dialog, changed)
            add(dialog, step)
        if case.startswith("new reference"):
            select(dialog, "right")
            dialog._create_reference_query()
            if changed == "ref":
                add(dialog, {"op": "convert_type", "column": "qty", "type": "whole_number"})
        select(dialog, "left")
        if operation == "merge":
            dialog._merge_queries()
        else:
            dialog._append_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)

    def combined(controller):
        queries = [s for s in controller._project["data_sources"] if s.get("kind") == "query"
                   and s.get("query_definition", {}).get("operation") == operation]
        assert len(queries) == 1, controller.statusMessage
        rows = controller._loaded_candidates[str(queries[0]["id"])].rows
        if operation == "append":
            return [str(row["num"]) for row in rows]
        qty = next(h for h in rows[0] if h.endswith("qty"))
        return sorted((str(row["num"]), number(row[qty])) for row in rows)

    # plain Python on the files: append = left then right; merge = left outer (or ref outer) on num
    if operation == "append":
        expected = ["1", "2", "3", "1", "2", "4"]
    else:
        expected = [("1", 10), ("2", 20), ("3", None)]
    got = combined(controller)
    assert got == expected, controller.statusMessage
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert combined(again) == got
