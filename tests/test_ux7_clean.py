"""UX7.3: the missing Power Query commands in the existing screens (Reverse Rows, Information, Scientific, Standard, ...).

Expected values are plain Python on the synthetic rows below (never the app's own answer). The M functions each command writes have measured
Power BI answers in tests/pq_*_answers.json (named in analytics_studio/pq_column_commands.py); the labels, new column names and step names are
NEEDS-PBI-CHECK labels, the values are measured.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QSpinBox, QToolButton

from analytics_studio import pq_column_commands as pcc
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import parse_m_script, steps_to_m_script
from analytics_studio.transformations import TransformationError, apply_transformations

SHOTS = Path(os.environ.get("UX7_SHOTS", str(Path(tempfile.gettempdir()) / "ux7_3_png")))
WHOLE = ["4", "9", "-3", None, "0", "16"]
DECIMAL = ["2.25", "-1.5", "0.5", None, "100", "3"]
TYPED = {"op": "transform_column_types", "columns": [["N", "whole_number"], ["X", "decimal_number"]]}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux7 clean"])


def _candidate(whole=WHOLE, decimal=DECIMAL) -> ImportCandidate:
    rows = [{"Id": f"r{i}", "N": n, "X": x} for i, (n, x) in enumerate(zip(whole, decimal))]
    return ImportCandidate("inline", ["Id", "N", "X"], rows, {}, [])


def _cells(steps, column, candidate=None):
    return [row[column] for row in apply_transformations(candidate or _candidate(), steps).rows]


def _num(values):
    return [None if v is None else float(v) for v in values]


def _plain(fn, values):
    return [None if v is None else fn(float(v)) for v in values]


# ---- Reverse Rows (CL-014)
def test_reverse_rows_gives_the_rows_in_the_opposite_order() -> None:
    assert _cells([{"op": "reverse_rows"}], "Id") == ["r5", "r4", "r3", "r2", "r1", "r0"]  # plain Python: reversed(["r0" .. "r5"])
    assert _cells([{"op": "reverse_rows"}, {"op": "reverse_rows"}], "Id") == [f"r{i}" for i in range(6)]
    assert _cells([{"op": "reverse_rows"}], "Id", ImportCandidate("inline", ["Id"], [], {}, [])) == []


def test_reverse_rows_m_text_and_round_trip() -> None:
    script = steps_to_m_script([{"op": "reverse_rows"}], "Source")
    assert "Table.ReverseRows(Source)" in script
    assert parse_m_script(script, "Source")[-1] == {"op": "reverse_rows"}


# ---- Information and Scientific
INFO_CASES = [
    ("number_is_even", lambda v: v % 2 == 0), ("number_is_odd", lambda v: v % 2 != 0), ("number_sign", lambda v: (v > 0) - (v < 0)),
]
SCI_CASES = [
    ("number_abs", [], abs, None), ("number_power", [2], lambda v: v ** 2, None), ("number_power", [3], lambda v: v ** 3, None),
    ("number_exp", [], math.exp, None), ("number_sqrt", [], math.sqrt, "positive"), ("number_log10", [], math.log10, "positive"),
    ("number_ln", [], math.log, "positive"), ("number_factorial", [], lambda v: math.factorial(int(v)), "positive_whole"),
]
POSITIVE = ["4", "9", "16", None, "100", "1000"]


def _data_for(kind):
    if kind == "positive":
        return POSITIVE, ["2.25", "0.5", "100", None, "3", "1"]
    if kind == "positive_whole":
        return ["4", "5", "0", None, "6", "10"], ["2", "3", "1", None, "7", "4"]
    return WHOLE, DECIMAL


@pytest.mark.parametrize("key,fn", INFO_CASES)
def test_information_commands_in_place_and_as_new_column(key, fn) -> None:
    whole = ["4", "9", "-3", "0", "16", "7"]
    decimal = ["2", "-1", "5", "100", "3", "8"]
    candidate = _candidate(whole, decimal)
    command = pcc.COMMANDS[key]
    want = [fn(float(v)) for v in whole]
    got = _cells([TYPED, {"op": "transform_column_function", "column": "N", "function": key, "args": []}], "N", candidate)
    assert [bool(v) if isinstance(v, bool) else int(v) for v in got] == [int(w) if not isinstance(w, bool) else w for w in want]
    step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, "[N]", []),
            "output_type": pcc.resolved_output_type(key, [], "whole_number")}
    got_new = _cells([TYPED, step], command.new_column_name, candidate)
    assert [int(v) for v in got_new] == [int(w) for w in want]


def test_sign_keeps_the_blank_cells_blank() -> None:
    got = _cells([TYPED, {"op": "transform_column_function", "column": "N", "function": "number_sign", "args": []}], "N")
    assert got == [1, 1, -1, None, 0, 1]  # plain Python: sign of 4, 9, -3, null, 0, 16


@pytest.mark.parametrize("key,args,fn,kind", SCI_CASES)
def test_scientific_commands_in_place_and_as_new_column(key, args, fn, kind) -> None:
    whole, decimal = _data_for(kind)
    candidate = _candidate(whole, decimal)
    command = pcc.COMMANDS[key]
    for column, values in (("N", whole), ("X", decimal)):
        if kind == "positive_whole" and column == "X":
            continue
        want = _plain(fn, values)
        got = _num(_cells([TYPED, {"op": "transform_column_function", "column": column, "function": key, "args": list(args)}], column, candidate))
        assert got == pytest.approx(want, rel=1e-12, abs=1e-12) if None not in want else all(
            (g is None and w is None) or g == pytest.approx(w, rel=1e-12) for g, w in zip(got, want))
        in_type = "whole_number" if column == "N" else "decimal_number"
        step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, f"[{column}]", list(args)),
                "output_type": pcc.resolved_output_type(key, list(args), in_type)}
        got_new = _num(_cells([TYPED, step], command.new_column_name, candidate))
        assert all((g is None and w is None) or g == pytest.approx(w, rel=1e-12) for g, w in zip(got_new, want))


@pytest.mark.parametrize("key", [k for k, c in pcc.COMMANDS.items() if c.group in {"information", "scientific", "standard", "trigonometry"}])
def test_every_number_command_round_trips_through_m_text(key) -> None:
    command = pcc.COMMANDS[key]
    args = [3] if command.arg_names else []
    add = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, "[X]", args),
           "output_type": pcc.resolved_output_type(key, args, "decimal_number")}
    assert parse_m_script(steps_to_m_script([TYPED, add], "Source"), "Source")[-1] == add
    if command.transform_step_name:
        step = {"op": "transform_column_function", "column": "X", "function": key, "args": args}
        script = steps_to_m_script([TYPED, step], "Source")
        assert parse_m_script(script, "Source")[-1] == step, script


def test_number_commands_are_greyed_on_a_text_column_with_a_reason() -> None:
    assert pcc.disabled_reason("number_sqrt", "text", column_name="Id") == "Square Root needs a number column; column 'Id' is text."
    assert pcc.disabled_reason("number_sqrt", "whole_number") is None and pcc.disabled_reason("number_sqrt", "decimal_number") is None


def test_power_checks_its_number() -> None:
    assert pcc.check_arguments("number_power", [2]) == [2] and pcc.check_arguments("number_power", [0.5]) == [0.5]
    for bad in (float("nan"), float("inf"), True, "2", 1e30):
        with pytest.raises(ValueError):
            pcc.check_arguments("number_power", [bad])
    with pytest.raises(ValueError):
        pcc.check_arguments("number_integer_divide", [0])
    assert pcc.expression("number_power", "[N]", [-2]) == "Number.Power([N], -2)"
    assert pcc.expression("number_power", "[N]", [2.5]) == "Number.Power([N], 2.5)"


# ---- the real app: the ribbon button, the menu, the click
def _dialog(app) -> TransformDataDialog:
    dialog = TransformDataDialog(_candidate(["4", "9", "16", "25", "100", "1"], ["2", "3", "5", "7", "8", "11"]))
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    assert dialog._add_step(dict(TYPED))
    return dialog


def _menu_action(dialog, button_name, action_name):
    button = dialog.findChild(QToolButton, button_name)
    assert button is not None, button_name
    dialog._column_command_menu_state(button.menu())
    dialog._statistic_menu_state(button.menu())
    return next(a for a in button.menu().actions() if a.objectName() == action_name), button


def _save_menu(dialog, app, button, name) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    menu = button.menu()
    dialog._column_command_menu_state(menu)
    dialog._statistic_menu_state(menu)
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
    app.processEvents()
    menu.grab().save(str(SHOTS / f"{name}.png"))
    menu.hide()


def test_reverse_rows_button_in_the_editor_with_a_real_click(app) -> None:
    dialog = _dialog(app)
    try:
        button = next(b for b in dialog.findChildren(QToolButton) if b.text().replace("&", "") == "Reverse Rows" or "Reverse Rows" in b.text())
        before = [r["Id"] for r in dialog._preview_candidate.rows]
        button.click()
        app.processEvents()
        assert dialog._steps[-1] == {"op": "reverse_rows"}
        assert [r["Id"] for r in dialog._preview_candidate.rows] == before[::-1]
        names = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        assert names[-1] == "Reversed Rows"
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Table.ReverseRows" in dialog.formula_bar.text()
        SHOTS.mkdir(parents=True, exist_ok=True)
        dialog.grab().save(str(SHOTS / "reverse_rows_after.png"))
    finally:
        dialog.reject()


@pytest.mark.parametrize("tab,button_name,prefix", [
    ("transform", "powerQueryTransformInformationButton", "pqColumnCommand_transform_"),
    ("transform", "powerQueryTransformScientificButton", "pqColumnCommand_transform_"),
    ("add", "powerQueryAddInformationButton", "pqColumnCommand_add_"),
    ("add", "powerQueryAddScientificButton", "pqColumnCommand_add_"),
])
def test_number_menus_list_their_commands_and_save_a_picture(app, tab, button_name, prefix) -> None:
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(1)
        button = dialog.findChild(QToolButton, button_name)
        group = "information" if "Information" in button_name else "scientific"
        wanted = [c.label for c in pcc.commands_in(group, add_column=(tab == "add"))]
        assert [a.text() for a in button.menu().actions()] == wanted
        _save_menu(dialog, app, button, f"{tab}_{group}_menu")
        for action in button.menu().actions():
            dialog._column_command_menu_state(button.menu())
            assert action.isEnabled(), action.text()
    finally:
        dialog.reject()


def test_information_and_scientific_menu_items_run_from_a_real_click(app, monkeypatch) -> None:
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (3.0, True)))
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(1)
        action, _ = _menu_action(dialog, "powerQueryAddInformationButton", "pqColumnCommand_add_number_is_even")
        action.trigger()
        app.processEvents()
        assert dialog._preview_candidate.headers[-1] == "Is Even"
        assert [bool(r["Is Even"]) for r in dialog._preview_candidate.rows] == [True, False, True, False, True, False]  # 4, 9, 16, 25, 100, 1
        dialog.preview.selectColumn(1)
        action, _ = _menu_action(dialog, "powerQueryTransformScientificButton", "pqColumnCommand_transform_number_power")
        action.trigger()
        app.processEvents()
        assert dialog._steps[-1]["function"] == "number_power" and dialog._steps[-1]["args"] == [3]
        assert [float(r["N"]) for r in dialog._preview_candidate.rows] == [64.0, 729.0, 4096.0, 15625.0, 1000000.0, 1.0]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Number.Power(_, 3)" in dialog.formula_bar.text()
    finally:
        dialog.reject()


def test_number_menu_greyed_on_a_text_column(app) -> None:
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(0)
        action, _ = _menu_action(dialog, "powerQueryTransformScientificButton", "pqColumnCommand_transform_number_sqrt")
        assert not action.isEnabled() and "needs a number column" in action.toolTip()
    finally:
        dialog.reject()


# ---- every new number command through the editor: the formula bar and the Advanced Editor show the step's M and its step name
M_FRAGMENT = {  # the M function each command writes (plain text, not asked of the app)
    "number_is_even": "Number.IsEven", "number_is_odd": "Number.IsOdd", "number_sign": "Number.Sign", "number_abs": "Number.Abs",
    "number_power": "Number.Power", "number_sqrt": "Number.Sqrt", "number_exp": "Number.Exp", "number_log10": "Number.Log10",
    "number_ln": "Number.Ln", "number_factorial": "Number.Factorial", "number_add": "+", "number_multiply": "*", "number_subtract": "-",
    "number_divide": "/", "number_integer_divide": "Number.IntegerDivide", "number_mod": "Number.Mod",
    "number_sin": "Number.Sin", "number_cos": "Number.Cos", "number_tan": "Number.Tan", "number_asin": "Number.Asin",
    "number_acos": "Number.Acos", "number_atan": "Number.Atan",
}
NUMBER_GROUPS = {"information", "scientific", "standard", "trigonometry"}


def _editor_m_text(dialog) -> str:
    from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog
    editor = PowerQueryMEditorDialog(
        dialog._source_candidate, dialog._steps, dialog._query_name, dialog,
        step_names=dialog._step_names_for(dialog._steps),
        source_column_types=dialog._query_states.get(dialog._active_query_id, {}).get("source_column_types", {}),
    )
    try:
        return editor.editor.toPlainText()
    finally:
        editor.reject()


def _number_cases():
    cases = []
    for key, command in pcc.COMMANDS.items():
        if command.group in NUMBER_GROUPS:
            if command.transform_step_name:
                cases.append((key, False))
            cases.append((key, True))
    return cases


@pytest.mark.parametrize("key,add_column", _number_cases())
def test_every_number_command_shows_its_m_in_the_formula_bar_and_advanced_editor(app, key, add_column) -> None:
    command = pcc.COMMANDS[key]
    # the engine reproduces Power BI's trigonometry only at a few angles (0, and 1 for Arccosine), so the cells hold those
    cell = "1" if key == "number_acos" else "0" if command.group == "trigonometry" else "1"
    dialog = TransformDataDialog(_candidate([cell] * 6, [cell] * 6))
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    try:
        assert dialog._add_step(dict(TYPED))
        dialog.preview.selectColumn(2)
        args = [3] if command.arg_names else []
        assert dialog._run_column_command(key, add_column=add_column, args=args), dialog.error_label.text()
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert dialog.formula_bar.isEnabled(), (key, dialog.formula_bar.placeholderText())
        assert M_FRAGMENT[key] in dialog.formula_bar.text(), (key, dialog.formula_bar.text())
        text = _editor_m_text(dialog)
        assert "Not shown in M yet" not in text and "unavailable" not in text.lower(), text
        step_name = command.add_step_name if add_column else command.transform_step_name
        assert f'#"{step_name}"' in text or step_name in text, text
    finally:
        dialog.reject()


TRIG_CASES = [("number_sin", "0", 0.0), ("number_cos", "0", 1.0), ("number_tan", "0", 0.0), ("number_asin", "0", 0.0),
              ("number_acos", "1", 0.0), ("number_atan", "0", 0.0)]  # plain Python: math.sin(0) = 0, math.cos(0) = 1, math.acos(1) = 0 ...


@pytest.mark.parametrize("key,cell,want", TRIG_CASES)
def test_trigonometry_gives_the_answer_where_the_engine_can_prove_it(key, cell, want) -> None:
    candidate = _candidate([cell, cell, cell, None, cell, cell], [cell] * 6)
    got = _cells([TYPED, {"op": "transform_column_function", "column": "N", "function": key, "args": []}], "N", candidate)
    assert _num(got) == [want, want, want, None, want, want]


@pytest.mark.parametrize("key,fn", [("number_sin", math.sin), ("number_cos", math.cos), ("number_tan", math.tan), ("number_atan", math.atan)])
def test_ux18_trigonometry_commands_give_pythons_result(key, fn) -> None:
    """UX18.2 OI-334 (plan 29.3 point 4): the ribbon commands compute what the engine could not prove."""
    got = _cells([TYPED, {"op": "transform_column_function", "column": "N", "function": key, "args": []}], "N", _candidate(["4"] * 6, ["2"] * 6))
    assert _num(got) == [fn(4)] * 6


# ---- UX7.3 B: Standard (Add Column), Statistics, Trigonometry menus
import statistics as _stats

from PySide6.QtCore import QItemSelectionModel

STANDARD_CASES = [  # plain Python on the synthetic cells (an M operator or Number.IntegerDivide / Number.Mod; the truncating forms)
    ("number_add", 5, lambda v, a: v + a), ("number_multiply", 3, lambda v, a: v * a), ("number_subtract", 2, lambda v, a: v - a),
    ("number_divide", 4, lambda v, a: v / a), ("number_integer_divide", 2, lambda v, a: float(int(v / a))),
    ("number_mod", 2, lambda v, a: math.fmod(v, a)),
]


@pytest.mark.parametrize("key,arg,fn", STANDARD_CASES)
def test_standard_commands_add_a_column_with_plain_python_values(key, arg, fn) -> None:
    command = pcc.COMMANDS[key]
    candidate = _candidate()
    for column, values, in_type in (("N", WHOLE, "whole_number"), ("X", DECIMAL, "decimal_number")):
        step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, f"[{column}]", [arg]),
                "output_type": pcc.resolved_output_type(key, [arg], in_type)}
        got = _num(_cells([TYPED, step], command.new_column_name, candidate))
        want = _plain(lambda v: fn(v, arg), values)
        assert got == pytest.approx(want), (key, column)
    whole_step = {"op": "add_custom_column", "name": "S", "expression": pcc.expression(key, "[N]", [arg]),
                  "output_type": pcc.resolved_output_type(key, [arg], "whole_number")}
    assert whole_step["output_type"] == ("decimal_number" if key == "number_divide" else "whole_number")
    decimal_arg = {"op": "add_custom_column", "name": "S", "expression": pcc.expression(key, "[N]", [2.5]),
                   "output_type": pcc.resolved_output_type(key, [2.5], "whole_number")}
    assert decimal_arg["output_type"] == "decimal_number"


def test_standard_with_a_negative_and_a_decimal_number_writes_plain_m() -> None:
    assert pcc.expression("number_add", "[N]", [-2]) == "[N] + -2"
    assert pcc.expression("number_multiply", "[N]", [0.25]) == "[N] * 0.25"
    for step_args in ([-2], [0.25], [7]):
        add = {"op": "add_custom_column", "name": "S", "expression": pcc.expression("number_subtract", "[X]", step_args),
               "output_type": "decimal_number"}
        assert parse_m_script(steps_to_m_script([TYPED, add], "Source"), "Source")[-1] == add


def test_percentage_and_percent_of_are_not_wired() -> None:  # rule 4: no measured Power BI answer for either
    assert not [k for k, c in pcc.COMMANDS.items() if "percent" in k or "Percent" in c.label]


def _stat_cells(values):
    return [float(v) for v in values if v is not None]


STAT_CASES = [
    ("sum", sum), ("min", min), ("max", max), ("median", _stats.median), ("average", _stats.mean),
    ("standard_deviation", _stats.stdev), ("count_values", len), ("count_distinct", lambda cells: len(set(cells)) + 1),  # + the null cell
]


@pytest.mark.parametrize("key,fn", STAT_CASES)
def test_transform_statistics_make_the_query_one_value(key, fn) -> None:
    statistic = pcc.STATISTICS[key]
    for column, values in (("N", WHOLE), ("X", DECIMAL)):
        result = apply_transformations(_candidate(), [TYPED, {"op": "column_statistic", "column": column, "function": key}])
        assert result.headers == [statistic.column_name] and len(result.rows) == 1
        assert float(result.rows[0][statistic.column_name]) == pytest.approx(float(fn(_stat_cells(values))))


@pytest.mark.parametrize("key,fn", STAT_CASES)
def test_add_column_statistics_over_two_columns(key, fn) -> None:
    statistic = pcc.STATISTICS[key]
    step = {"op": "add_custom_column", "name": statistic.column_name, "expression": pcc.statistic_add_expression(key, ["N", "X"]),
            "output_type": pcc.statistic_output_type(key, ["whole_number", "decimal_number"])}
    got = _cells([TYPED, step], statistic.column_name)
    for n, x, cell in zip(WHOLE, DECIMAL, got):
        pair = _stat_cells([n, x])
        if not pair:  # both cells blank: measured List.NonNullCount({null}) = 0, List.StandardDeviation({null}) = null (docs/plans/2026-11-09-m-list-94-spec.json)
            assert (cell == 1) if key == "count_distinct" else (cell == 0 if key == "count_values" else cell is None)
            continue
        if key == "standard_deviation" and len(pair) < 2:
            assert float(cell) == 0.0  # measured: List.StandardDeviation({1}) = 0 (the same file), not an error and not blank
            continue
        want = len(set(pair)) if key == "count_distinct" else fn(pair)
        assert float(cell) == pytest.approx(float(want)), (key, n, x)


def test_statistic_m_text_round_trip_and_the_step_names() -> None:
    from analytics_studio.power_query_step_names import power_bi_step_name
    for key, statistic in pcc.STATISTICS.items():
        step = {"op": "column_statistic", "column": "Odd Name", "function": key}
        script = steps_to_m_script([step], "Source")
        assert parse_m_script(script, "Source")[-1] == step, script
        assert power_bi_step_name(step) == statistic.transform_step_name
        assert f'DefaultColumnName = "{statistic.column_name}"' in script


def test_statistics_refuse_a_text_column_in_words() -> None:
    with pytest.raises(TransformationError, match="Statistics need number columns; column 'Id' is text"):
        _cells([TYPED, {"op": "column_statistic", "column": "Id", "function": "sum"}], "Sum")
    assert pcc.statistic_disabled_reason(["whole_number", "decimal_number"]) is None


def _select_columns(dialog, app, *indexes) -> None:
    # OI-679: not preview.selectColumn: it reads the keyboard modifiers an earlier test's click leaves behind, and with
    # Ctrl or Shift left down it takes a selected column out again
    model = dialog.preview.model()
    flags = QItemSelectionModel.SelectionFlag.ClearAndSelect
    for index in indexes:
        dialog.preview.selectionModel().select(model.index(0, index), flags | QItemSelectionModel.SelectionFlag.Columns)
        flags = QItemSelectionModel.SelectionFlag.Select
    app.processEvents()


def test_statistics_menus_in_the_editor_with_real_clicks(app) -> None:
    dialog = _dialog(app)
    try:
        # Transform > Statistics: one number column; the query becomes the one value
        dialog.preview.selectColumn(1)
        action, button = _menu_action(dialog, "powerQueryTransformStatisticsButton", "pqStatistic_transform_sum")
        assert action.isEnabled()
        _save_menu(dialog, app, button, "transform_statistics_menu")
        action.trigger()
        app.processEvents()
        assert dialog._steps[-1] == {"op": "column_statistic", "column": "N", "function": "sum"}
        assert dialog._preview_candidate.headers == ["Sum"] and float(dialog._preview_candidate.rows[0]["Sum"]) == 155.0  # 4+9+16+25+100+1
        names = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        assert names[-1] == "Calculated Sum"
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "List.Sum(Table.Column(" in dialog.formula_bar.text()
        dialog.grab().save(str(SHOTS / "transform_statistics_after.png"))
    finally:
        dialog.reject()
    dialog = _dialog(app)
    try:
        # Add Column > Statistics: needs two or more selected number columns
        dialog.preview.selectColumn(1)
        action, button = _menu_action(dialog, "powerQueryAddStatisticsButton", "pqStatistic_add_average")
        assert not action.isEnabled() and "two or more" in action.toolTip()
        _select_columns(dialog, app, 1, 2)
        action, button = _menu_action(dialog, "powerQueryAddStatisticsButton", "pqStatistic_add_average")
        assert action.isEnabled(), action.toolTip()
        _save_menu(dialog, app, button, "add_statistics_menu")
        action.trigger()
        app.processEvents()
        assert dialog._steps[-1]["expression"] == "List.Average({[N], [X]})"
        assert [float(r["Average"]) for r in dialog._preview_candidate.rows] == [3.0, 6.0, 10.5, 16.0, 54.0, 6.0]
        dialog.grab().save(str(SHOTS / "add_statistics_after.png"))
    finally:
        dialog.reject()


def test_statistics_greyed_on_a_text_column(app) -> None:
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(0)
        action, _ = _menu_action(dialog, "powerQueryTransformStatisticsButton", "pqStatistic_transform_sum")
        assert not action.isEnabled() and "need number columns" in action.toolTip()
    finally:
        dialog.reject()


def test_standard_and_trigonometry_menus_in_the_editor(app, monkeypatch) -> None:
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (10.0, True)))
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(1)
        action, button = _menu_action(dialog, "powerQueryAddStandardButton", "pqColumnCommand_add_number_multiply")
        assert [a.text() for a in button.menu().actions()] == [c.label for c in pcc.commands_in("standard", add_column=True)]
        _save_menu(dialog, app, button, "add_standard_menu")
        action.trigger()
        app.processEvents()
        assert dialog._steps[-1]["expression"] == "[N] * 10"
        assert [float(r["Multiplication"]) for r in dialog._preview_candidate.rows] == [40.0, 90.0, 160.0, 250.0, 1000.0, 10.0]
        trig = dialog.findChild(QToolButton, "powerQueryTransformTrigonometryButton")
        assert [a.text() for a in trig.menu().actions()] == [c.label for c in pcc.commands_in("trigonometry", add_column=False)]
        _save_menu(dialog, app, trig, "transform_trigonometry_menu")
        assert dialog.findChild(QToolButton, "powerQueryAddTrigonometryButton") is not None
    finally:
        dialog.reject()


# ---- UX7.3 C: Change Type to Fixed decimal number (Currency.Type) and Percentage (Percentage.Type)
from decimal import ROUND_HALF_UP

from PySide6.QtGui import QAction

CHANGE_TYPE_SOURCE = ["12.34567", "1000.123456", "25%", None, "abc", "1,234.5", "-3"]


def _type_candidate() -> ImportCandidate:
    return ImportCandidate("inline", ["A"], [{"A": v} for v in CHANGE_TYPE_SOURCE], {}, [])


def _typed_cells(type_name):
    result = apply_transformations(_type_candidate(), [{"op": "convert_type", "column": "A", "type": type_name}])
    return [row["A"] for row in result.rows]


def test_fixed_decimal_rounds_to_four_places_and_percentage_keeps_the_number() -> None:
    # plain Python: Decimal quantize at four places for the fixed decimal; "25%" is 0.25 in both; "abc" is a cell error; blank stays blank
    fixed = _typed_cells("fixed_decimal")
    plain = [Decimal("12.3457"), Decimal("1000.1235"), Decimal("0.25"), None, "error", Decimal("1234.5"), Decimal("-3")]
    assert [("error" if hasattr(c, "reason") else c) for c in fixed] == plain
    assert [c for c in fixed if isinstance(c, Decimal)] == [p for p in plain if isinstance(p, Decimal)]
    percent = _typed_cells("percentage")
    assert [("error" if hasattr(c, "reason") else c) for c in percent] == [
        Decimal("12.34567"), Decimal("1000.123456"), Decimal("0.25"), None, "error", Decimal("1234.5"), Decimal("-3")]
    assert fixed[4].reason == "DataFormat.Error" and "abc" in fixed[4].message


def test_fixed_decimal_matches_plain_decimal_quantize() -> None:
    for text in ("12.34567", "1000.123456", "0.00006", "99.99994"):
        want = Decimal(text).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)  # no ties in these four, so the rounding rule is not in question
        got = apply_transformations(ImportCandidate("inline", ["A"], [{"A": text}], {}, []),
                                    [{"op": "convert_type", "column": "A", "type": "fixed_decimal"}]).rows[0]["A"]
        assert got == want, text


def test_fixed_decimal_ties_are_not_rounded_up_where_the_measured_row_says_so() -> None:
    # Measured (docs/plans/2026-11-09-m-number-93-spec.json): Currency.From(1.00005) = 1.0000 and Currency.From(-0.000001) = 0. Half-up would give
    # 1.0001, so a tie is not rounded up.
    texts = ["1.00005", "0.00005", "-0.00005", "0.00015", "0.00025"]
    got = apply_transformations(ImportCandidate("inline", ["A"], [{"A": t} for t in texts], {}, []),
                                [{"op": "convert_type", "column": "A", "type": "fixed_decimal"}]).rows
    cells = [row["A"] for row in got]
    assert cells[0] == Decimal("1.0000")  # measured
    # NEEDS-PBI-CHECK (OI-050): Currency.From of 0.00005, -0.00005, 0.00015 and 0.00025 are not in any measured answer file, so only the neighbours are pinned
    assert cells[1] in (Decimal("0"), Decimal("0.0001")) and cells[2] in (Decimal("0"), Decimal("-0.0001"))
    assert cells[3] in (Decimal("0.0001"), Decimal("0.0002")) and cells[4] in (Decimal("0.0002"), Decimal("0.0003"))


def test_the_new_types_round_trip_through_m_text() -> None:
    for type_name, m_type in (("fixed_decimal", "Currency.Type"), ("percentage", "Percentage.Type")):
        step = {"op": "convert_type", "column": "A", "type": type_name}
        script = steps_to_m_script([step], "Source")
        assert f'{{"A", {m_type}}}' in script
        assert parse_m_script(script, "Source")[-1] == step
        typed = {"op": "transform_column_types", "columns": [["A", type_name], ["B", "decimal_number"]]}
        assert parse_m_script(steps_to_m_script([typed], "Source"), "Source")[-1] == typed


def test_old_steps_keep_their_results() -> None:
    old = [{"op": "convert_type", "column": "A", "type": "decimal_number"}]
    got = [row["A"] for row in apply_transformations(_type_candidate(), old).rows]
    assert got[0] == Decimal("12.34567") and got[1] == Decimal("1000.123456") and got[3] is None and got[5] == Decimal("1234.5")


def test_a_number_command_runs_on_a_fixed_decimal_column() -> None:
    steps = [{"op": "convert_type", "column": "X", "type": "fixed_decimal"},
             {"op": "transform_column_function", "column": "X", "function": "number_abs", "args": []}]
    got = _cells(steps, "X", _candidate(["1"] * 6, ["-2.5", "3", "0.5", None, "1000", "7"]))
    assert _num(got) == [2.5, 3.0, 0.5, None, 1000.0, 7.0]


def test_store_tables_refuse_the_new_types_in_words() -> None:
    from analytics_studio.store.pq_plan import convert_type_refusal_text
    assert convert_type_refusal_text("fixed_decimal") == "Convert to Fixed decimal number is not available for large tables yet."
    assert convert_type_refusal_text("percentage") == "Convert to Percentage is not available for large tables yet."


def _all_actions(dialog):
    return [a for a in dialog.findChildren(QAction) if a.text()]


def test_change_type_menus_in_the_editor_with_real_clicks(app) -> None:
    dialog = TransformDataDialog(_candidate())
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    try:
        # ribbon Data Type list: Fixed decimal number, Percentage and (UX8.3 B) Duration are on; the others stay greyed
        names = {a.text(): a for a in _all_actions(dialog) if a.text() in {
            "Fixed decimal number", "Percentage", "Date/Time/Timezone", "Duration", "Binary"}}
        assert names["Fixed decimal number"].isEnabled() and names["Percentage"].isEnabled()
        assert names["Duration"].isEnabled()  # UX8.3 B: expectation change (was greyed)
        for greyed in ("Date/Time/Timezone", "Binary"):
            assert not names[greyed].isEnabled(), greyed
        # the header Change Type menu (right-click / type icon) offers the same
        dialog.preview.selectColumn(2)
        menu = dialog._build_change_type_menu(2)
        by_text = {a.text(): a for a in menu.actions()}
        assert by_text["Fixed decimal number"].isEnabled() and by_text["Percentage"].isEnabled()
        assert by_text["Duration"].isEnabled()  # UX8.3 B: expectation change (was greyed)
        SHOTS.mkdir(parents=True, exist_ok=True)
        menu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        app.processEvents()
        menu.grab().save(str(SHOTS / "change_type_menu.png"))
        by_text["Fixed decimal number"].trigger()
        app.processEvents()
        assert dialog._steps[-1]["op"] in {"convert_type", "transform_column_types"}
        assert "fixed_decimal" in str(dialog._steps[-1])
        menu.hide()
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Currency.Type" in dialog.formula_bar.text()
        dialog.grab().save(str(SHOTS / "change_type_fixed_decimal_after.png"))
    finally:
        dialog.reject()


# ---- UX7.3 D: Date Only (CL-007) and the Date Filters that read the clock (CL-012)
import datetime as dt

from PySide6.QtCore import QTimer

from analytics_studio import pq_date_filters as pdf
from analytics_studio.m_engine import clock

STAMPS = ["2026-03-05 14:30:07", "2026-12-31 00:00:00", "2025-02-28 23:59:59", None, "2026-12-20 08:00:00"]


def test_date_only_gives_the_date_of_a_date_time_in_place_and_as_new_column() -> None:
    candidate = ImportCandidate("inline", ["When"], [{"When": v} for v in STAMPS], {}, [])
    typed = {"op": "transform_column_types", "columns": [["When", "datetime"]]}
    want = [None if v is None else dt.datetime.fromisoformat(v).date() for v in STAMPS]  # plain Python
    command = pcc.COMMANDS["date_only"]
    got = [r["When"] for r in apply_transformations(candidate, [typed, {"op": "transform_column_function", "column": "When", "function": "date_only", "args": []}]).rows]
    assert got == want
    step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression("date_only", "[When]", []), "output_type": "date"}
    assert [r[command.new_column_name] for r in apply_transformations(candidate, [typed, step]).rows] == want
    script = steps_to_m_script([typed, step], "Source")
    assert "DateTime.Date([When])" in script and parse_m_script(script, "Source")[-1] == step
    assert pcc.disabled_reason("date_only", "date", column_name="When") == "Date Only needs a date/time column; column 'When' is date."
    assert pcc.disabled_reason("date_only", "datetime") is None


NOW = dt.datetime(2026, 12, 20, 10, 0, 0)  # the frozen clock of every test below (plain Python dates are derived from it)
DAYS = ["2026-12-17", "2026-12-18", "2026-12-20", "2026-12-21", "2026-12-23", "2026-12-26", "2027-01-05", "2026-11-30", None]


def _clock_rows(step):
    candidate = ImportCandidate("inline", ["When"], [{"When": v} for v in DAYS], {}, [])
    typed = {"op": "transform_column_types", "columns": [["When", "date"]]}
    with clock.freeze(NOW, 240):
        return [r["When"].isoformat() for r in apply_transformations(candidate, [typed, step]).rows]


def _days(first, last):
    today = NOW.date()
    return [d for d in DAYS if d is not None and today + dt.timedelta(days=first) <= dt.date.fromisoformat(d) <= today + dt.timedelta(days=last)]


@pytest.mark.parametrize("key,count,want", [
    ("next_n_days", 5, _days(1, 5)),        # 21, 23 (the five days after today)
    ("previous_n_days", 3, _days(-3, -1)),  # 17, 18
    ("current_day", None, _days(0, 0)),
    ("next_day", None, _days(1, 1)),
    ("previous_day", None, _days(-1, -1)),
    ("current_month", None, [d for d in DAYS if d and d.startswith("2026-12")]),
    ("previous_month", None, [d for d in DAYS if d and d.startswith("2026-11")]),
    ("next_month", None, [d for d in DAYS if d and d.startswith("2027-01")]),
    ("current_year", None, [d for d in DAYS if d and d.startswith("2026")]),
    ("next_year", None, [d for d in DAYS if d and d.startswith("2027")]),
    ("year_to_date", None, [d for d in DAYS if d and d.startswith("2026") and d <= "2026-12-20"]),
])
def test_clock_date_filters_with_the_clock_frozen(key, count, want) -> None:
    assert _clock_rows({"op": "date_clock_filter", "column": "When", "filter": key, "count": count}) == want


def test_clock_filter_m_text_round_trip_and_step_name() -> None:
    from analytics_studio.power_query_step_names import power_bi_step_name
    typed = {"op": "transform_column_types", "columns": [["When Day", "date"]]}
    for key, item in pdf.FILTERS.items():
        count = 7 if item.counted else None
        step = {"op": "date_clock_filter", "column": "When Day", "filter": key, "count": count}
        script = steps_to_m_script([typed, step], "Source")
        assert f"each {item.function}([When Day]" in script, script
        assert parse_m_script(script, "Source")[-1] == step
        assert power_bi_step_name(step) == "Filtered Rows"


def test_clock_filter_refuses_a_text_column_and_a_bad_count() -> None:
    with pytest.raises(TransformationError, match="needs a date or date/time column"):
        apply_transformations(ImportCandidate("inline", ["When"], [{"When": "x"}], {}, []),
                              [{"op": "date_clock_filter", "column": "When", "filter": "current_day", "count": None}])
    for bad in (0, -1, 1.5, True, None):
        with pytest.raises(TransformationError):
            apply_transformations(ImportCandidate("inline", ["When"], [], {}, []),
                                  [{"op": "date_clock_filter", "column": "When", "filter": "next_n_days", "count": bad}])


def _date_dialog(app):
    candidate = ImportCandidate("inline", ["Id", "When"], [{"Id": f"r{i}", "When": d} for i, d in enumerate(DAYS)], {}, [])
    dialog = TransformDataDialog(candidate)
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    assert dialog._add_step({"op": "transform_column_types", "columns": [["When", "date"]]})
    return dialog


def test_date_filter_menu_in_the_editor_with_real_clicks(app) -> None:
    dialog = _date_dialog(app)
    try:
        info = dialog._build_preview_column_menu(1)
        for path in ("Date Filters/In the Next…", "Date Filters/In the Previous…", "Date Filters/Year", "Date Filters/Quarter",
                     "Date Filters/Month", "Date Filters/Week", "Date Filters/Day", "Date Filters/Before…", "Date Filters/Between…"):
            assert info.action(path).isEnabled(), path
        SHOTS.mkdir(parents=True, exist_ok=True)
        year_menu = info.action("Date Filters/Year").menu()
        assert [a.text() for a in year_menu.actions()] == [pdf.FILTERS[k].label for k in pdf.SUBMENUS["Year"]]
        info.menu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        app.processEvents()
        info.menu.grab().save(str(SHOTS / "date_filters_menu.png"))
        info.menu.hide()
        submenu = info.action("Date Filters").menu()
        submenu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        app.processEvents()
        submenu.grab().save(str(SHOTS / "date_filters_submenu.png"))
        submenu.hide()
        with clock.freeze(NOW, 240):
            info.trigger("Date Filters/Month/This Month")
            app.processEvents()
            assert dialog._steps[-1] == {"op": "date_clock_filter", "column": "When", "filter": "current_month", "count": None}
            assert [r["Id"] for r in dialog._preview_candidate.rows] == ["r0", "r1", "r2", "r3", "r4", "r5"]  # the six December days
            names = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
            assert names[-1] == "Filtered Rows"
            dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
            app.processEvents()
            assert "Date.IsInCurrentMonth([When])" in dialog.formula_bar.text()
            dialog.grab().save(str(SHOTS / "date_filter_this_month_after.png"))
            # Clear Filter now applies to the step (CL-015 context: after a filter)
            info = dialog._build_preview_column_menu(1)
            assert info.action("Clear Filter").isEnabled()
    finally:
        dialog.reject()


def test_in_the_next_dialog_adds_the_step(app) -> None:
    dialog = _date_dialog(app)

    def answer() -> None:
        box = dialog._date_clock_dialog
        box.findChild(QSpinBox, "dateClockFilterCount").setValue(5)
        box.grab().save(str(SHOTS / "in_the_next_dialog.png"))
        box.accept()

    try:
        info = dialog._build_preview_column_menu(1)
        SHOTS.mkdir(parents=True, exist_ok=True)
        QTimer.singleShot(200, answer)
        with clock.freeze(NOW, 240):
            info.trigger("Date Filters/In the Next…")
            app.processEvents()
            assert dialog._steps[-1] == {"op": "date_clock_filter", "column": "When", "filter": "next_n_days", "count": 5}
            assert [r["Id"] for r in dialog._preview_candidate.rows] == ["r3", "r4"]  # 21 and 23 December
    finally:
        dialog.reject()


# ---- UX7.3 E: right-click Transform > Length (CL-013); Move Left / To Beginning and Clear Sort / Clear Filter where they apply (CL-015)
def _ctx_dialog(app):
    rows = [{"Code": f"abc{'x' * i}", "N": str(i), "M": str(10 - i)} for i in range(6)]
    dialog = TransformDataDialog(ImportCandidate("inline", ["Code", "N", "M"], rows, {}, []))
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    return dialog


def _menu_items(menu):
    return {a.text(): a for a in menu.actions()}


def test_right_click_transform_length_adds_the_length_step(app) -> None:
    dialog = _ctx_dialog(app)
    try:
        menu = dialog._build_header_context_menu(0)
        transform = _menu_items(menu)["Transform"].menu()
        items = _menu_items(transform)
        assert items["Length"].isEnabled()
        SHOTS.mkdir(parents=True, exist_ok=True)
        transform.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        app.processEvents()
        transform.grab().save(str(SHOTS / "right_click_transform_menu.png"))
        transform.hide()
        items["Length"].trigger()
        app.processEvents()
        assert dialog._steps[-1] == {"op": "transform_column_function", "column": "Code", "function": "text_length", "args": []}
        assert [int(r["Code"]) for r in dialog._preview_candidate.rows] == [3 + i for i in range(6)]  # plain Python: len("abc" + "x" * i)
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Text.Length" in dialog.formula_bar.text()
    finally:
        dialog.reject()


def test_right_click_transform_length_is_greyed_on_a_number_column(app) -> None:
    dialog = _ctx_dialog(app)
    try:
        assert dialog._add_step({"op": "transform_column_types", "columns": [["N", "whole_number"]]})
        length = _menu_items(_menu_items(dialog._build_header_context_menu(1))["Transform"].menu())["Length"]
        assert not length.isEnabled() and "needs a text column" in length.toolTip()
        json_item = _menu_items(_menu_items(dialog._build_header_context_menu(1))["Transform"].menu())["JSON"]
        assert not json_item.isEnabled()  # not wired: a record or list cannot be stored in a cell
    finally:
        dialog.reject()


def test_move_left_and_to_beginning_are_on_for_the_second_column(app) -> None:
    dialog = _ctx_dialog(app)
    try:
        move_first_column = _menu_items(_menu_items(dialog._build_header_context_menu(0))["Move"].menu())
        assert not move_first_column["Left"].isEnabled() and not move_first_column["To Beginning"].isEnabled()  # greyed where they cannot apply
        move = _menu_items(_menu_items(dialog._build_header_context_menu(1))["Move"].menu())
        assert move["Left"].isEnabled() and move["To Beginning"].isEnabled()
        move["To Beginning"].trigger()
        app.processEvents()
        assert dialog._preview_candidate.headers == ["N", "Code", "M"]
        move = _menu_items(_menu_items(dialog._build_header_context_menu(2))["Move"].menu())
        move["Left"].trigger()
        app.processEvents()
        assert dialog._preview_candidate.headers == ["N", "M", "Code"]
    finally:
        dialog.reject()


def test_clear_sort_and_clear_filter_are_on_after_a_sort_and_a_filter(app) -> None:
    dialog = _ctx_dialog(app)
    try:
        info = dialog._build_preview_column_menu(1)
        assert not info.action("Clear Sort").isEnabled() and not info.action("Clear Filter").isEnabled()  # nothing to clear yet
        assert dialog._add_step({"op": "sort_rows", "column": "N", "direction": "desc"})
        assert dialog._add_step({"op": "filter_rows", "column": "N", "operator": "greater_than", "value": "1"})
        info = dialog._build_preview_column_menu(1)
        assert info.action("Clear Sort").isEnabled() and info.action("Clear Filter").isEnabled()
        info.trigger("Clear Sort")
        app.processEvents()
        assert [s["op"] for s in dialog._steps] == ["filter_rows"]
        info = dialog._build_preview_column_menu(1)
        info.trigger("Clear Filter")
        app.processEvents()
        assert dialog._steps == []
    finally:
        dialog.reject()


# ---- UX7.3 r2: the new buttons must not push the older ones out of a narrow ribbon (regression: D22 and j03 on the 800 px editor)
OLD_ADD_COLUMN_BUTTONS = ["powerQueryAddDateButton", "powerQueryAddTimeButton", "powerQueryAddRoundingButton",
                          "powerQueryAddExtractButton", "powerQueryCommand_merge_columns"]
NEW_ADD_COLUMN_BUTTONS = ["powerQueryAddStandardButton", "powerQueryAddStatisticsButton", "powerQueryAddScientificButton",
                          "powerQueryAddInformationButton", "powerQueryAddTrigonometryButton", "powerQueryAddDurationButton"]  # UX8.3 B: Duration added (expectation change)


def _page_buttons(dialog, tab):
    from PySide6.QtWidgets import QWidget
    for index in range(dialog.ribbon_tabs.count()):
        if dialog.ribbon_tabs.tabText(index) == tab:
            dialog.ribbon_tabs.setCurrentIndex(index)
            return dialog.ribbon_tabs.widget(index)
    raise AssertionError(tab)


def _narrow_dialog(app, width):
    dialog = TransformDataDialog(_candidate())
    dialog.resize(width, 760)
    dialog.show()
    app.processEvents()
    return dialog


def _visible(page, name):
    button = page.findChild(QToolButton, name)
    return button is not None and button.isVisibleTo(page) and button.isVisible()


def test_narrow_add_column_keeps_the_old_buttons_and_lists_the_new_ones_under_more(app) -> None:
    dialog = _narrow_dialog(app, 806)  # the width at which the older Add Column groups exactly fill the ribbon
    try:
        page = _page_buttons(dialog, "Add Column")
        for name in OLD_ADD_COLUMN_BUTTONS:
            assert _visible(page, name), name
        mores = [b for b in page.findChildren(QToolButton, "powerQueryRibbonMoreButton") if b.isVisible()]
        assert mores
        listed = {a.text() for b in mores for a in b.menu().actions()}
        # UX8.3 B: Duration added; UX9.3 B1: Invoke Custom Function sits in the From Date and Number group, so it joins that More menu (expectation change; the old buttons stay visible)
        assert listed == {"Standard", "Statistics", "Scientific", "Information", "Trigonometry", "Duration", "Invoke Custom Function"}
        assert not any(_visible(page, name) for name in NEW_ADD_COLUMN_BUTTONS)
        # the More menu runs the same command menus (Standard > Multiply is the real action of the real button)
        more = next(b for b in mores if any(a.text() == "Standard" for a in b.menu().actions()))
        standard = next(a for a in more.menu().actions() if a.text() == "Standard")
        assert [a.text() for a in standard.menu().actions()] == [a.text() for a in dialog.findChild(
            QToolButton, "powerQueryAddStandardButton").menu().actions()]
    finally:
        dialog.reject()


def test_wide_add_column_shows_every_new_button_and_no_more_button(app) -> None:
    dialog = _narrow_dialog(app, 1600)
    try:
        page = _page_buttons(dialog, "Add Column")
        for name in OLD_ADD_COLUMN_BUTTONS + NEW_ADD_COLUMN_BUTTONS:
            assert _visible(page, name), name
        assert page.findChild(QToolButton, "powerQueryRibbonMoreButton") is None
        dialog.resize(806, 760)  # narrow again, then wide again: the buttons come back
        app.processEvents()
        assert page.findChild(QToolButton, "powerQueryRibbonMoreButton") is not None
        dialog.resize(1600, 760)
        app.processEvents()
        assert all(_visible(page, name) for name in NEW_ADD_COLUMN_BUTTONS)
        assert page.findChild(QToolButton, "powerQueryRibbonMoreButton") is None
    finally:
        dialog.reject()


def test_narrow_transform_keeps_the_text_buttons_and_folds_number_column_into_the_dropdown(app) -> None:
    dialog = _narrow_dialog(app, 806)
    try:
        page = _page_buttons(dialog, "Transform")
        for name in ("powerQueryCommand_uppercase_text", "powerQueryCommand_lowercase_text", "powerQueryCommand_trim_text"):
            assert _visible(page, name), name
        dropdowns = [b for b in page.findChildren(QToolButton, "powerQueryRibbonCollapsedGroup") if b.isVisible()]
        assert [b.property("groupTitle") for b in dropdowns] == ["Rows and Functions"]  # Number Column has no button of its own
        top = {a.text(): a for a in dropdowns[0].menu().actions()}
        assert "Reverse Rows" in top and "Number Column" in top
        assert {a.text() for a in top["Number Column"].menu().actions()} == {"Statistics", "Trigonometry", "Information", "Scientific"}
        reverse = dialog.ribbon_command_buttons["reverse_rows"]
        assert reverse is not None
    finally:
        dialog.reject()


# ---- UX7.3 r2 (done-when 3): Fixed decimal number and Percentage through the REAL controller, editor, Close & Apply, Data view, save and reopen
from unittest.mock import patch

from PySide6.QtCore import QObject, QPointF, QSettings, QUrl, Qt
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")
QML_DIR = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
# synthetic rows; Price has values of 5 and 6 decimals (the Fixed decimal type keeps four), Rate is a Percentage column
PRICE_TEXT = ["12.34567", "1000.123456", "-3", "0.5", "99.99994", "1.00005"]
RATE_TEXT = ["0.25", "0.5", "0.125", "1", "0.0625", "0.3333333"]
# expected cells by plain Decimal: four places, non-tie rows by quantize; 1.00005 is the one measured tie (Currency.From(1.00005) = 1.0000,
# docs/plans/2026-11-09-m-number-93-spec.json), written here by hand because half-up would give 1.0001
PRICE_FIXED = [Decimal("12.3457"), Decimal("1000.1235"), Decimal("-3"), Decimal("0.5"), Decimal("99.9999"), Decimal("1.0000")]
assert all(Decimal(t).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) == w for t, w in zip(PRICE_TEXT[:5], PRICE_FIXED[:5]))


def _controller(app, root: Path, name: str = "settings.ini") -> StudioController:
    return StudioController(app, QSettings(str(root / name), QSettings.Format.IniFormat))


def _model_rows(controller) -> list[list[str]]:
    model = controller.dataModel
    return [[str(model.data(model.index(r, c))) for c in range(model.columnCount())] for r in range(model.rowCount())]


def _type_of(controller, column: str) -> str:
    return next(item["type"] for item in controller.columnTypes if item["column"] == column)


def _pick_type_with_real_click(app, dialog, column_index: int, label: str) -> None:
    """The header Change Type menu of the Power Query preview, opened and clicked with the real mouse."""
    dialog.preview.selectColumn(column_index)
    menu = dialog._build_change_type_menu(column_index)
    action = next(a for a in menu.actions() if a.text() == label)
    menu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
    app.processEvents()
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    app.processEvents()


def _close_and_apply_with_real_click(app, dialog) -> None:
    button = dialog.findChild(QAbstractButton, "powerQueryCloseApplyButton")
    assert button is not None and button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    app.processEvents()


def _load_data_view(app, controller):
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML_DIR / "DataView.qml")))
    assert not component.isError(), "\n".join(e.toString() for e in component.errors())
    view = component.createWithInitialProperties({"appController": controller})
    assert view is not None
    app.processEvents()
    return engine, component, view


def _type_list_shows(app, view, column: str) -> str:
    """What the Data view's Change Type list reads for a column: pick the column in the 'Column type' list, read the type list."""
    column_combo = view.findChild(QObject, "typeColumnCombo")
    type_combo = view.findChild(QObject, "typeValueCombo")
    index = [str(h) for h in column_combo.property("model")].index(column)
    column_combo.setProperty("currentIndex", index)
    app.processEvents()
    return str(type_combo.property("currentText"))


def _save_data_view_png(app, view, path: Path) -> None:
    window = QQuickWindow()
    window.resize(1100, 640)
    view.setParentItem(window.contentItem())
    view.setWidth(1100)
    view.setHeight(640)
    window.show()
    app.processEvents()
    path.parent.mkdir(parents=True, exist_ok=True)
    assert window.grabWindow().save(str(path))
    window.close()


def test_fixed_decimal_and_percentage_through_editor_apply_data_view_save_and_reopen(app, tmp_path) -> None:
    source = tmp_path / "prices.csv"
    source.write_text("Item,Price,Rate\n" + "".join(f"r{i},{p},{r}\n" for i, (p, r) in enumerate(zip(PRICE_TEXT, RATE_TEXT))), encoding="utf-8")
    controller = _controller(app, tmp_path)
    assert controller._commit_import(source, parse_file(source))
    assert [_type_of(controller, c) for c in ("Price", "Rate")] == ["decimal_number", "decimal_number"]  # before: the detected types

    def edit_and_apply(dialog: TransformDataDialog) -> int:
        dialog.resize(1320, 760)
        dialog.show()
        app.processEvents()
        _pick_type_with_real_click(app, dialog, 1, "Fixed decimal number")
        _pick_type_with_real_click(app, dialog, 2, "Percentage")
        assert [s["type"] for s in dialog._steps if s["op"] == "convert_type"] == ["fixed_decimal", "percentage"]
        _close_and_apply_with_real_click(app, dialog)
        return dialog.result()

    with patch.object(TransformDataDialog, "exec", new=edit_and_apply):
        assert controller.transform_data_dialog(), controller._status_message

    expected_rows = [[f"r{i}", price, rate] for i, (price, rate) in enumerate(zip(PRICE_FIXED, [Decimal(t) for t in RATE_TEXT]))]

    def assert_shows_expected(owner) -> None:
        cells = _model_rows(owner)
        assert [r[0] for r in cells] == [r[0] for r in expected_rows]
        assert [Decimal(r[1]) for r in cells] == [r[1] for r in expected_rows]  # Fixed decimal: four places
        assert [Decimal(r[2]) for r in cells] == [r[2] for r in expected_rows]  # Percentage keeps the number as it is
        assert [_type_of(owner, c) for c in ("Price", "Rate")] == ["fixed_decimal", "percentage"]

    assert_shows_expected(controller)
    engine, component, view = _load_data_view(app, controller)
    assert _type_list_shows(app, view, "Price") == "Fixed decimal number"
    assert _type_list_shows(app, view, "Rate") == "Percentage"
    assert _type_list_shows(app, view, "Item") == "Text"
    _save_data_view_png(app, view, SHOTS / "data_view_fixed_decimal_after_apply.png")
    view.deleteLater()

    project = tmp_path / "typed.npa"
    assert controller._save_to(project)
    reopened = _controller(app, tmp_path, "reopened.ini")
    assert reopened.open_project_path(project)
    assert_shows_expected(reopened)
    engine2, component2, view2 = _load_data_view(app, reopened)
    assert _type_list_shows(app, view2, "Price") == "Fixed decimal number"
    assert _type_list_shows(app, view2, "Rate") == "Percentage"
    view2.deleteLater()


def _linked_here(fixture, folder, csv_text: str):
    """A copy of an old project whose linked CSV is written into `folder`: the saved temp path does not outlive a temp clean-up."""
    document = json.loads(fixture.read_text(encoding="utf-8"))
    source = document["data_sources"][0]
    linked = Path(folder) / source["name"]
    linked.write_text(csv_text, encoding="utf-8")
    source["path"] = str(linked)
    project = Path(folder) / fixture.name
    project.write_text(json.dumps(document), encoding="utf-8")
    return project


def test_a_project_written_by_the_old_code_opens_with_the_same_values_and_types(app, tmp_path) -> None:
    # tests/fixtures/ux73_old_project.npa was written by the fix37 code (before the two new types): a Quantity column converted from text to
    # whole number by a Power Query step and a decimal Price column with 5 and 6 decimals
    controller = _controller(app, tmp_path)
    csv_text = "Item,Qty,Price\na,7,12.34567\nb,12,1000.123456\nc,-3,0.5\nd,40,-2.25\n"
    assert controller.open_project_path(_linked_here(FIXTURES / "ux73_old_project.npa", tmp_path, csv_text))
    assert _model_rows(controller) == [["a", "7", "12.34567"], ["b", "12", "1000.123456"], ["c", "-3", "0.5"], ["d", "40", "-2.25"]]
    assert [(i["column"], i["type"]) for i in controller.columnTypes] == [("Item", "text"), ("Qty", "whole_number"), ("Price", "decimal_number")]
    engine, component, view = _load_data_view(app, controller)
    assert [_type_list_shows(app, view, c) for c in ("Item", "Qty", "Price")] == ["Text", "Whole number", "Decimal number"]
    view.deleteLater()


# ---- UX7.3 r2 item 3: a relationship on a Fixed decimal number / Percentage column (no measured Power BI answer: refused in words)
@pytest.mark.parametrize("type_name,label", [("fixed_decimal", "Fixed decimal number"), ("percentage", "Percentage")])
def test_a_relationship_on_a_fixed_decimal_or_percentage_key_is_refused_in_words(app, tmp_path, type_name, label) -> None:
    from analytics_studio.relationships import RelationshipError
    regions = tmp_path / "Regions.csv"
    orders = tmp_path / "Orders.csv"
    regions.write_text("RegionID,Region\n1,East\n2,West\n", encoding="utf-8")
    orders.write_text("OrderID,RegionID,Amount\n100,1,10\n101,1,5\n102,2,20\n", encoding="utf-8")
    controller = _controller(app, tmp_path)
    assert controller._commit_import(regions, parse_file(regions))
    regions_id = controller.activeTableId
    assert controller._commit_import(orders, parse_file(orders))
    orders_id = controller.activeTableId
    from analytics_studio.relationship_dialog import RelationshipDialog
    from PySide6.QtWidgets import QDialog
    # the same relationship on whole-number keys is fine (control)
    assert controller.selectTable(regions_id) and controller.setColumnType("RegionID", "whole_number")
    assert controller.selectTable(orders_id) and controller.setColumnType("RegionID", "whole_number")
    dialog = RelationshipDialog(controller._table_catalog, [], lambda items: controller._validate_relationship_candidate(items))
    dialog.from_table.setCurrentIndex(dialog.from_table.findData(regions_id))
    dialog.from_column.setCurrentIndex(dialog.from_column.findData("RegionID"))
    dialog.to_table.setCurrentIndex(dialog.to_table.findData(orders_id))
    dialog.to_column.setCurrentIndex(dialog.to_column.findData("RegionID"))
    dialog.cardinality.setCurrentIndex(dialog.cardinality.findData("one_to_many"))
    dialog.active_check.setChecked(True)
    dialog._apply_form()

    def save() -> QDialog.DialogCode:
        dialog._save()
        return dialog.result()

    with patch("analytics_studio.controller.RelationshipDialog", return_value=dialog), patch.object(dialog, "exec", side_effect=save):
        assert controller.manage_relationships()
    relationship = controller._project["model"]["relationships"][0]
    assert controller._validate_relationship_candidate([dict(relationship)])
    sentence = (f"A relationship on a {label} column is not available yet. "
                "Change the column to Decimal number or Whole number first.")
    # (a) changing the key column of an existing relationship to the new type is refused in words, the type stays
    assert controller.selectTable(regions_id) and not controller.setColumnType("RegionID", type_name)
    assert sentence in controller._status_message
    assert _type_of(controller, "RegionID") == "whole_number"
    # (b) a relationship made on a column that already has the new type is refused in words, never compared as text ("1.5" against "1.50")
    other = _controller(app, tmp_path, "other.ini")
    assert other._commit_import(regions, parse_file(regions)) and other._commit_import(orders, parse_file(orders))
    ids = {src["name"]: src["id"] for src in other._project["data_sources"]}
    assert other.selectTable(ids["Regions.csv"]) and other.setColumnType("RegionID", type_name)
    moved = dict(relationship, from_table_id=ids["Regions.csv"], to_table_id=ids["Orders.csv"])
    with pytest.raises(RelationshipError) as refused:
        other._validate_relationship_candidate([moved])
    assert str(refused.value) == sentence


# ---- OI-051: Square Root of a negative number is NaN and every row is kept (measured in Power BI, 2026-12-22)
def test_square_root_of_a_column_with_a_negative_value_gives_nan_and_keeps_every_row(app) -> None:
    candidate = _candidate(["4", "-1", "16", None, "0"], DECIMAL)
    step = {"op": "transform_column_function", "column": "N", "function": "number_sqrt", "args": []}
    result = apply_transformations(candidate, [TYPED, step])
    assert [None if row["N"] is None else str(row["N"]) for row in result.rows] == ["2", "NaN", "4", None, "0"]
    dialog = TransformDataDialog(candidate)
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    try:
        assert dialog._add_step(dict(TYPED))
        assert dialog._add_step(dict(step)), dialog.error_label.text()
        app.processEvents()
        shots = Path(os.environ.get("NPA_SHOTS", tempfile.gettempdir())) / "ux11_5_png"
        shots.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(shots / "square_root_nan.png"))
    finally:
        dialog.reject()