"""UX19.B1: Power Query rows left open. Expected values come from saved Power BI answers. Synthetic data only."""

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import PowerQueryMEditorDialog, m_script_matches_steps
from analytics_studio.power_query_values import INF_CELL, NAN_CELL, NEG_INF_CELL
from analytics_studio.transformations import apply_transformations, is_cell_error
from tools import pq_ribbon_hunt as hunt
from tests.test_ux18_pq import _large_table_matches_the_small_one


def _cells(values, step):
    source = ImportCandidate("inline", ["v"], [{"v": value} for value in values], {}, [])
    return [row["v"] for row in apply_transformations(source, [step]).rows]


# OI-398: tests/pq_change_type_answers.json c0599 / c0600, a date/time value gives its date
@pytest.mark.parametrize("culture", [None, "en-US", "de-DE"])
def test_oi398_a_date_time_value_gives_its_date(culture):
    step = {"op": "convert_type", "column": "v", "type": "date"}
    if culture:
        step = {"op": "convert_type_using_locale", "column": "v", "type": "date", "culture": culture}
    got = _cells([datetime(2026, 3, 21), datetime(2024, 1, 5, 13, 45, 30), date(2026, 3, 22), "2026-03-23"], step)
    assert got == [date(2026, 3, 21), date(2024, 1, 5), date(2026, 3, 22), date(2026, 3, 23)]


# OI-375: tests/pq_convert_answers.json, Change type to Date/Time without a culture
OI375 = ["2026-01-05 10:00:00.", "2026-01-05  10:00:00", "2026-01-05 10:00:00,5", "2026-01-05 10", "20260105",
         "2026-W02-1"]


@pytest.mark.parametrize("text", OI375)
def test_oi375_text_to_date_time_equals_the_saved_answer(text):
    entry = next(e for e in json.loads(Path(__file__).with_name("pq_convert_answers.json").read_text("utf-8"))
                 if (e["target"], e["text"]) == ("datetime", text))
    got = _cells([text], {"op": "convert_type", "column": "v", "type": "datetime"})[0]
    if entry["power_bi"] == "error":
        assert is_cell_error(got)
    else:
        assert got == datetime.fromisoformat(entry["value"])


def test_oi375_large_table_gives_the_same_cells(tmp_path):
    _large_table_matches_the_small_one(tmp_path, ["2026-01-05 09:00:00", *OI375], "datetime")


def _number_cell(x):
    if math.isnan(x):
        return NAN_CELL
    if math.isinf(x):
        return INF_CELL if x > 0 else NEG_INF_CELL
    return Decimal(repr(x))


# OI-333: tests/pq_math1_answers.json, Arccosine / Arcsine keep every row
@pytest.mark.parametrize("name", ["asin", "acos"])
@pytest.mark.parametrize("add", [False, True])
def test_oi333_arcsine_and_arccosine_keep_every_row(name, add):
    text = Path(__file__).with_name("pq_math1_answers.json").read_text("utf-8")
    pairs = [(float(x), float(y)) for e in json.loads(text) if e["id"].startswith((name + "_fin_", name + "_inf_"))
             for x, y in re.findall(r'list:\[text:"([^"@]+)",text:"([^"@]+)"\]', e["answer"])]
    assert len(pairs) > 300
    key = "number_" + name
    step = ({"op": "add_custom_column", "name": "R", "expression": f"Number.A{name[1:]}([v])", "command": key,
             "output_type": "decimal_number"} if add
            else {"op": "transform_column_function", "column": "v", "function": key, "args": []})
    source = ImportCandidate("inline", ["v"], [{"v": _number_cell(x)} for x, _ in pairs] + [{"v": None}], {}, [])
    typed = {"op": "transform_column_types", "columns": [["v", "decimal_number"]]}
    out = [row["R" if add else "v"] for row in apply_transformations(source, [typed, step]).rows]
    assert len(out) == len(pairs) + 1 and out[-1] is None
    for (x, want), got in zip(pairs, out):
        if math.isnan(want):
            assert math.isnan(float(got)), (x, got)
        else:  # the tolerance of the UX18.2 trigonometry test
            assert abs(float(got) - want) <= 16 * math.ulp(want), (x, got, want)


# OI-377: the ribbon command mark survives Advanced Editor > Done (values: tests/pq_math1_answers.json, sin / ln computed)
@pytest.mark.parametrize("key, call", [("number_sin", "Number.Sin([v])"), ("number_ln", "Number.Ln([v])")])
def test_oi377_advanced_editor_keeps_the_ribbon_mark(key, call):
    app = QApplication.instance() or QApplication([])
    source = ImportCandidate("csv", ["v"], [{"v": "0.5"}, {"v": "2"}], {}, [])
    steps = [{"op": "transform_column_types", "columns": [["v", "decimal_number"]]},
             {"op": "add_custom_column", "name": "R", "expression": call, "command": key,
              "output_type": "decimal_number"}]
    dialog = PowerQueryMEditorDialog(source, steps, "q")
    try:
        parsed = dialog._parse_current()
        assert parsed[1][-1].get("command") == key
        want = apply_transformations(source, steps).rows
        assert apply_transformations(source, parsed[1]).rows == want
        assert m_script_matches_steps(dialog.editor.toPlainText(), "q", steps)
        dialog.editor.setPlainText(dialog.editor.toPlainText().replace('"R"', '"Other"'))
        assert "command" not in dialog._parse_current()[1][-1]  # only the very same step keeps the mark
    finally:
        dialog.deleteLater()
        app.processEvents()


# OI-382: Edit Settings on an inserted Custom step opens a dialog that can save
@pytest.mark.parametrize("edit", [None, 'Table.RemoveColumns(#"Removed Columns", {"b"})'])
def test_oi382_inserted_custom_step_settings_can_save(monkeypatch, edit):
    app = QApplication.instance() or QApplication([])
    source = ImportCandidate("inline", ["a", "b", "c"], [{"a": "1", "b": "2", "c": "3"}], {}, [])
    dialog = TransformDataDialog(source, query_name="q")
    seen = {}

    def run(box):
        field = box.findChild(QLineEdit, "powerQueryCustomStepFormula")
        assert field is not None and field.text() == '#"Removed Columns"'
        if edit:
            field.setText(edit)
        box.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        seen["result"] = box.result()
        return box.result()

    try:
        assert dialog._add_step({"op": "remove_column", "column": "a"})
        assert dialog._insert_step_after(0)
        monkeypatch.setattr(QDialog, "exec", run)
        dialog._edit_selected_step_settings()
        assert seen["result"] == QDialog.DialogCode.Accepted
        assert [step["op"] for step in dialog._steps] == ["remove_column", "remove_column" if edit else "table_pass_through"]
    finally:
        dialog.deleteLater()
        app.processEvents()


# OI-335 (tool): tools/pq_ribbon_hunt.py
def test_oi335_compare_uses_the_saved_answers_only_for_the_same_m(tmp_path, capsys):
    saved = json.loads(hunt.SAVED_ANSWERS.read_text("utf-8"))
    assert len(saved) >= 218
    (rid, one), (other, two) = list(saved.items())[1:3]
    line = {"file_kind": "small", "status": "DRIVEN-UNCHECKED", "rows_after_cells": [], "columns_after": [],
            "invariants": [], "place": "Home", "command": "c"}
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in (
        {**line, "id": rid, "m_self": one["m"]}, {**line, "id": other, "m_self": two["m"] + " "})), "utf-8")
    assert hunt.main(["--compare", "--results", str(tmp_path), "--out", str(tmp_path)]) == 0
    assert "compared 1," in capsys.readouterr().out and "M changed: ask again" in (tmp_path / "report.json").read_text("utf-8")


def test_oi335_an_answer_list_without_its_index_is_an_error(tmp_path):
    (tmp_path / "a.out.json").write_text('["V:number:1"]', "utf-8")
    with pytest.raises(FileNotFoundError):
        hunt.read_answers([str(tmp_path / "a.out.json")])


def test_oi335_an_empty_header_cell_keeps_its_column_name():
    cell = lambda value: {"t": "str", "v": value}
    base = {"headers": ["a", "Column2"], "rows": [[cell("x"), cell(None)], [cell("1"), cell("2")]]}
    after = {"headers": ["x", "Column2"], "rows": [[cell("1"), cell("2")]]}
    assert hunt.check_invariants("rows", {"rule": ("promote", 0)}, base, after) == []
