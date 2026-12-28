"""UX25.B5 OI-640 across the family: {step} x {side} x {merge kind} x {key type}, plus Append and Reference, through
the Transform data session the app applies. Expected rows are plain Python on the synthetic rows: a left row is named
by ``name`` and a right row by ``qty``, so the check says which right row joined which left row."""
from __future__ import annotations

import itertools
import json
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import parse_file
from analytics_studio.folder_import import parse_folder

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401
from tests.test_ux25_b3_combine import LEFT, RIGHT, accept, load, select

SHOTS = Path(os.environ.get("UX25_SHOTS_DIR") or Path(tempfile.gettempdir()) / "ux25_shots")
# four key values per type: k1 and k2 are on both sides, k3 only left, k4 only right
KEYS = {"whole_number": ("1", "2", "3", "4"), "decimal_number": ("1.5", "2.5", "3.5", "4.5"),
        "date": ("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"), "text": ("ka", "kb", "kc", "kd")}
PYTHON = {"whole_number": int, "decimal_number": Decimal, "date": date.fromisoformat, "text": str}
NAMES, QTYS = ("a", "b", "c"), (10, 20, 40)
# a hand-written numeric Replace makes no sense on a date or text key
STEPS = [(step, key_type) for step, key_type in itertools.product(
    ("change type", "unpivot", "group by", "replace"), KEYS)
    if step != "replace" or key_type in ("whole_number", "decimal_number")]
SIDES = ("left", "right", "both")
JOINS = ("inner", "left_outer")
CASES = [(step, key_type, side, join) for (step, key_type), side, join in itertools.product(STEPS, SIDES, JOINS)]


def test_case_count() -> None:
    print(f"merge cases: {len(CASES)}; append and reference cases: {len(STEPS)}")
    assert (len(CASES), len(STEPS)) == (84, 14)


def files(key_type):
    k = KEYS[key_type]
    left = "num,name\n" + "".join(f"{key},{name}\n" for key, name in zip(k[:3], NAMES))
    right = "num,qty\n" + "".join(f"{key},{qty}\n" for key, qty in zip((k[0], k[1], k[3]), QTYS))
    return left, right


def step_for(step, key_type, side):
    if step == "change type":
        return {"op": "convert_type", "column": "num", "type": key_type}
    if step == "unpivot":
        return {"op": "unpivot_columns", "columns": ["num"], "attribute_name": "A", "value_name": "num"}
    if step == "group by":
        column, operation = ("name", "count_distinct_values") if side == "left" else ("qty", "sum")
        return {"op": "group_by", "columns": ["num"] + (["name"] if side == "left" else []),
                "aggregations": [{"column": column, "operation": operation, "new_name": "total"}]}
    old, new = replaced(key_type, side)
    return {"op": "replace_value", "column": "num", "value": old, "replacement": new, "replacer": "value"}


def replaced(key_type, side):
    """The Replace of a side: it makes a pair that only matches once the step has run."""
    k = KEYS[key_type]
    return (k[2], k[3]) if side == "left" else (k[3], k[2])


def keys_after(step, key_type, side, stepped):
    k = KEYS[key_type]
    keys = list(k[:3]) if side == "left" else [k[0], k[1], k[3]]
    if step == "replace" and stepped:
        old, new = replaced(key_type, side)
        # both sides stepped: left k3 becomes k4 and right k4 becomes k3, so the two still differ
        keys = [new if key == old else key for key in keys]
    return [PYTHON[key_type](key) for key in keys]


def expected(step, key_type, side, join):
    left = keys_after(step, key_type, "left", side in ("left", "both"))
    right = keys_after(step, key_type, "right", side in ("right", "both"))
    rows = []
    for key, name in zip(left, NAMES):
        found = [(name, qty) for other, qty in zip(right, QTYS) if other == key]
        rows.extend(found or ([(name, None)] if join == "left_outer" else []))
    return sorted(rows, key=str)


def output(controller, operation="merge"):
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query"
                  and s.get("query_definition", {}).get("operation") == operation)
    return controller._loaded_candidates[str(source["id"])]


def matched(controller):
    """(left name, right qty) of every row of the merge: which right row joined which left row."""
    rows = output(controller).rows
    # the right table's value column: ``qty``, or the ``total`` of a Group By on the right (the left one is a count)
    qty = next((h for h in ("qty", "right.qty", "right.total", "total") if rows and h in rows[0]), None)
    return sorted(((str(row["name"]), None if row[qty] in (None, "") else int(row[qty])) for row in rows), key=str)


def match_on_num(dialog):
    """The dialog offers the first shared name (``A`` after Unpivot): the key here is ``num``."""
    for side in ("left", "right"):
        box = dialog._key_pair_rows[0][side]
        box.setCurrentIndex(box.findText("num"))


def choose(join, monkeypatch):
    def pick(dialog):
        match_on_num(dialog)
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)


def pair(controller, tmp_path, key_type):
    left, right = files(key_type)
    load(controller, tmp_path, "left", left)
    load(controller, tmp_path, "right", right)


@pytest.mark.parametrize("step,key_type,side,join", CASES)
def test_merge_after_a_step(studio, tmp_path, monkeypatch, step, key_type, side, join) -> None:
    controller = studio()
    pair(controller, tmp_path, key_type)
    choose(join, monkeypatch)

    def then(dialog):
        for name in ("left", "right"):
            if side in (name, "both"):
                select(dialog, name)
                add(dialog, step_for(step, key_type, name))
        select(dialog, "left")
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    assert matched(controller) == expected(step, key_type, side, join), controller.statusMessage


@pytest.mark.parametrize("step,key_type", STEPS)
def test_append_and_reference_after_a_step(studio, tmp_path, monkeypatch, step, key_type) -> None:
    controller = studio()
    pair(controller, tmp_path, key_type)
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)

    def then(dialog):
        select(dialog, "right")
        add(dialog, step_for(step, key_type, "right"))
        dialog._create_reference_query()
        select(dialog, "left")
        dialog._append_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    right = keys_after(step, key_type, "right", True)
    left = keys_after(step, key_type, "left", False)
    for operation, want in (("reference", right), ("append", left + right)):
        result = output(controller, operation)
        assert result.options.get("power_bi_typed"), operation
        cells = [row["num"] for row in result.rows]
        # a Replace leaves its column as text in the table itself; the other steps leave values
        if key_type != "text" and step != "replace":
            assert not any(isinstance(cell, str) for cell in cells), (operation, cells)
        got = [PYTHON[key_type](cell) if isinstance(cell, str) else cell for cell in cells]
        got = [Decimal(str(cell)) if key_type == "decimal_number" else cell for cell in got]
        assert got == want, (operation, cells)


# ---- keys that cannot be compared are refused in words --------------------------------------------------------------

def sentence(left, right):
    return (f"The merge keys cannot be compared: num in left is {left} and num in right is {right}. "
            "Change one of them to the same type.")


# left values, right values, the step on the left that types its key, the two type words
REFUSED = {
    "whole against text": (("1", "2"), ("1", "x"), "whole_number", ("whole number", "text")),
    "date against text": (("2026-01-05", "2026-01-06"), ("2026-01-05", "x"), "date", ("date", "text")),
    "date against whole": (("2026-01-05", "2026-01-06"), ("1", "2"), "date", ("date", "whole number")),
}


def refused_pair(controller, tmp_path, case):
    left, right, column_type, words = REFUSED[case]
    load(controller, tmp_path, "left", "num,name\n" + "".join(f"{v},{n}\n" for v, n in zip(left, NAMES)))
    load(controller, tmp_path, "right", "num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))
    step = {"op": "convert_type", "column": "num", "type": column_type}

    def then(dialog):
        select(dialog, "left")
        add(dialog, step)

    return then, sentence(*words)


@pytest.mark.parametrize("case", list(REFUSED))
def test_the_merge_dialog_says_the_keys_cannot_be_compared(studio, tmp_path, monkeypatch, case) -> None:
    controller = studio()
    then, words = refused_pair(controller, tmp_path, case)
    edit(controller, then)
    before = json.dumps(controller._project, default=str)
    seen = []

    def look(dialog):
        seen.append((dialog.error_label.text(), dialog.create_button.isEnabled()))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", look)
    assert not controller.merge_queries_dialog()
    assert seen == [(words, False)]
    assert json.dumps(controller._project, default=str) == before


def test_apply_of_a_type_change_under_a_merge_is_refused_in_words(studio, tmp_path, monkeypatch) -> None:
    controller = studio()
    then, words = refused_pair(controller, tmp_path, "whole against text")
    choose("left_outer", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage  # both sides still text cells: they match
    before = json.dumps(controller._project, default=str)
    rows = [dict(row) for row in output(controller).rows]
    assert [(row["name"], row["qty"]) for row in rows] == [("a", 10), ("b", None)]

    def drive(dialog):
        then(dialog)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", drive)
    assert not controller.transform_data_dialog()
    assert words in controller.statusMessage, controller.statusMessage
    assert json.dumps(controller._project, default=str) == before
    assert [dict(row) for row in output(controller).rows] == rows


def test_open_and_refresh_say_it_for_a_merge_saved_blank(studio, tmp_path, monkeypatch) -> None:
    """A merge saved before this check (every match blank): the project opens, and Open and Refresh give the words."""
    controller = studio()
    then, words = refused_pair(controller, tmp_path, "whole against text")
    real = local_table_dialogs.check_merge_keys
    monkeypatch.setattr(local_table_dialogs, "check_merge_keys", lambda *args: None)
    edit(controller, then)
    choose("left_outer", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert [row["qty"] for row in output(controller).rows] == [None, None]
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    monkeypatch.setattr(local_table_dialogs, "check_merge_keys", real)
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert any(words in message for message in again._source_load_errors.values()), again._source_load_errors
    boxes = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: boxes.append(args[2]))
    again.refresh_all_sources()
    assert len(boxes) == 1 and words in boxes[0], boxes


def rows_of(controller):
    """(left name, right qty) of every row of a merge, None for the side a row does not have."""
    return sorted(((row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"]))
                   for row in output(controller).rows), key=str)


def reopened(studio, controller, tmp_path):
    """Save, open and Refresh: the rows come from controller._query_candidate."""
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert not again._source_load_errors, again._source_load_errors
    rows = rows_of(again)
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    assert rows_of(again) == rows
    return rows


@pytest.mark.parametrize("join", ["left_anti", "right_anti", "full_outer"])
def test_a_join_that_keeps_unmatched_rows_is_not_refused(studio, tmp_path, monkeypatch, join) -> None:
    controller = studio()
    then, _words = refused_pair(controller, tmp_path, "whole against text")
    edit(controller, then)
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    # plain Python: the left keys are numbers and the right keys text, so no row has a match
    left, right = [(1, "a"), (2, "b")], [("1", 10), ("x", 20)]
    left_only = [(name, None) for key, name in left if key not in [k for k, _q in right]]
    right_only = [(None, qty) for key, qty in right if key not in [k for k, _n in left]]
    want = sorted({"left_anti": left_only, "right_anti": right_only, "full_outer": left_only + right_only}[join],
                  key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


def typed_blanks(controller, tmp_path, left, right):
    """A whole number key on the left and a date key on the right; an empty cell of either becomes null."""
    load(controller, tmp_path, "left", "num,name\n" + "".join(f"{v},{n}\n" for v, n in zip(left, NAMES)))
    load(controller, tmp_path, "right", "num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))

    def then(dialog):
        for name, column_type in (("left", "whole_number"), ("right", "date")):
            select(dialog, name)
            add(dialog, {"op": "convert_type", "column": "num", "type": column_type})

    edit(controller, then)


@pytest.mark.parametrize("join", JOINS)
def test_null_keys_on_both_sides_still_match(studio, tmp_path, monkeypatch, join) -> None:
    controller = studio()
    typed_blanks(controller, tmp_path, ("1", ""), ("2026-01-05", ""))
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    left, right = [(1, "a"), (None, "b")], [(date(2026, 1, 5), 10), (None, 20)]
    want = []
    for key, name in left:
        found = [(name, qty) for other, qty in right if other == key]
        want.extend(found or ([(name, None)] if join == "left_outer" else []))
    assert rows_of(controller) == sorted(want, key=str)
    assert reopened(studio, controller, tmp_path) == sorted(want, key=str)


@pytest.mark.parametrize("left,right", [(("1", ""), ("2026-01-05", "2026-01-06")),
                                        (("1", "2"), ("2026-01-05", ""))])
def test_a_null_key_on_one_side_only_is_still_refused(studio, tmp_path, monkeypatch, left, right) -> None:
    controller = studio()
    typed_blanks(controller, tmp_path, left, right)
    seen = []

    def look(dialog):
        seen.append((dialog.error_label.text(), dialog.create_button.isEnabled()))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", look)
    assert not controller.merge_queries_dialog()
    assert seen == [(sentence("whole number", "date"), False)]


def test_whole_against_decimal_is_comparable(studio, tmp_path, monkeypatch) -> None:
    controller = studio()
    load(controller, tmp_path, "left", "num,name\n1,a\n2,b\n")
    load(controller, tmp_path, "right", "num,qty\n1.0,10\n2.5,20\n")
    choose("left_outer", monkeypatch)

    def then(dialog):
        for name, column_type in (("left", "whole_number"), ("right", "decimal_number")):
            select(dialog, name)
            add(dialog, {"op": "convert_type", "column": "num", "type": column_type})
        select(dialog, "left")
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    assert matched(controller) == [("a", 10), ("b", None)]


def test_tables_imported_before_the_option_are_not_refused(studio, tmp_path, monkeypatch) -> None:
    controller = studio()
    for name, text in (("left", "num,name\n1,a\n2,b\n"), ("right", "num,qty\n1,10\nx,20\n")):
        path = tmp_path / f"{name}.csv"
        path.write_text(text)
        assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage

    def then(dialog):
        select(dialog, "left")
        add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})

    edit(controller, then)
    choose("left_outer", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert [row["name"] for row in output(controller).rows] == ["a", "b"]


# ---- the real dialog, clicked, then save, open, refresh -------------------------------------------------------------

def shots(dialog, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    hints = QGuiApplication.instance().styleHints()
    for scheme, colour in (("dark", Qt.ColorScheme.Dark), ("light", Qt.ColorScheme.Light)):
        hints.setColorScheme(colour)
        QTest.qWait(60)
        assert dialog.grab().save(str(SHOTS / f"b5_{name}_{scheme}.png"))
    hints.unsetColorScheme()


@pytest.mark.parametrize("step", ["change type", "unpivot", "group by", "replace"])
def test_the_real_dialog_merges_and_the_project_reopens(studio, tmp_path, monkeypatch, step) -> None:
    controller = studio()
    pair(controller, tmp_path, "whole_number")

    def then(dialog):
        select(dialog, "right")
        add(dialog, step_for(step, "whole_number", "right"))

    edit(controller, then)

    def click(dialog):
        dialog.show()
        for box, name in ((dialog.left_combo, "left"), (dialog.right_combo, "right")):
            box.setCurrentIndex(next(i for i in range(box.count()) if box.itemText(i).startswith(name)))
        match_on_num(dialog)
        QTest.qWait(60)
        assert dialog.create_button.isEnabled(), dialog.error_label.text()
        shots(dialog, step.replace(" ", "_"))
        QTest.mouseClick(dialog.create_button, Qt.MouseButton.LeftButton)
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", click)
    assert controller.merge_queries_dialog(), controller.statusMessage
    want = expected(step, "whole_number", "right", "left_outer")
    assert matched(controller) == want, controller.statusMessage
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert matched(again) == want
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    assert matched(again) == want


def old_project(studio, tmp_path):
    """The project fix37 code saved: tables imported without ``power_bi_typed``."""
    text = (Path(__file__).parent / "fixtures" / "ux25_b3_fix37_project.npa").read_text()
    for name, rows in (("left", LEFT), ("right", RIGHT)):
        (tmp_path / f"{name}.csv").write_text(rows)
        text = text.replace(f'"path": "{name}.csv"', f'"path": {json.dumps(str((tmp_path / f"{name}.csv").resolve()))}')
    (tmp_path / "p.npa").write_text(text)
    controller = studio()
    assert controller.open_project_path(tmp_path / "p.npa"), controller.statusMessage
    return controller


def new_merge(controller, monkeypatch, join):
    """The rows of one more merge of left and right."""
    known = {str(s["id"]) for s in controller._project["data_sources"]}
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    added = next(str(s["id"]) for s in controller._project["data_sources"] if str(s["id"]) not in known)
    return controller._loaded_candidates[added].rows


# plain Python on LEFT and RIGHT: num 1, 2, 3 against num 1, 2, 4
OLD_WANT = {"inner": [("a", 10), ("b", 20)], "left_outer": [("a", 10), ("b", 20), ("c", None)],
            "right_outer": [("a", 10), ("b", 20), (None, 40)]}


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("sides", [("left",), ("right",), ("left", "right")])
def test_an_old_project_merges_on_a_typed_key(studio, tmp_path, monkeypatch, sides, join) -> None:
    controller = old_project(studio, tmp_path)
    saved = [("a", 10), ("b", 20), ("c", None)]
    assert [(row["name"], row["qty"]) for row in output(controller).rows] == saved  # the saved merge

    def then(dialog):
        for name in sides:
            select(dialog, name)
            add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})

    edit(controller, then)
    rows = new_merge(controller, monkeypatch, join)
    got = [(row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"])) for row in rows]
    assert sorted(got, key=str) == sorted(OLD_WANT[join], key=str)
    assert [(row["name"], row["qty"]) for row in output(controller).rows] == saved
    path = tmp_path / "after.npa"
    assert controller._save_to(path), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(path), again.statusMessage
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    newest = str(again._project["data_sources"][-1]["id"])  # the merge made after the Change Type
    got = [(row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"]))
           for row in again._loaded_candidates[newest].rows]
    assert sorted(got, key=str) == sorted(OLD_WANT[join], key=str)


@pytest.mark.parametrize("join", list(OLD_WANT))
def test_an_old_project_without_a_key_type_change_is_unchanged(studio, tmp_path, monkeypatch, join) -> None:
    controller = old_project(studio, tmp_path)
    rows = new_merge(controller, monkeypatch, join)
    # the cells fix37 code gives: numbers in the number columns, cell for cell (repr tells 1 from "1")
    left = [(1, "a"), (2, "b"), (3, "c")]
    right = [(1, 10), (2, 20), (4, 40)]
    want = [(k, n, k, q) for k, n in left for other, q in right if k == other]
    if join == "left_outer":
        want.append((3, "c", None, None))
    if join == "right_outer":
        want.append((None, None, 4, 40))
    assert repr([tuple(row.values()) for row in rows]) == repr(want)


# file cells of the key: (left, Excel), (right, CSV text). No step: only equal cells match, as fix37 code gives.
NO_STEP_KEYS = {
    "a text cell among numbers": ((1, "2", 3), ("1", "2", "4")),
    "a blank among numbers": ((1, ""), ("1", "")),
    "numbers against text": ((1, 2, 3), ("1", "2", "4")),
}


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("case", list(NO_STEP_KEYS))
def test_an_old_merge_without_change_type_keeps_its_rows(studio, tmp_path, monkeypatch, case, join) -> None:
    left, right = NO_STEP_KEYS[case]
    controller = studio()
    book = openpyxl.Workbook()
    for row in [("num", "name"), *zip(left, NAMES)]:
        book.active.append(row)
    book.save(tmp_path / "left.xlsx")
    (tmp_path / "right.csv").write_text("num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))
    for path in (tmp_path / "left.xlsx", tmp_path / "right.csv"):
        assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    # plain Python on the saved cells
    want, hit = [], set()
    for key, name in zip(left, NAMES):
        found = [(name, qty) for other, qty in zip(right, QTYS) if other == key]
        hit.update(qty for _name, qty in found)
        if join != "right_outer" or found:
            want.extend(found or ([(name, None)] if join == "left_outer" else []))
    if join == "right_outer":
        want.extend((None, qty) for qty in QTYS[:len(right)] if qty not in hit)
    assert rows_of(controller) == sorted(want, key=str)
    assert reopened(studio, controller, tmp_path) == sorted(want, key=str)


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("case", list(NO_STEP_KEYS))
def test_an_old_merge_made_in_transform_data_keeps_its_rows(studio, tmp_path, monkeypatch, case, join) -> None:
    """Transform data shows an import with its own Changed Type step: that is not a Change Type of the user."""
    left, right = NO_STEP_KEYS[case]
    controller = studio()
    book = openpyxl.Workbook()
    for row in [("num", "name"), *zip(left, NAMES)]:
        book.active.append(row)
    book.active.title = "left"  # an Excel query is named after its sheet
    book.save(tmp_path / "left.xlsx")
    (tmp_path / "right.csv").write_text("num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))
    for path in (tmp_path / "left.xlsx", tmp_path / "right.csv"):
        assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    choose(join, monkeypatch)
    previews = []

    def then(dialog):
        select(dialog, "left")
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()
        candidate = dialog._query_states[dialog._query_order[-1]]["preview_candidate"]
        previews.append(sorted(((row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"]))
                                for row in candidate.rows), key=str))

    edit(controller, then)
    # plain Python on the saved cells: only equal cells match
    want, hit = [], set()
    for key, name in zip(left, NAMES):
        found = [(name, qty) for other, qty in zip(right, QTYS) if other == key]
        hit.update(qty for _name, qty in found)
        if join != "right_outer" or found:
            want.extend(found or ([(name, None)] if join == "left_outer" else []))
    if join == "right_outer":
        want.extend((None, qty) for qty in QTYS[:len(right)] if qty not in hit)
    want = sorted(want, key=str)
    assert previews == [want]
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


def merge_from(controller, monkeypatch, left_name, left_key, join):
    """One more merge of the query ``left_name`` (key ``left_key``) with right on num."""
    def pick(dialog):
        for box, name in ((dialog.left_combo, left_name), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        for side, key in (("left", left_key), ("right", "num")):
            box = dialog._key_pair_rows[0][side]
            box.setCurrentIndex(box.findText(key))
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join))
        return accept(dialog)

    known = {str(s["id"]) for s in controller._project["data_sources"]}
    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)
    assert controller.merge_queries_dialog(), controller.statusMessage
    added = next(str(s["id"]) for s in controller._project["data_sources"] if str(s["id"]) not in known)
    return [(row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"]))
            for row in controller._loaded_candidates[added].rows]


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("shape", ["reference of the typed query", "renamed after change type"])
def test_an_old_project_follows_the_key_to_its_change_type(studio, tmp_path, monkeypatch, shape, join) -> None:
    controller = studio()
    for name, rows in (("left", LEFT), ("right", RIGHT)):  # imported without ``power_bi_typed``
        (tmp_path / f"{name}.csv").write_text(rows)
        assert controller._commit_import(tmp_path / f"{name}.csv", parse_file(tmp_path / f"{name}.csv", {}))
    made = {}

    def then(dialog):
        select(dialog, "left")
        add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})
        if shape.startswith("reference"):
            dialog._create_reference_query()
            made["name"] = dialog._query_states[dialog._query_order[-1]]["name"]
        else:
            add(dialog, {"op": "rename_column", "column": "num", "new_name": "key"})

    edit(controller, then)
    if shape.startswith("reference"):
        name, key = made["name"], "num"
    else:
        name, key = "left", "key"
    assert sorted(merge_from(controller, monkeypatch, name, key, join), key=str) == sorted(OLD_WANT[join], key=str)
    saved = tmp_path / "again.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert not again._source_load_errors, again._source_load_errors
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    newest = str(again._project["data_sources"][-1]["id"])
    got = [(row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"]))
           for row in again._loaded_candidates[newest].rows]
    assert sorted(got, key=str) == sorted(OLD_WANT[join], key=str)


# ---- UX25.B8 round 2: one session, and the Change Type Append writes by itself --------------------------------------
def old_import(controller, tmp_path, name, text):
    (tmp_path / f"{name}.csv").write_text(text)  # imported without ``power_bi_typed``
    assert controller._commit_import(tmp_path / f"{name}.csv", parse_file(tmp_path / f"{name}.csv", {}))


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("shape", ["left", "right", "reference of the typed query"])
def test_change_type_and_merge_in_one_session(studio, tmp_path, monkeypatch, shape, join) -> None:
    controller = studio()
    old_import(controller, tmp_path, "left", LEFT)
    old_import(controller, tmp_path, "right", RIGHT)
    left_name = ["left"]

    def pick(dialog):
        for box, name in ((dialog.left_combo, left_name[0]), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        match_on_num(dialog)
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)

    def then(dialog):
        select(dialog, "right" if shape == "right" else "left")
        add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})
        if shape.startswith("reference"):
            dialog._create_reference_query()
            left_name[0] = dialog._query_states[dialog._query_order[-1]]["name"]
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    want = sorted(OLD_WANT[join], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


def test_removing_the_change_type_and_apply_in_one_session(studio, tmp_path, monkeypatch) -> None:
    controller = old_project(studio, tmp_path)
    saved = rows_of(controller)  # what fix37 code saved

    def add_it(dialog):
        select(dialog, "left")
        add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})

    def remove_it(dialog):
        select(dialog, "left")
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        assert dialog._steps[-1]["op"] == "convert_type"
        dialog._remove_step()

    edit(controller, add_it)
    edit(controller, remove_it)
    assert rows_of(controller) == saved
    assert reopened(studio, controller, tmp_path) == saved


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("user_step", [False, True])
def test_the_change_type_append_writes_is_not_the_users(studio, tmp_path, monkeypatch, user_step, join) -> None:
    controller = studio()
    old_import(controller, tmp_path, "a", "num,name\n1,a\n")
    old_import(controller, tmp_path, "b", "num,name\n2,b\n3,c\n")
    if user_step:
        def then(dialog):
            select(dialog, "a")
            add(dialog, {"op": "convert_type", "column": "num", "type": "whole_number"})

        edit(controller, then)
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    appended = controller._project["data_sources"][-1]["name"]
    old_import(controller, tmp_path, "right", RIGHT)
    # plain Python: without a user step the appended numbers match no text key (fix37)
    want = OLD_WANT[join] if user_step else {
        "inner": [], "left_outer": [("a", None), ("b", None), ("c", None)],
        "right_outer": [(None, 10), (None, 20), (None, 40)]}[join]
    assert sorted(merge_from(controller, monkeypatch, appended, "num", join), key=str) == sorted(want, key=str)


# ---- UX25.B7 OI-651: a null or blank key on both sides, and the other keys cannot be compared -----------------------

# (left type, left keys), (right type, right keys), the two type words of the warning (None: no message)
NULL_KEYS = {
    "same type": (("whole_number", ("1", "")), ("whole_number", ("1", "")), None),
    "number against text": (("whole_number", ("1", "")), ("text", ("x", "")), ("whole number", "text")),
    "number against date": (("whole_number", ("1", "")), ("date", ("2026-01-05", "")), ("whole number", "date")),
    "only nulls on a side": (("whole_number", ("", "")), ("date", ("2026-01-05", "")), None),
}


def warning(left, right):
    # UX27.B1 OI-652: a text column keeps empty text, which is no null, so against it nothing matches
    match = "No keys match." if "text" in (left, right) else "Only null or blank keys can match."
    return (f"The merge keys cannot be compared: num in left is {left} and num in right is {right}. "
            f"{match} Change one of them to the same type.")


def null_keys_pair(controller, tmp_path, case, steps=True):
    (left_type, left), (right_type, right), words = NULL_KEYS[case]
    load(controller, tmp_path, "left", "num,name\n" + "".join(f"{v},{n}\n" for v, n in zip(left, NAMES)))
    load(controller, tmp_path, "right", "num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))

    def then(dialog):
        for name, column_type in (("left", left_type), ("right", right_type)):
            if column_type != "text":
                select(dialog, name)
                add(dialog, {"op": "convert_type", "column": "num", "type": column_type})

    if steps:
        edit(controller, then)
    return then, "" if words is None else warning(*words)


def null_keys_rows(case, join):
    """Plain Python: an empty cell of a typed column is null, a text column keeps empty text; equal keys match."""
    def read(column_type, value):
        if column_type == "text":
            return value
        return None if value == "" else PYTHON[column_type](value)

    (left_type, left), (right_type, right), _words = NULL_KEYS[case]
    left = [(read(left_type, v), n) for v, n in zip(left, NAMES)]
    right = [(read(right_type, v), q) for v, q in zip(right, QTYS)]
    rows, used = [], set()
    for key, name in left:
        found = [(index, qty) for index, (other, qty) in enumerate(right) if other == key]
        used.update(index for index, _qty in found)
        rows.extend([(name, qty) for _index, qty in found] or ([(name, None)] if join == "left_outer" else []))
    if join == "right_outer":
        rows.extend((None, qty) for index, (_key, qty) in enumerate(right) if index not in used)
    return sorted(rows, key=str)


@pytest.mark.parametrize("join", ["inner", "left_outer", "right_outer"])
@pytest.mark.parametrize("case", list(NULL_KEYS))
def test_null_keys_and_keys_that_cannot_be_compared(studio, tmp_path, monkeypatch, case, join) -> None:
    controller = studio()
    _then, words = null_keys_pair(controller, tmp_path, case)
    seen, boxes = [], []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: boxes.append(args[2]))

    def pick(dialog):
        match_on_num(dialog)
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join))
        seen.append((dialog.error_label.text(), dialog.create_button.isEnabled()))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert seen == [(words, True)]
    want = null_keys_rows(case, join)
    assert rows_of(controller) == want
    assert controller.sourceWarning == words
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    assert not again._source_load_errors, again._source_load_errors
    assert (rows_of(again), again.sourceWarning) == (want, words)
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    assert (rows_of(again), again.sourceWarning) == (want, words)
    assert not boxes, boxes


@pytest.mark.parametrize("case", ["number against text", "number against date"])
def test_apply_of_a_type_change_under_a_merge_warns_and_applies(studio, tmp_path, monkeypatch, case) -> None:
    controller = studio()
    then, words = null_keys_pair(controller, tmp_path, case, steps=False)
    choose("left_outer", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    # before the steps a text key keeps the text cells, so nothing to say; a date key is typed by the import already
    assert controller.sourceWarning == ("" if case == "number against text" else words)

    def drive(dialog):
        then(dialog)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", drive)
    assert controller.transform_data_dialog(), controller.statusMessage
    assert controller.sourceWarning == words
    assert rows_of(controller) == null_keys_rows(case, "left_outer")


# ---- UX25.B9 OI-665: an old import whose key a script turned into values --------------------------------------------

def script_step(expression):
    return {"op": "m_script", "script": f"let\n    Source = Source,\n    Out = {expression}\nin\n    Out",
            "source_binding": "Source"}


def script_type(m_type="Int64.Type"):
    return script_step(f'Table.TransformColumnTypes(Source, {{{{"num", {m_type}}}}})')


ADD_COLUMN = 'Table.AddColumn(Source, "z", each 1)'


def script_then_merge(studio, tmp_path, monkeypatch, shape, sides, join, step):
    """Old imports, ``step`` on ``sides`` in Transform data; the merge is made there ("session") or afterwards."""
    controller = studio()
    old_import(controller, tmp_path, "left", LEFT)
    old_import(controller, tmp_path, "right", RIGHT)
    left_name = ["left"]

    def pick(dialog):
        for box, name in ((dialog.left_combo, left_name[0]), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        match_on_num(dialog)
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)

    def then(dialog):
        if shape == "script on a reference":
            select(dialog, "left")
            dialog._create_reference_query()
            left_name[0] = dialog._query_states[dialog._query_order[-1]]["name"]
            add(dialog, dict(step))
            return
        for name in sides:
            select(dialog, name)
            add(dialog, dict(step))
        if shape == "session":
            dialog._merge_queries()
            assert not dialog.error_label.text(), dialog.error_label.text()

    edit(controller, then)
    if shape != "session":
        assert controller.merge_queries_dialog(), controller.statusMessage
    return controller


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("sides", [("left",), ("right",), ("left", "right")])
@pytest.mark.parametrize("shape", ["after apply", "session"])
def test_an_old_import_merges_on_a_key_a_script_typed(studio, tmp_path, monkeypatch, shape, sides, join) -> None:
    controller = script_then_merge(studio, tmp_path, monkeypatch, shape, sides, join, script_type())
    want = sorted(OLD_WANT[join], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("shape,step", [("script on a reference", script_type()),
                                        ("after apply", script_step(ADD_COLUMN))])
def test_the_key_a_script_wrote_back_as_values_matches(studio, tmp_path, monkeypatch, shape, step, join) -> None:
    """A script writes every typed column as values, also one it does not name."""
    controller = script_then_merge(studio, tmp_path, monkeypatch, shape, ("left",), join, step)
    want = sorted(OLD_WANT[join], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


@pytest.mark.parametrize("join", list(OLD_WANT))
def test_a_script_that_does_not_make_the_key_values_changes_nothing(studio, tmp_path, monkeypatch, join) -> None:
    """The left key is numbers in the Excel file itself: the text key of the other side is not read, as before."""
    controller = studio()
    book = openpyxl.Workbook()
    for row in [("num", "name"), (1, "a"), (2, "b"), (3, "c")]:
        book.active.append(row)
    book.active.title = "left"
    book.save(tmp_path / "left.xlsx")
    assert controller._commit_import(tmp_path / "left.xlsx", parse_file(tmp_path / "left.xlsx", {}))
    old_import(controller, tmp_path, "right", RIGHT)

    def then(dialog):
        select(dialog, "left")
        add(dialog, script_step(ADD_COLUMN))

    edit(controller, then)
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    # no number equals a text
    want = {"inner": [], "left_outer": [("a", None), ("b", None), ("c", None)],
            "right_outer": [(None, 10), (None, 20), (None, 40)]}[join]
    assert rows_of(controller) == sorted(want, key=str)
    assert reopened(studio, controller, tmp_path) == sorted(want, key=str)


@pytest.mark.parametrize("join", list(OLD_WANT))
@pytest.mark.parametrize("case", ["same type", "number against text", "number against date"])
def test_old_imports_with_null_keys_and_a_script(studio, tmp_path, monkeypatch, case, join) -> None:
    """As fix37 for tables imported before the option: no warning words, and null matches null."""
    controller = studio()
    (_left_type, left), (right_type, right), _words = NULL_KEYS[case]
    old_import(controller, tmp_path, "left", "num,name\n" + "".join(f"{v},{n}\n" for v, n in zip(left, NAMES)))
    old_import(controller, tmp_path, "right", "num,qty\n" + "".join(f"{v},{q}\n" for v, q in zip(right, QTYS)))

    def then(dialog):
        select(dialog, "left")
        add(dialog, script_type())
        if right_type == "date":  # "same type": the right text key is read at the merge
            select(dialog, "right")
            add(dialog, script_type("type date"))

    edit(controller, then)
    choose(join, monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    want = null_keys_rows(case, join)
    assert rows_of(controller) == want
    assert controller.sourceWarning == ""
    assert reopened(studio, controller, tmp_path) == want


# ---- UX25.B10 OI-667: the pre-step cells say whether a step made the key values, for every file kind ----------------
TABLES = {"left": [("num", "name"), ("1", "a"), ("2", "b"), ("3", "c")],
          "right": [("num", "qty"), ("1", "10"), ("2", "20"), ("4", "40")]}
FILE_KINDS = {"csv": "csv", "excel": "xlsx", "json": "json"}


def write_table(tmp_path, kind, name, numbers=False):
    """``name`` as a file of ``kind``; every cell is text, unless ``numbers`` (Excel and JSON number cells)."""
    rows = [[int(v) if numbers and v.isdigit() else v for v in row] for row in TABLES[name]]
    path = tmp_path / f"{name}.{FILE_KINDS.get(kind, kind)}"
    if kind == "csv":
        path.write_text("".join(",".join(map(str, row)) + "\n" for row in rows))
    elif kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = name
        for row in rows:
            book.active.append(row)
        book.save(path)
    elif kind == "json":
        path.write_text(json.dumps([dict(zip(rows[0], row)) for row in rows[1:]]))
    else:
        path.write_text("<r>" + "".join(
            "<row>" + "".join(f"<{h}>{v}</{h}>" for h, v in zip(rows[0], row)) + "</row>" for row in rows[1:]) + "</r>")
    return path


def import_table(controller, tmp_path, kind, name, new=False, numbers=False):
    path = write_table(tmp_path, kind, name, numbers)
    options = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True} if new else {}
    assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage


def qty_rows(rows):
    return sorted(((row["name"] or None, None if row["qty"] in (None, "") else int(row["qty"])) for row in rows), key=str)


def query_rows(controller, name, preview=None):
    source = next(s for s in controller._project["data_sources"] if s.get("name") == name)
    return controller._loaded_candidates[str(source["id"])].rows


HOW = {"change type": {"op": "convert_type", "column": "num", "type": "whole_number"},
       "script typed": script_type(), "script not naming the key": script_step(ADD_COLUMN)}


@pytest.mark.parametrize("how", list(HOW))
@pytest.mark.parametrize("kind,new", [("csv", False), ("csv", True), ("excel", False), ("excel", True),
                                      ("json", False)])  # a JSON import has no typed-cell option
def test_a_typed_key_matches_for_every_file_kind(studio, tmp_path, monkeypatch, kind, new, how) -> None:
    """Merge inner and left outer, a merge over a Reference, and Append: at the dialog preview, after Close and Apply,
    after save and open, and after Refresh."""
    controller = studio()
    for name in ("left", "right"):
        import_table(controller, tmp_path, kind, name, new)
    pick_left, join = ["left"], ["inner"]

    def pick(dialog):
        for box, name in ((dialog.left_combo, pick_left[0]), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        match_on_num(dialog)
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData(join[0]))
        dialog.query_name_edit.setText(f"{pick_left[0]} {join[0]} merged")
        return accept(dialog)

    def pick_append(dialog):
        dialog.first_combo.setCurrentIndex(dialog.first_combo.findText("left"))
        dialog.second_combo.setCurrentIndex(dialog.second_combo.findText("right"))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", pick_append)
    made: dict[str, str] = {}

    def then(dialog):
        def new_query(label):
            made[label] = dialog._query_states[dialog._query_order[-1]]["name"]

        select(dialog, "left")
        add(dialog, dict(HOW[how]))
        dialog._create_reference_query()
        new_query("reference")
        for label, left, kind_of_join in (("inner", "left", "inner"), ("left_outer", "left", "left_outer"),
                                          ("over reference", made["reference"], "inner")):
            pick_left[0], join[0] = left, kind_of_join
            dialog._merge_queries()
            assert not dialog.error_label.text(), dialog.error_label.text()
            new_query(label)
            preview = dialog._query_states[dialog._query_order[-1]]["preview_candidate"]
            assert qty_rows(preview.rows) == want(label), f"dialog preview, {label}"
        dialog._append_queries()
        new_query("append")

    def want(label):
        return sorted(OLD_WANT["left_outer" if label == "left_outer" else "inner"], key=str)

    edit(controller, then)

    def check(controller, when):
        for label in ("inner", "left_outer", "over reference"):
            assert qty_rows(query_rows(controller, made[label])) == want(label), f"{when}, {label}"
        assert [int(row["num"]) for row in query_rows(controller, made["append"])] == [1, 2, 3, 1, 2, 4], when

    check(controller, "Close and Apply")
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    check(again, "save and open")
    again.refresh_all_sources()
    assert not again._source_load_errors, again._source_load_errors
    check(again, "Refresh")


def typed_merge(studio, tmp_path, monkeypatch, kind="excel", numbers=False):
    """Old imports, the left key typed by a script, then an inner merge: (controller, the merge's source record)."""
    controller = studio()
    for name in ("left", "right"):
        import_table(controller, tmp_path, kind, name, numbers=numbers)

    def then(dialog):
        select(dialog, "left")
        add(dialog, script_type())

    edit(controller, then)
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    return controller, controller._project["data_sources"][-1]


def empty_the_merge(controller, merge_id):
    controller._loaded_candidates[merge_id].rows = []


def site_open(controller, merge, tmp_path, studio):
    assert controller._save_to(tmp_path / "s.npa"), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(tmp_path / "s.npa"), again.statusMessage
    return again._loaded_candidates[str(merge["id"])].rows


def site_refresh(controller, merge, tmp_path, studio):
    empty_the_merge(controller, str(merge["id"]))
    controller.refresh_all_sources()
    return controller._loaded_candidates[str(merge["id"])].rows


def site_commit(controller, merge, tmp_path, studio):
    edit(controller, lambda dialog: (select(dialog, "right"), add(dialog, {"op": "sort_rows", "column": "num",
                                                                          "direction": "asc"})))
    return controller._loaded_candidates[str(merge["id"])].rows


def site_preview(controller, merge, tmp_path, studio):
    return controller._refresh_transform_query_preview(str(merge["id"]))[0].rows


def site_editor(controller, merge, tmp_path, studio):
    seen = []

    def then(dialog):
        seen.extend(dialog._query_states[str(merge["id"])]["preview_candidate"].rows)

    edit(controller, then)
    return seen


def site_raw(controller, merge, tmp_path, studio):
    return controller._raw_candidate_for_source(merge).rows


def site_committed_targets(controller, merge, tmp_path, studio):
    empty_the_merge(controller, str(merge["id"]))
    rebuilt, failures = controller._rebuild_committed_targets({str(merge["id"])})
    assert not failures, failures
    return controller._loaded_candidates[str(merge["id"])].rows


def site_dependents(controller, merge, tmp_path, studio):
    left = str(merge["query_definition"]["source_ids"][0])
    updates = controller._rebuild_query_dependents(controller._project, {left: controller._loaded_candidates[left]})[0]
    return updates[str(merge["id"])].rows


def site_query_tables(controller, merge, tmp_path, studio):
    tables = controller._query_tables_for(controller._project, "other", candidates={
        key: value for key, value in controller._query_candidates.items() if key != str(merge["id"])})
    return tables[str(merge.get("query_name", merge["name"]))]()[0].rows


SITES = {"open_project_path": site_open, "_refresh_sources": site_refresh, "_commit_transform_session": site_commit,
         "_refresh_transform_query_preview": site_preview, "transform_data_dialog": site_editor,
         "_raw_candidate_for_source": site_raw, "_rebuild_committed_targets": site_committed_targets,
         "_rebuild_query_dependents": site_dependents, "_query_tables_for": site_query_tables}


@pytest.mark.parametrize("site", list(SITES))
def test_every_caller_of_the_query_evaluation_reads_the_key(studio, tmp_path, monkeypatch, site) -> None:
    """Not reached with typed keys: _reference_plan (a reference has no keys to compare) and
    _evaluate_calculated_table_for_edit (calculated tables only)."""
    controller, merge = typed_merge(studio, tmp_path, monkeypatch)
    original = type(controller)._query_candidate
    callers = []

    def spy(self, *args, **kwargs):
        callers.append(sys._getframe(1).f_code.co_name)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(controller), "_query_candidate", spy)
    rows = SITES[site](controller, merge, tmp_path, studio)
    assert {"_query_tables_for": "resolve"}.get(site, site) in callers, callers  # resolve: its inner function
    assert qty_rows(rows) == sorted(OLD_WANT["inner"], key=str)


@pytest.mark.parametrize("kind", ["csv", "excel", "json", "xml", "folder"])
def test_an_old_project_without_a_typed_key_is_the_same(studio, tmp_path, monkeypatch, kind) -> None:
    """No step types a key: the merge reads the cells as saved, so text matches text; Excel and JSON number cells stay."""
    controller = studio()
    if kind == "folder":
        for name in ("left", "right"):
            (tmp_path / name).mkdir()
            write_table(tmp_path / name, "csv", name)
            assert controller._commit_import(tmp_path / name, parse_folder(tmp_path / name)), controller.statusMessage
    else:
        for name in ("left", "right"):
            import_table(controller, tmp_path, kind, name)
    saved_cells = [[dict(row) for row in c.rows] for c in controller._loaded_candidates.values()]
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    merge = controller._project["data_sources"][-1]
    assert qty_rows(controller._loaded_candidates[str(merge["id"])].rows) == sorted(OLD_WANT["inner"], key=str)
    assert [c.rows for c in controller._loaded_candidates.values()][:2] == saved_cells


@pytest.mark.parametrize("kind", ["excel", "json"])
def test_number_cells_of_the_file_are_not_made_by_a_step(studio, tmp_path, monkeypatch, kind) -> None:
    """Number cells against text cells with no step: blank, as fix37 (a step made nothing)."""
    controller = studio()
    import_table(controller, tmp_path, kind, "left", numbers=True)
    import_table(controller, tmp_path, "csv", "right")
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert output(controller).rows == []


def test_a_refresh_through_an_excluded_query_with_missing_ancestor_rows(studio, tmp_path, monkeypatch) -> None:
    """The rows of an excluded query's parents are not in the refresh: they are still looked up, not read as empty."""
    controller = studio()
    import_table(controller, tmp_path, "excel", "left", numbers=True)
    import_table(controller, tmp_path, "csv", "right")
    edit(controller, lambda dialog: (select(dialog, "left"), dialog._create_reference_query()))
    reference = controller._project["data_sources"][-1]
    pick_name = str(reference["name"])

    def pick(dialog):
        for box, name in ((dialog.left_combo, pick_name), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        match_on_num(dialog)
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)
    assert controller.merge_queries_dialog(), controller.statusMessage
    merge = str(controller._project["data_sources"][-1]["id"])
    before = controller._loaded_candidates[merge].rows
    assert controller.setQueryRefreshIncluded(str(reference["id"]), False), controller.statusMessage
    controller._active_source_id = merge
    controller.refresh_source()
    assert [row["qty"] for row in before] == [None, None, None]
    assert controller._loaded_candidates[merge].rows == before


@pytest.mark.parametrize("kind", ["excel", "json"])
def test_the_dialog_keeps_number_cells_as_apply_does(studio, tmp_path, monkeypatch, kind) -> None:
    """The editor shows an Excel import as raw rows plus import steps: its number cells are still the file's own."""
    controller = studio()
    import_table(controller, tmp_path, kind, "left", numbers=True)
    import_table(controller, tmp_path, "csv", "right")
    choose("inner", monkeypatch)
    seen = []

    def then(dialog):
        select(dialog, "left")
        dialog._merge_queries()
        seen.extend(dialog._query_states[dialog._query_order[-1]]["preview_candidate"].rows)

    edit(controller, then)
    assert seen == []
    assert output(controller).rows == []


# the step only carries the file's own numbers into the key column: (the file's headers, the step)
CARRIED = {
    "script rename": (("id", "name"), script_step('Table.RenameColumns(Source, {{"id", "num"}})')),
    "script duplicate": (("id", "name"), script_step('Table.DuplicateColumn(Source, "id", "num")')),
    "script rename onto a text column's name": (
        ("id", "num"), script_step('Table.RenameColumns(Source, {{"num", "name"}, {"id", "num"}})')),
    "duplicate column step": (("id", "name"), {"op": "duplicate_column", "column": "id", "new_name": "num"}),
    "rename step": (("id", "name"), {"op": "rename_column", "column": "id", "new_name": "num"}),
    "late promote headers": (("h1", "h2"), {"op": "promote_headers"}),
}


@pytest.mark.parametrize("case", list(CARRIED))
@pytest.mark.parametrize("kind", ["excel", "json"])
def test_a_step_that_carries_the_files_numbers_did_not_make_them(studio, tmp_path, monkeypatch, kind, case) -> None:
    """Old number keys against CSV text keys: no rows, as before UX25.B10."""
    controller = studio()
    headers, step = CARRIED[case]
    rows = [headers, *([("num", "name")] if case == "late promote headers" else []), (1, "a"), (2, "b"), (3, "c")]
    path = tmp_path / f"left.{FILE_KINDS[kind]}"
    if kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = "left"
        for row in rows:
            book.active.append(row)
        book.save(path)
    else:
        path.write_text(json.dumps([dict(zip(headers, row)) for row in rows[1:]]))
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    import_table(controller, tmp_path, "csv", "right")

    def then(dialog):
        select(dialog, "left")
        if case == "late promote headers":
            add(dialog, {"op": "keep_top_rows", "count": 10})  # so the promote is not the first step
        add(dialog, dict(step))

    edit(controller, then)
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert rows_of(controller) == []
    assert reopened(studio, controller, tmp_path) == []


@pytest.mark.parametrize("kind", ["excel", "json"])
def test_text_a_step_parsed_into_a_new_key_column_still_matches(studio, tmp_path, monkeypatch, kind) -> None:
    controller = studio()
    for name in ("left", "right"):
        import_table(controller, tmp_path, kind, name)

    def then(dialog):
        select(dialog, "left")
        add(dialog, script_step(
            'Table.AddColumn(Table.RenameColumns(Source, {{"num", "id"}}), "num", each Number.From([id]))'))

    edit(controller, then)
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    want = sorted(OLD_WANT["inner"], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


@pytest.mark.parametrize("kind", ["excel", "json"])
def test_an_unrelated_number_column_does_not_hide_that_a_script_typed_the_key(
        studio, tmp_path, monkeypatch, kind) -> None:
    """Text keys "1", "2", "3" beside a number column 1, 2, 3: the typed key still matches the CSV text key."""
    controller = studio()
    rows = [("num", "name", "line"), ("1", "a", 1), ("2", "b", 2), ("3", "c", 3)]
    path = tmp_path / f"left.{FILE_KINDS[kind]}"
    if kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = "left"
        for row in rows:
            book.active.append(row)
        book.save(path)
    else:
        path.write_text(json.dumps([dict(zip(rows[0], row)) for row in rows[1:]]))
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    import_table(controller, tmp_path, "csv", "right")
    edit(controller, lambda dialog: (select(dialog, "left"), add(dialog, dict(HOW["script typed"]))))
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    want = sorted(OLD_WANT["inner"], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


# ---- UX26.B2 OI-668: a renamed number key beside a text column that holds all its values ------------------------------

@pytest.mark.parametrize("case", ["script rename", "script duplicate", "duplicate column step", "rename step"])
@pytest.mark.parametrize("kind", ["excel", "json"])
def test_a_carried_number_key_beside_a_text_column_of_its_values_is_not_read(
        studio, tmp_path, monkeypatch, kind, case) -> None:
    """Number keys 1, 2, 3 against CSV text keys: no rows, the same as the merge without the step."""
    controller = studio()
    step = CARRIED[case][1]
    rows = [("id", "code", "name"), (1, "1", "a"), (2, "2", "b"), (3, "3", "c")]
    path = tmp_path / f"left.{FILE_KINDS[kind]}"
    if kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = "left"
        for row in rows:
            book.active.append(row)
        book.save(path)
    else:
        path.write_text(json.dumps([dict(zip(rows[0], row)) for row in rows[1:]]))
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    import_table(controller, tmp_path, "csv", "right")
    edit(controller, lambda dialog: (select(dialog, "left"), add(dialog, dict(step))))
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    assert rows_of(controller) == []
    assert reopened(studio, controller, tmp_path) == []


@pytest.mark.parametrize("kind", ["excel", "json"])
def test_a_custom_column_key_beside_an_equal_number_column_is_read(studio, tmp_path, monkeypatch, kind) -> None:
    """The key is built from text; ``line`` holds the same numbers row by row but is not what it was carried from."""
    controller = studio()
    rows = [("code", "name", "line"), ("1", "a", 1), ("2", "b", 2), ("3", "c", 3)]
    path = tmp_path / f"left.{FILE_KINDS[kind]}"
    if kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = "left"
        for row in rows:
            book.active.append(row)
        book.save(path)
    else:
        path.write_text(json.dumps([dict(zip(rows[0], row)) for row in rows[1:]]))
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    import_table(controller, tmp_path, "csv", "right")
    edit(controller, lambda dialog: (select(dialog, "left"), add(
        dialog, script_step('Table.AddColumn(Source, "num", each Number.From([code]))'))))
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    want = sorted(OLD_WANT["inner"], key=str)
    assert rows_of(controller) == want
    assert reopened(studio, controller, tmp_path) == want


# ---- UX26.B2 row 2: the branches of the query evaluation that no test reached ---------------------------------------

def exclude_and_forget(controller, merge):
    """The merge is left out of refresh and its cached raw rows are gone, so the next reader evaluates it again."""
    assert controller.setQueryRefreshIncluded(str(merge["id"]), False), controller.statusMessage
    controller._raw_candidates.pop(str(merge["id"]), None)


def branch_frozen_editor(controller, merge, tmp_path, studio):
    exclude_and_forget(controller, merge)
    return site_editor(controller, merge, tmp_path, studio)


def branch_frozen_preview(controller, merge, tmp_path, studio):
    exclude_and_forget(controller, merge)
    return site_preview(controller, merge, tmp_path, studio)


def branch_preview_of_a_reference(controller, merge, tmp_path, studio):
    edit(controller, lambda dialog: (select(dialog, str(merge["name"])), dialog._create_reference_query()))
    reference = controller._project["data_sources"][-1]
    return controller._refresh_transform_query_preview(str(reference["id"]))[0].rows


def branch_new_merge_then_apply(controller, merge, tmp_path, studio):
    pick = local_table_dialogs.MergeQueriesDialog.exec

    def rename(dialog):
        dialog.query_name_edit.setText("Second merge")
        return pick(dialog)

    local_table_dialogs.MergeQueriesDialog.exec = rename

    def then(dialog):
        dialog._merge_queries()
        assert not dialog.error_label.text(), dialog.error_label.text()

    try:
        edit(controller, then)
    finally:
        local_table_dialogs.MergeQueriesDialog.exec = pick
    return controller._loaded_candidates[str(controller._project["data_sources"][-1]["id"])].rows


def branch_parent_reordered_then_apply(controller, merge, tmp_path, studio):
    edit(controller, lambda dialog: (select(dialog, "left"), add(dialog, {"op": "sort_rows", "column": "num",
                                                                          "direction": "desc"})))
    return controller._loaded_candidates[str(merge["id"])].rows


BRANCHES = {"transform_data_dialog, excluded": (branch_frozen_editor, "transform_data_dialog"),
            "preview, excluded target": (branch_frozen_preview, "_refresh_transform_query_preview"),
            "preview, dependency": (branch_preview_of_a_reference, "_refresh_transform_query_preview"),
            "commit, new merge": (branch_new_merge_then_apply, "_commit_transform_session"),
            "commit, parent reordered": (branch_parent_reordered_then_apply, "_commit_transform_session")}


@pytest.mark.parametrize("branch", list(BRANCHES))
def test_the_other_branches_of_the_query_evaluation_read_the_key(studio, tmp_path, monkeypatch, branch) -> None:
    controller, merge = typed_merge(studio, tmp_path, monkeypatch)
    run, caller = BRANCHES[branch]
    original = type(controller)._query_candidate
    callers = []

    def spy(self, *args, **kwargs):
        callers.append(sys._getframe(1).f_code.co_name)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(controller), "_query_candidate", spy)
    rows = run(controller, merge, tmp_path, studio)
    assert caller in callers, callers
    assert qty_rows(rows) == sorted(OLD_WANT["inner"], key=str)


# --- UX27.B1 OI-691: ``line`` equals the text column ``code`` row by row; the step names which one the key came from


@pytest.mark.parametrize("kind", ["excel", "json"])
@pytest.mark.parametrize("expression,key,made", [
    ('Table.AddColumn(Table.RemoveColumns(Source, {"line"}), "line", each Number.From([code]))', "line", True),
    ('Table.RenameColumns(Table.RemoveColumns(Table.TransformColumnTypes(Source, {{"code", Int64.Type}}), '
     '{"line"}), {{"code", "line"}})', "line", True),
    ('Table.AddColumn(Source, "num", each [line])', "num", False),
    # the step that read ``line`` runs after ``code`` was renamed to it
    ('Table.TransformColumnTypes(Table.RenameColumns(Table.RemoveColumns(Source, {"line"}), {{"code", "line"}}), '
     '{{"line", Int64.Type}})', "line", True),
    ('Table.AddColumn(Table.RenameColumns(Table.RemoveColumns(Source, {"line"}), {{"code", "line"}}), '
     '"k", each Number.From([line]))', "k", True),
])
def test_the_step_names_the_column_a_key_was_made_from(studio, tmp_path, monkeypatch, kind, expression, key, made):
    controller = studio()
    rows = [("code", "name", "line"), ("1", "a", 1), ("2", "b", 2), ("3", "c", 3)]
    path = tmp_path / f"left.{FILE_KINDS[kind]}"
    if kind == "excel":
        book = openpyxl.Workbook()
        book.active.title = "left"
        for row in rows:
            book.active.append(row)
        book.save(path)
    else:
        path.write_text(json.dumps([dict(zip(rows[0], row)) for row in rows[1:]]))
    assert controller._commit_import(path, parse_file(path, {})), controller.statusMessage
    import_table(controller, tmp_path, "csv", "right")
    edit(controller, lambda dialog: (select(dialog, "left"), add(dialog, script_step(expression))))

    def pick(dialog):
        for box, name in ((dialog.left_combo, "left"), (dialog.right_combo, "right")):
            box.setCurrentIndex(box.findText(name))
        for side, name in (("left", key), ("right", "num")):
            box = dialog._key_pair_rows[0][side]
            box.setCurrentIndex(box.findText(name))
        dialog.join_kind_combo.setCurrentIndex(dialog.join_kind_combo.findData("inner"))
        return accept(dialog)

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", pick)
    assert controller.merge_queries_dialog(), controller.statusMessage
    # plain Python: a key built from the text ``code`` is a number and matches; a copy of ``line`` against text does not
    assert rows_of(controller) == (sorted(OLD_WANT["inner"], key=str) if made else [])


# --- UX27.B1 OI-669: a key holding a whole number past float range, or a signalling NaN


@pytest.mark.parametrize("huge", [10 ** 400, Decimal("sNaN")], ids=["401 digits", "signalling NaN"])
def test_a_key_past_float_range_does_not_break_the_old_merge_rule(huge):
    from analytics_studio.transformations import _made_from_import
    # the column is not in the import's cells and holds no text's number: made from nothing the file held
    assert _made_from_import([], [{"code": "1"}], "k", [{"k": huge}], "k") is True


def test_the_key_hint_agrees_with_what_a_null_key_matches(studio, tmp_path, monkeypatch) -> None:
    """UX27.B1 OI-660: null matches null (test_null_keys_on_both_sides_still_match), so the hint must not deny it."""
    controller = studio()
    typed_blanks(controller, tmp_path, ("1", ""), ("2026-01-05", ""))
    hints = []

    def look(dialog):
        hints.extend(w.text() for w in dialog.findChildren(QLabel) if "compare exactly" in w.text())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(local_table_dialogs.MergeQueriesDialog, "exec", look)
    assert not controller.merge_queries_dialog()
    assert len(hints) == 1 and hints[0].endswith("a null key matches only a null key.")


def test_the_editor_opens_on_a_merge_query_with_its_warning_note(studio, tmp_path, monkeypatch) -> None:
    """UX27.B1 OI-661: the note is there at once, not only after switching queries."""
    controller = studio()
    _then, words = null_keys_pair(controller, tmp_path, "number against date")
    choose("inner", monkeypatch)
    assert controller.merge_queries_dialog(), controller.statusMessage
    seen = []

    def look(dialog):
        seen.append((dialog.query_name_edit.text(), dialog.preview_stale_note.text(),
                     dialog.preview_stale_note.isVisibleTo(dialog)))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", look)
    controller.transform_data_dialog()
    assert seen and seen[0][1:] == (words, True), seen
