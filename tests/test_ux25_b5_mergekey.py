"""UX25.B5 OI-640 across the family: {step} x {side} x {merge kind} x {key type}, plus Append and Reference, through
the Transform data session the app applies. Expected rows are plain Python on the synthetic rows: a left row is named
by ``name`` and a right row by ``qty``, so the check says which right row joined which left row."""
from __future__ import annotations

import itertools
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox

from analytics_studio import local_table_dialogs
from analytics_studio.file_import import parse_file

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401
from tests.test_ux25_b3_combine import LEFT, RIGHT, accept, load, select

SHOTS = Path("/Users/armaan/pbi_scratch/ux25_shots")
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
    return (f"The merge keys cannot be compared: num is {left} and num is {right}. "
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
    return (f"The merge keys cannot be compared: num is {left} and num is {right}. "
            "Only null or blank keys can match. Change one of them to the same type.")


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
