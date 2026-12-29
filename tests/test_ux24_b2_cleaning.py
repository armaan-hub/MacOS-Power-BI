"""UX24.B2 family table: the cleaning commands by column type, small (the step the ribbon writes) and large (the
controller slots, 50,000 rows). Expected cells are plain Python on the synthetic rows; halves follow the saved Power BI
answers tests/pq_change_type_answers.json c0609 / c0613 (Int64.From of 2.5 is 2, of -2.5 is -2: ties go to even).

``python3 tests/test_ux24_b2_cleaning.py`` prints the whole table (PASS / FAIL / CANNOT-ASK per case)."""
from __future__ import annotations

import sys
import tempfile
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import ReplaceValuesDialog, TransformDataDialog
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.store import pq_plan
from test_controller_store_remove_column import make_controller, record
from ux25_b1_options import new_import_options

ERR = "ERR"
TEXT = ["ab-1", " Cd-2", "ab-1", "EF-3", "gh-4", " Cd-2", "x-5", "y-6", "ab-1", "z-7"]
DAYS = [5, 6, 5, 10, 11, 6, 7, 8, 5, 9]
W = [f"w{i}" for i in range(10)]

# the cells as Python values (the plain-Python truth), and the model type
VALUES = {
    "text": TEXT,
    "whole_number": [5, -2, 5, 10, 0, -2, 7, 8, 5, 9],
    "decimal_number": [1.5, -2.25, 1.5, 10.0, 0.5, -2.25, 7.75, 8.5, 1.5, 9.25],
    "date": [date(2026, 1, d) for d in DAYS],
    "datetime": [datetime(2026, 1, d, 8, 30) for d in DAYS],
    "boolean": [True, False, True, True, False, False, True, False, True, False],
    "nulls": [5, None, 5, None, 0, None, 7, 8, 5, 9],
    "errors": [5, ERR, 5, ERR, 0, -2, 7, 8, 5, 9],
    "any": ["ab-1", 5, "ab-1", 5, True, None, "x-5", 1.5, "ab-1", 9],
}
KINDS = list(VALUES)
MODEL = {k: {"nulls": "whole_number", "errors": "whole_number"}.get(k, k) for k in KINDS}
ERROR_TEXTS = ["5", "x", "5", "y", "0", "-2", "7", "8", "5", "9"]
SMALL_KINDS = [k for k in KINDS if k != "text"]
LARGE_KINDS = [k for k in KINDS if k != "any"]
SMALL_COMMANDS = ["replace", "fill", "trim", "clean", "split", "merge", "change_type", "remove_duplicates",
                  "remove_blank_rows", "filter", "case", "extract", "unpivot"]
LARGE_COMMANDS = ["replace", "fill", "trim", "clean", "change_type", "remove_duplicates", "remove_blank_rows", "filter"]
MEMORY_COMMANDS = ["split", "merge", "case", "extract", "unpivot"]
REPEAT = 5000


def _app():
    return QApplication.instance() or QApplication(["b2"])


@pytest.fixture(autouse=True)
def _qt():
    yield _app()


def text_of(value):
    """The CSV / source text of a value."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def canon(value, type_name):
    """One comparable form of a cell of either path, read as ``type_name``."""
    if value is None:
        return None
    if value == ERR or is_cell_error(value):
        return ERR
    if type_name == "text":
        return value if isinstance(value, str) else text_of(value)
    if type_name == "any":
        text = text_of(value)
        try:
            return str(Decimal(text).normalize())
        except ArithmeticError:
            return text.lower() if text.lower() in ("true", "false") else text
    if type_name in ("whole_number", "decimal_number"):
        return float(value)
    if type_name == "boolean":
        return str(value).lower() == "true"
    if type_name == "date":
        return str(value)[:10]
    if type_name == "datetime":
        text = str(value).replace("T", " ")
        return text if len(text) > 10 else text + " 00:00:00"
    raise AssertionError(type_name)


# ---- plain Python expectations -------------------------------------------------------------------------------------

def replacement_of(kind):
    """(search value, replacement value) of row 0, as Python values."""
    first = VALUES[kind][0]
    return first, {"text": "zz", "whole_number": 50, "nulls": 50, "errors": 50, "decimal_number": 15.0,
                   "date": date(2026, 2, 1), "datetime": datetime(2026, 2, 1, 8, 30), "boolean": False, "any": 50}[kind] \
        if kind != "any" else (5, 50)[1]


def search_of(kind):
    return 5 if kind == "any" else VALUES[kind][0]


def filter_of(kind):
    """(operator, value text, plain predicate)."""
    if kind in ("whole_number", "nulls", "errors"):
        return "greater_than", "5", lambda v: v > 5
    if kind == "decimal_number":
        return "greater_than", "1.5", lambda v: v > 1.5
    if kind == "date":
        return "date_after", "2026-01-07", lambda v: v > date(2026, 1, 7)
    if kind == "datetime":
        return "date_after", "2026-01-07", lambda v: v > datetime(2026, 1, 7)  # later than that day's midnight
    if kind == "any":
        return "equals", "5", lambda v: v == 5 and v is not True
    first = VALUES[kind][0]
    return "equals", text_of(first), lambda v: v == first


def change_target(kind):
    return {"text": "whole_number", "whole_number": "text", "decimal_number": "whole_number", "date": "datetime",
            "datetime": "date", "boolean": "whole_number", "nulls": "text", "errors": "text", "any": "text"}[kind]


def changed(value, kind):
    if value is None:
        return None
    if value == ERR or kind == "text":
        return ERR
    if kind == "decimal_number":
        return round(value)  # ties to even: saved answers c0609, c0613
    if kind == "boolean":
        return 1 if value else 0
    if kind == "date":
        return datetime(value.year, value.month, value.day)
    if kind == "datetime":
        return value.date()
    return text_of(value)


def column(values, type_name):
    return [canon(v, type_name) for v in values]


def rows_of(kind, ids=range(10)):
    """[(Id, V canon, W)] of the base rows."""
    v = column(VALUES[kind], MODEL[kind])
    return [(i, v[i], W[i]) for i in ids]


def fill_plain(cells, down=True):
    order = cells if down else cells[::-1]
    out, last = [], None
    for cell in order:
        last = cell if cell is not None else last
        out.append(cell if cell is not None else last)
    return out if down else out[::-1]


def dedupe_plain(cells):
    seen, keep = set(), []
    for i, cell in enumerate(cells):
        key = (type(cell).__name__, cell) if cell != ERR else (ERR, i)
        if key not in seen:
            seen.add(key)
            keep.append(i)
    return keep


BLANKED = (4, 7)


# ---- the small (in-memory) path ------------------------------------------------------------------------------------

def small_source(kind, repeat=1, blank=False, retag=False):
    headers = ["V", "W"] if blank else ["Id", "V", "W"]
    rows = []
    for n in range(repeat):
        for i in range(10):
            if kind == "errors":
                v = ERROR_TEXTS[i]
            elif kind == "any":
                v = VALUES[kind][i]
            else:
                v = text_of(VALUES[kind][i])
            row = {"V": v, "W": W[i]}
            if blank and i in BLANKED:
                row = {"V": None if kind == "any" else "", "W": ""}
            if not blank:
                row = {"Id": str(n * 10 + i), **row}
            rows.append(row)
    initial = {h: "text" for h in headers}
    if kind == "any":
        initial["V"] = "any"
    prefix = [] if kind in ("any", "text") else [{"op": "convert_type", "column": "V", "type": MODEL[kind]}]
    if retag:  # the Changed Type step an import writes: the column is typed, its cells stay the text of the file
        prefix = [{"op": "transform_column_types", "columns": [["V", MODEL[kind]]], "retag": True}]
    options = new_import_options()  # UX25.B1: the options a new import really has, small and retag alike
    return ImportCandidate(kind="csv", headers=headers, rows=rows, options=options, notices=[]), prefix, initial


def small_run(kind, steps, repeat=1, blank=False, retag=False, command="", type_replaced=False):
    """(headers, rows, types) after ``steps``, or (None, the refusal sentence, None)."""
    candidate, prefix, initial = small_source(kind, repeat, blank, retag)
    if type_replaced:  # setColumnType overwrites a last Change Type step of the same column, so it is not applied
        prefix = []
    try:
        if command == "replace":
            before = transformations.apply_transformations(candidate, prefix, initial_types=initial)
            steps = [ribbon_replace(kind, [row["V"] for row in before.rows])]
        result = transformations.apply_transformations(candidate, prefix + steps, initial_types=initial)
        types = transformations.column_types_after_steps(
            candidate.headers, transformations.validate_steps(prefix + steps), output_headers=result.headers,
            initial_types=initial, unpivot_sources=getattr(result, "unpivot_sources", None))
    except transformations.TransformationError as exc:
        return None, str(exc), None
    return result.headers, result.rows, types


def ribbon_replace(kind, cells):
    """The step the Replace Values dialog writes on a column that holds ``cells``."""
    dialog = ReplaceValuesDialog("V", MODEL[kind], cells=cells)
    search, new = search_of(kind), replacement_of(kind)[1]
    dialog.find_edit.setText(text_of(search))
    dialog.replace_edit.setText(text_of(new))
    if MODEL[kind] == "text":
        dialog.match_entire_box.setChecked(True)
    try:
        return dialog.step()
    finally:
        dialog.deleteLater()


def small_steps(command, kind):
    if command == "replace":
        return []  # written by the dialog from the column's cells, in small_run
    if command == "fill":
        return [{"op": "fill_down", "columns": ["V"]}, {"op": "fill_up", "columns": ["V"]}]
    if command in ("trim", "clean"):
        return [{"op": f"{command}_text", "column": "V"}]
    if command == "split":
        return [{"op": "split_column_by_each_delimiter", "column": "V", "delimiter": "-"}]
    if command == "merge":
        return [{"op": "merge_columns", "columns": ["V", "W"], "separator": "|", "new_name": "M"}]
    if command == "change_type":
        return [{"op": "convert_type", "column": "V", "type": change_target(kind)}]
    if command == "remove_duplicates":
        return [{"op": "remove_duplicates", "columns": ["V"]}]
    if command == "remove_blank_rows":
        return [{"op": "remove_blank_rows"}]
    if command == "filter":
        operator, value, _ = filter_of(kind)
        return [{"op": "filter_rows", "column": "V", "operator": operator, "value": value}]
    if command == "case":
        return [{"op": "uppercase_text", "column": "V"}, {"op": "lowercase_text", "column": "V"}]
    if command == "extract":
        return [{"op": "transform_column_function", "column": "V", "function": "first_characters", "args": [2]}]
    return [{"op": "unpivot_columns", "columns": ["V", "W"], "attribute_name": "Attribute", "value_name": "Value"}]


class CannotAsk(Exception):
    """Plain Python cannot say the answer and no saved answer or pinned refusal does."""


def no_loss(kind, got):
    """A command whose result nobody can name must not silently lose or change a cell."""
    before = column(VALUES[kind], MODEL[kind])
    assert got == before, f"cells changed without a word: {got} from {before}"


# UX25.B3: steps over the error column itself that Power BI cannot answer (tests/pq_error_cells_answers.json ep1_10,
# ep1_11, ep1_13 are UNREPRESENTABLE, ep1_55 is an error): the editor refuses them in these words
ERROR_COLUMN_REFUSALS = {
    "remove_duplicates": "Removing duplicates is not available for 'V': it holds cells that could not be converted. "
                         "Replace or remove the errors first.",
    "filter": "Cannot evaluate row 2 of column 'V': Cannot convert value 'x' in row 2 of column 'V' to whole_number.",
}


def check_refused_in_editor(command, kind):
    """The step is added the way the editor adds it: the exact sentence, and nothing changes."""
    candidate, prefix, _initial = small_source(kind)
    dialog = TransformDataDialog(candidate)
    for step in prefix:
        assert dialog._add_step(dict(step)), dialog.error_label.text()
    before = (list(dialog._steps), [repr(dict(row)) for row in dialog._preview_candidate.rows])
    assert not dialog._add_step(small_steps(command, kind)[0]), "the step was added"
    assert dialog.error_label.text() == ERROR_COLUMN_REFUSALS[command]
    assert (list(dialog._steps), [repr(dict(row)) for row in dialog._preview_candidate.rows]) == before


def check_small(command, kind, repeat=1, retag=False):
    """Raises AssertionError (FAIL) or CannotAsk; returns None (PASS)."""
    if kind == "errors" and command in ERROR_COLUMN_REFUSALS:
        return check_refused_in_editor(command, kind)
    mt = MODEL[kind]
    blank = command == "remove_blank_rows"
    headers, rows, types = small_run(kind, small_steps(command, kind), repeat, blank, retag, command)
    n = 10 * repeat
    before = column(VALUES[kind], mt) * repeat
    if headers is None:  # refused in words; a refusal changes nothing
        if command == "clean" and mt != "text" and rows.startswith("Clean Text requires a text-typed column"):
            return  # the sentence pinned by tests/test_ux22_a4_trim_refusal.py
        if command == "replace" and kind == "any" and "holds numbers and text" in rows:
            return  # OI-009 / OI-605: typed text against a number in an Any column is refused in words
        type_name = mt.replace("_", " ")
        pinned = {  # tests/test_pq_store_diff_tool_d1f.py, tests/test_ux5_clean_commands.py
            "case": "Uppercase Text requires a text-typed column. Place it before a type conversion.",
            "extract": f"First Characters needs a text column; column 'V' is {type_name}.",
        }
        if mt != "text" and rows == pinned.get(command):
            return
        if command in ("trim", "clean", "replace", "split", "merge", "case", "extract", "fill", "filter",
                       "remove_duplicates", "unpivot") and mt != "text":
            raise CannotAsk(f"refused: {rows}")
        raise AssertionError(f"refused: {rows}")

    def v_cells(name="V"):
        type_name = types.get(name, "text")
        # an imported typed column keeps "" for a blank until a marked step reads it (UX24.B4)
        return [None if retag and r[name] == "" and type_name != "text" else canon(r[name], type_name) for r in rows]

    if command == "replace":
        assert kind != "any", "typed text 5 against the number 5 changed nothing and said nothing"
        search, new = canon(search_of(kind), mt), canon(replacement_of(kind)[1], mt)
        assert types["V"] == mt, types["V"]
        assert v_cells() == [new if c == search and type(c) is type(search) else c for c in before]
    elif command == "fill":
        assert types["V"] == mt, types["V"]
        assert v_cells() == fill_plain(fill_plain(before), down=False)
    elif command == "trim" and mt != "text":
        # OI-317 (saved key oi317_Trim): on a new import a text command gives an Error cell for a number, date or
        # true/false; text in an Any column is trimmed and null stays
        source = VALUES[kind] * repeat
        for row, value in zip(rows, source):
            if value is None:
                assert row["V"] is None, row["V"]
            elif mt == "any" and isinstance(value, str) and value != ERR:
                assert row["V"] == value.strip(), row["V"]
            else:
                assert is_cell_error(row["V"]), f"{value!r} became {row['V']!r}"
    elif command in ("trim", "clean"):
        if mt != "text":
            assert [canon(r["V"], mt) for r in rows] == before, "cells changed without a word"
            raise CannotAsk("unchanged")
    elif command == "split":
        parts = [h for h in headers if h not in ("Id", "W")]
        texts = [None if c is None else c for c in (text_of(v) if v is not None and v != ERR else v
                                                     for v in VALUES[kind] * repeat)]
        for row, source in zip(rows, texts):
            pieces = [p for p in (row[h] for h in parts) if p is not None]
            if source is None:
                assert not [p for p in pieces if p != ""], pieces
            elif source != ERR:
                joined = "-".join(text_of(p) for p in pieces)
                # the written form (TRUE / true, .0, a date/time's T) is not judged here: only that nothing is lost
                plain = [t.lower().replace("t", " ").replace(".0", "").replace(" 00:00:00", "") for t in (joined, source)]
                assert plain[0] == plain[1], f"text lost: {source!r} became {pieces}"
            else:
                assert any(is_cell_error(p) for p in pieces), f"the error cell was lost: {pieces}"
        if mt != "text":
            raise CannotAsk(f"pieces {[[row[h] for h in parts] for row in rows[:2]]}")
    elif command == "merge":
        merged = [r["M"] for r in rows]
        for i, m in enumerate(merged):
            source = VALUES[kind][i % 10]
            if source is None:
                assert m == f"|{W[i % 10]}", m
            elif source == ERR:
                assert is_cell_error(m), f"the error cell was lost: {m!r}"
            elif mt == "text":
                assert m == f"{source}|{W[i % 10]}", m
            else:
                assert m.endswith(f"|{W[i % 10]}") and len(m) > len(W[i % 10]) + 1, m
        assert types.get("M", "text") == "text"
        if mt != "text" and kind != "nulls":
            raise CannotAsk(f"written form {merged[:2]}")
    elif command == "change_type":
        target = change_target(kind)
        want = [canon(changed(v, kind), target) for v in VALUES[kind] * repeat]
        assert types["V"] == target, types["V"]
        assert v_cells() == want, f"{v_cells()[:10]} != {want[:10]}"
    elif command == "remove_duplicates":
        keep = dedupe_plain(before)
        got = [(int(r["Id"]), canon(r["V"], mt)) for r in rows]
        assert got == [(i, before[i]) for i in keep], got
    elif command == "remove_blank_rows":
        want = [(before[i], W[i % 10]) for i in range(n) if i % 10 not in BLANKED]
        assert [(canon(r["V"], mt), r["W"]) for r in rows] == want
    elif command == "filter":
        predicate = filter_of(kind)[2]
        want = [i for i, v in enumerate(VALUES[kind] * repeat) if v is not None and v != ERR and predicate(v)]
        assert [int(r["Id"]) for r in rows] == want, [int(r["Id"]) for r in rows]
    elif command == "case":
        if mt != "text":
            assert v_cells() == before and types["V"] == mt, f"cells or type changed without a word: {v_cells()[:4]} {types['V']}"
            raise CannotAsk("unchanged")
        assert v_cells() == [c.upper().lower() for c in before]
    elif command == "extract":
        if mt != "text":
            raise CannotAsk(f"gave {[r['V'] for r in rows[:2]]}")
        assert v_cells() == [c[:2] for c in before]
    else:  # unpivot
        want = []
        for i in range(n):
            if before[i] is not None:
                want.append((i, "V", before[i]))
            want.append((i, "W", W[i % 10]))
        got = [(int(r["Id"]), r["Attribute"], canon(r["Value"], mt) if r["Attribute"] == "V" else r["Value"])
               for r in rows]
        assert got == want, got[:6]
        if mt != "text":
            raise CannotAsk(f"type of Value is {types.get('Value')}")


# ---- the large (store) path ----------------------------------------------------------------------------------------

def wait(controller, timeout=120.0):
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while controller._large_import_job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    assert controller._large_import_job is None, "the job did not finish"


def model_types(controller):
    return controller._project["model"]["tables"][0]["column_types"]


def large_start(tmp_path, kind, blank):
    headers = ["V", "W"] if blank else ["Id", "V", "W"]
    rows = []
    for n in range(REPEAT):
        for i in range(10):
            row = [ERROR_TEXTS[i] if kind == "errors" else text_of(VALUES[kind][i]), W[i]]
            if blank and i in BLANKED:
                row = ["", ""]
            rows.append(row if blank else [str(n * 10 + i), *row])
    controller, sid = make_controller(tmp_path, headers, rows)
    if model_types(controller)["V"] != MODEL[kind]:
        assert controller.convertStoreColumnType(sid, "V", MODEL[kind]), controller.statusMessage
        wait(controller)
    assert model_types(controller)["V"] == MODEL[kind], model_types(controller)
    return controller, sid


def large_read(controller, name="V"):
    table = record(controller)["table"]
    type_name = model_types(controller)[name]
    with controller._project_store.read_lease() as store:
        names = {r[0] for r in store.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table])}
        mark = f"__failed:{name}"
        flag = f'"{mark}"' if mark in names else "NULL"
        got = store.execute(f'SELECT CAST("{name}" AS VARCHAR), {flag}, "__rn" FROM "{table}" ORDER BY "__rn"')
        return [ERR if failed else canon(value, type_name) for value, failed, _ in got], type_name


def large_column(controller, name):
    table = record(controller)["table"]
    with controller._project_store.read_lease() as store:
        return [r[0] for r in store.execute(f'SELECT "{name}" FROM "{table}" ORDER BY "__rn"')]


def pinned_refusals():
    trim = ("Trim text works on text. Power BI gives an error for every value of column 'V', which is not a "
            "text column. Change its type to Text first.")
    return {"trim": [trim], "clean": ["Clean Text requires a text-typed column"],
            "filter": [pq_plan.FAILED_FILTER_TEXT.format(column="V"),
                       # tests/test_controller_store_convert_decimal_equals.py
                       "Filter rows with the operator 'equals' on a column that is not text is coming later. "
                       "Column 'V' is not a text column."],
            "remove_duplicates": [pq_plan.FAILED_DEDUPE_FILLED_TEXT.format(column="V"),
                                  pq_plan.FAILED_DEDUPE_TEXT.format(column="V")],
            "change_type": [pq_plan.CONVERT_AGAIN_TEXT,
                            # tests/store_convert_types_support.py, tests/test_p1_store_convert_polish.py
                            "The column was already converted; converting it again is not available for large tables "
                            "yet.",
                            "None of the 50,000 values in this column can be converted to Whole number (forms that "
                            "depend on a regional setting, such as 1.000,50"]}


def large_calls(controller, sid, command, kind):
    if command == "replace":
        return [("replaceStoreValue", sid, "V", text_of(search_of(kind)), text_of(replacement_of(kind)[1]))]
    if command == "fill":
        return [("fillDownStoreColumn", sid, "V"), ("fillUpStoreColumn", sid, "V")]
    if command == "trim":
        return [("trimStoreColumn", sid, "V")]
    if command == "clean":
        return [("cleanStoreColumn", sid, "V")]
    if command == "change_type":
        return [("convertStoreColumnType", sid, "V", change_target(kind))]
    if command == "remove_duplicates":
        return [("removeStoreDuplicates", sid, ["V"])]
    if command == "remove_blank_rows":
        return [("removeStoreBlankRows", sid)]
    operator, value, _ = filter_of(kind)
    return [("filterStoreRows", sid, "V", operator, value)]


def check_large(command, kind, tmp_path):
    mt = MODEL[kind]
    blank = command == "remove_blank_rows"
    controller, sid = large_start(tmp_path, kind, blank)
    try:
        before = column(VALUES[kind], mt) * REPEAT
        state = (record(controller)["table"], dict(model_types(controller)))
        for slot, *args in large_calls(controller, sid, command, kind):
            started = getattr(controller, slot)(*args)
            message = controller.statusMessage
            wait(controller)
            message = controller.statusMessage if started else message
            if not started or record(controller)["table"] == state[0] and command != "fill":
                assert (record(controller)["table"], dict(model_types(controller))) == state, "refused but changed"
                assert message.strip(), "nothing happened and nothing was said"
                # Power BI's answer is known for these (c0603, c0609; the day of a date and time): a refusal fails
                answerable = command == "change_type" and kind in ("decimal_number", "datetime", "boolean")
                if not answerable and any(message.startswith(text) for text in pinned_refusals().get(command, [])):
                    return
                assert not answerable, f"large refused: {message}"
                if mt != "text" or command == "change_type":  # a refusal in words against a small answer is allowed
                    raise CannotAsk(f"large refused: {message}")
                raise AssertionError(f"large refused: {message}")
        got, type_name = large_read(controller)
        n = 10 * REPEAT
        if command == "replace":
            search, new = canon(search_of(kind), mt), canon(replacement_of(kind)[1], mt)
            assert type_name == mt and got == [new if c == search else c for c in before], got[:10]
        elif command == "fill":
            assert type_name == mt and got == fill_plain(fill_plain(before), down=False), got[:10]
        elif command in ("trim", "clean"):
            if mt == "text":
                assert got == [c.strip() if command == "trim" else c for c in before], got[:10]
            else:
                assert got == before and type_name == mt, f"cells changed without a word: {got[:10]}"
                raise CannotAsk("unchanged")
        elif command == "change_type":
            target = change_target(kind)
            want = [canon(changed(v, kind), target) for v in VALUES[kind]] * REPEAT
            if kind == "errors":  # OI-762: the second Change Type reads the file's cell again, as setColumnType does
                want = ERROR_TEXTS * REPEAT
            assert type_name == target and got == want, f"{type_name}: {got[:10]} != {want[:10]}"
        elif command == "remove_duplicates":
            keep = dedupe_plain(before)
            assert got == [before[i] for i in keep], got[:12]
            assert [int(v) for v in large_column(controller, "Id")] == keep
            if kind == "errors":
                raise CannotAsk("error cells kept one each")
        elif command == "remove_blank_rows":
            want = [(before[i], W[i % 10]) for i in range(n) if i % 10 not in BLANKED]
            assert list(zip(got, large_column(controller, "W"))) == want, got[:10]
        else:
            predicate = filter_of(kind)[2]
            want = [i for i, v in enumerate(VALUES[kind] * REPEAT) if v is not None and v != ERR and predicate(v)]
            ids = [int(v) for v in large_column(controller, "Id")]
            assert ids == want, ids[:10]
            if kind == "errors":
                raise CannotAsk("filter over error cells answered")
    finally:
        controller._close_project_store()


# ---- the tests -----------------------------------------------------------------------------------------------------

def run_case(size, command, kind, tmp_path=None):
    if size == "combine":
        check_combine(command, kind)
    elif size == "retag":
        check_small(command, kind, retag=True)
    elif size == "small":
        check_small(command, kind)
    elif size == "large":
        check_large(command, kind, tmp_path)
    else:
        started = time.monotonic()
        try:
            check_small(command, kind, REPEAT)
        finally:
            seconds = time.monotonic() - started
            print(f"SECONDS {command} {kind} {seconds:.1f}")
            assert seconds < 15, f"{command} {kind} took {seconds:.1f} s"


@pytest.mark.xfail(strict=True, reason=(
    "OI-605: the replay keeps accepting a saved step that changes nothing, so that an old project still loads; the "
    "Replace Values dialog refuses it (tests/test_ux24_b6_replace_dialog.py)"))
def test_replace_after_unpivot_is_refused_not_silent():
    """OI-605: Unpivot of a number and a text column gives an Any column that holds plain numbers."""
    candidate = ImportCandidate(kind="csv", headers=["Id", "V", "W"], rows=[{"Id": "0", "V": "5", "W": "w0"}],
                                options={}, notices=[])
    steps = [{"op": "convert_type", "column": "V", "type": "whole_number"},
             {"op": "unpivot_columns", "columns": ["V", "W"], "attribute_name": "Attribute", "value_name": "Value"},
             {"op": "replace_value", "column": "Value", "value": "5", "replacement": "50", "replacer": "value"}]
    with pytest.raises(transformations.TransformationError, match="holds numbers and text"):
        transformations.apply_transformations(candidate, steps, initial_types={"Id": "text", "V": "text", "W": "text"})


@pytest.mark.parametrize("cells", [["1.5", "2.5", ""], ["3", "2.5", ""]], ids=["present", "absent"])
def test_a_saved_replace_still_replaces_after_the_file_respells_the_number(cells):
    """OI-620: the step holds the column's spelling (or the typed text); plain Python: 1.50 == 1.5 is replaced."""
    dialog = ReplaceValuesDialog("V", "decimal_number", cells=cells)
    dialog.find_edit.setText("1.5")
    dialog.replace_edit.setText("9")
    step = dialog.step()
    dialog.deleteLater()
    respelled = ImportCandidate(kind="csv", headers=["V"], rows=[{"V": v} for v in ("1.50", "2.5", "")],
                                options=new_import_options(), notices=[])
    result = transformations.apply_transformations(respelled, [step], initial_types={"V": "decimal_number"})
    assert [row["V"] for row in result.rows] == ["9", "2.5", ""]


CASES = ([("small", c, k) for c in SMALL_COMMANDS for k in SMALL_KINDS]
         + [("large", c, k) for c in LARGE_COMMANDS for k in LARGE_KINDS]
         + [("memory", c, k) for c in MEMORY_COMMANDS for k in ("text", "whole_number")])
assert len(CASES) == 104 + 64 + 10

# the typed cases again on the source an import writes (counted apart from the 178)
RETAG_CASES = [("retag", c, k) for c in ("replace", "change_type", "fill", "unpivot")
               for k in ("whole_number", "decimal_number", "date", "datetime", "boolean", "nulls")]

# UX25.B3 OI-640: merge, append and reference of two new imports (counted apart from the 178)
COMBINE_CASES = [("combine", c, k) for c in ("merge", "append", "reference")
                 for k in ("whole_number", "decimal_number", "date", "datetime", "boolean")]


def check_combine(operation, kind):
    """A Change Type on the right table only: the left key still matches. Plain Python on the base values."""
    mt = MODEL[kind]
    candidates, tables = {}, []
    for side, change in (("l", False), ("r", True)):
        source, prefix, initial = small_source(kind, retag=True)
        steps = prefix + ([{"op": "convert_type", "column": "V", "type": mt}] if change else [])
        candidates[side] = transformations.apply_transformations(source, steps, initial_types=initial)
        tables.append({"source_id": side, "column_types": {**initial, "V": mt}})
    ids = ["r"] if operation == "reference" else ["l", "r"]
    definition = {"operation": operation, "source_ids": ids, "left_keys": ["V"], "right_keys": ["V"],
                  "join_kind": "inner", "right_name": "r"}
    result = StudioController._query_candidate(
        None,
        {"id": "q", "name": "q", "query_definition": definition}, candidates, project={"model": {"tables": tables}})
    assert result.options.get("power_bi_typed"), "the option is lost"
    base = column(VALUES[kind], mt)
    if operation == "merge":
        want = sorted((i, j) for i in range(10) for j in range(10) if base[i] == base[j])
        assert sorted((int(r["Id"]), int(r["r.Id"])) for r in result.rows) == want, len(result.rows)
    else:
        assert [canon(r["V"], mt) for r in result.rows] == base * len(ids)
        assert len({type(r["V"]) for r in result.rows}) == 1, "one column holds two kinds of value"


# rows that stay open: (size, command, kind) -> "OI-NNN: why"
OPEN: dict[tuple[str, str, str], str] = {}


def _param(case):
    marks = [pytest.mark.xfail(strict=True, reason=OPEN[case])] if case in OPEN else []
    return pytest.param(*case, marks=marks, id="-".join(case))


@pytest.mark.parametrize("size,command,kind", [_param(c) for c in CASES + RETAG_CASES + COMBINE_CASES])
def test_cleaning_table(size, command, kind, tmp_path):
    try:
        run_case(size, command, kind, tmp_path)
    except CannotAsk as question:
        print(f"CANNOT-ASK {size} {command} {kind}: {question}")


def main(argv):
    _app()
    sizes = argv or ["small", "large", "memory", "retag", "combine"]
    for size, command, kind in CASES + RETAG_CASES + COMBINE_CASES:
        if size not in sizes:
            continue
        with tempfile.TemporaryDirectory() as folder:
            try:
                run_case(size, command, kind, Path(folder))
                verdict, why = "PASS", ""
            except CannotAsk as question:
                verdict, why = "CANNOT-ASK", str(question)
            except Exception as exc:  # noqa: BLE001 - the table reports every case
                verdict, why = "FAIL", f"{type(exc).__name__}: {exc}"
        print(f"{verdict}\t{size}\t{command}\t{kind}\t{why[:300]}".replace("\n", " "), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
