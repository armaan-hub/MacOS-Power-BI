"""UX5.4: the Extract / Date / Rounding / Format column commands and the five Split Column items.

Expected values are plain Python on the synthetic rows below (never the app's own answer). The names (column names, step names, which column type
enables a command) are from docs, not measured: Microsoft's "Add Column" and "Transform" ribbon pages; the parked Power BI answer check can measure them.
"""

from __future__ import annotations

import datetime as dt
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QToolButton

from analytics_studio import pq_column_commands as pcc
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_custom_column import evaluate_m_formula, usable_m_formula
from analytics_studio.power_query_m import parse_m_script, steps_to_m_script
from analytics_studio.transformations import (
    TransformationError,
    apply_transformations,
    column_types_after_steps,
    split_text_by_characters,
    validate_steps,
)

CODES = ["Code-123", "ab", "", None, "HelloWorld42x"]
DATES = ["2024-03-05", "2024-12-31", "2023-02-28", None, "2024-01-01"]
NUMBERS = ["12.345", "7.6", "-2.5", None, "1000"]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux5 clean commands"])


def _candidate() -> ImportCandidate:
    rows = [{"Code": c, "When": d, "Amount": n} for c, d, n in zip(CODES, DATES, NUMBERS)]
    return ImportCandidate("inline", ["Code", "When", "Amount"], rows, {}, [])


TYPED = {"op": "transform_column_types", "columns": [["When", "date"], ["Amount", "decimal_number"]]}


def _column(steps, name):
    return [row[name] for row in apply_transformations(_candidate(), steps).rows]


def _dates():
    return [None if d is None else dt.date.fromisoformat(d) for d in DATES]


def _numbers():
    from decimal import Decimal
    return [None if n is None else Decimal(n) for n in NUMBERS]


# ---- expected values: plain Python on the synthetic rows
def _py_cells(function, values):
    return [None if v is None else function(v) for v in values]


TEXT_CASES = [
    ("text_length", [], lambda v: len(v)),
    ("first_characters", [3], lambda v: v[:3]),
    ("last_characters", [3], lambda v: v[-3:] if v else ""),
    ("text_range", [2, 4], lambda v: v[2:6]),
]
DATE_CASES = [
    ("date_year", lambda d: d.year),
    ("date_month", lambda d: d.month),
    ("date_month_name", lambda d: d.strftime("%B")),
    ("date_quarter", lambda d: (d.month - 1) // 3 + 1),
    ("date_day", lambda d: d.day),
    ("date_day_name", lambda d: d.strftime("%A")),
    ("date_start_of_month", lambda d: d.replace(day=1)),
    ("date_end_of_month", lambda d: (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)),
]


@pytest.mark.parametrize("key,args,expected", TEXT_CASES)
def test_text_commands_in_place_and_as_new_column(key, args, expected) -> None:
    want = _py_cells(expected, CODES)
    in_place = _column([{"op": "transform_column_function", "column": "Code", "function": key, "args": args}], "Code")
    assert [None if v is None else (int(v) if isinstance(v, (int,)) or hasattr(v, "to_integral_value") else v) for v in in_place] == want
    command = pcc.COMMANDS[key]
    step = {"op": "add_custom_column", "name": command.new_column_name,
            "expression": pcc.expression(key, "[Code]", args)}
    out_type = pcc.resolved_output_type(key, args, "text")
    if out_type != "text":
        step["output_type"] = out_type
    added = _column([step], command.new_column_name)
    assert [None if v is None else (int(v) if hasattr(v, "to_integral_value") else v) for v in added] == want


@pytest.mark.parametrize("key,expected", DATE_CASES)
def test_date_commands_in_place_and_as_new_column(key, expected) -> None:
    want = _py_cells(expected, _dates())
    command = pcc.COMMANDS[key]
    got = _column([TYPED, {"op": "transform_column_function", "column": "When", "function": key, "args": []}], "When")
    assert [None if v is None else (v if not hasattr(v, "to_integral_value") else int(v)) for v in got] == want
    step = {"op": "add_custom_column", "name": command.new_column_name,
            "expression": pcc.expression(key, "[When]", []),
            **({} if pcc.resolved_output_type(key, [], "date") == "text" else {"output_type": pcc.resolved_output_type(key, [], "date")})}
    got_new = _column([TYPED, step], command.new_column_name)
    assert [None if v is None else (v if not hasattr(v, "to_integral_value") else int(v)) for v in got_new] == want


def test_rounding_commands() -> None:
    import math
    values = [float(n) if n is not None else None for n in NUMBERS]
    for key, args, fn in (
        ("round_up", [], lambda x: math.ceil(x)),
        ("round_down", [], lambda x: math.floor(x)),
        ("round", [1], lambda x: round(x + (1e-9 if x > 0 else -1e-9), 1)),  # no .x5 ties in the data except 12.345 (kept away from a tie below)
    ):
        want = [None if x is None else fn(x) for x in values]
        got = _column([TYPED, {"op": "transform_column_function", "column": "Amount", "function": key, "args": args}], "Amount")
        assert [None if v is None else float(v) for v in got] == [None if w is None else float(w) for w in want], key


def test_prefix_and_suffix() -> None:
    assert _column([{"op": "transform_column_function", "column": "Code", "function": "add_prefix", "args": ["ID-"]}], "Code") == [
        None if c is None else "ID-" + c for c in CODES]
    assert _column([{"op": "transform_column_function", "column": "Code", "function": "add_suffix", "args": ["!"]}], "Code") == [
        None if c is None else c + "!" for c in CODES]


def test_wrong_column_type_is_refused_with_a_reason() -> None:
    with pytest.raises(TransformationError, match="needs a date or date/time column"):
        apply_transformations(_candidate(), [{"op": "transform_column_function", "column": "Code", "function": "date_year", "args": []}])
    with pytest.raises(TransformationError, match="needs a text column"):
        column_types_after_steps(["Code", "When", "Amount"], [TYPED, {"op": "transform_column_function", "column": "Amount", "function": "text_length", "args": []}])
    assert pcc.disabled_reason("round", "whole_number") is None
    assert "needs a number column" in pcc.disabled_reason("round", "text", column_name="Code")


def test_arguments_are_checked() -> None:
    with pytest.raises(TransformationError):
        validate_steps([{"op": "transform_column_function", "column": "Code", "function": "first_characters", "args": [-1]}])
    with pytest.raises(TransformationError):
        validate_steps([{"op": "transform_column_function", "column": "Code", "function": "nope", "args": []}])


# ---- M text and save / reopen
M_CASES = [
    ({"op": "transform_column_function", "column": "Code", "function": "text_length", "args": []},
     'Table.TransformColumns(Source, {{"Code", Text.Length, Int64.Type}})'),
    ({"op": "transform_column_function", "column": "Code", "function": "first_characters", "args": [3]},
     'Table.TransformColumns(Source, {{"Code", each Text.Start(_, 3), type text}})'),
    ({"op": "transform_column_function", "column": "Code", "function": "text_range", "args": [2, 4]},
     'Table.TransformColumns(Source, {{"Code", each Text.Middle(_, 2, 4), type text}})'),
    ({"op": "transform_column_function", "column": "Amount", "function": "round", "args": [2]},
     'Table.TransformColumns(Source, {{"Amount", each Number.Round(_, 2), type number}})'),
    ({"op": "transform_column_function", "column": "Amount", "function": "round_up", "args": []},
     'Table.TransformColumns(Source, {{"Amount", Number.RoundUp, Int64.Type}})'),
    ({"op": "transform_column_function", "column": "Code", "function": "add_prefix", "args": ['say "hi" ']},
     'Table.TransformColumns(Source, {{"Code", each "say ""hi"" " & _, type text}})'),
    ({"op": "split_column_by_characters", "column": "Code", "mode": "repeat", "count": 3}, "Splitter.SplitTextByRepeatedLengths(3)"),
    ({"op": "split_column_by_characters", "column": "Code", "mode": "right", "count": 2}, "Text.End(_, 2)"),
    ({"op": "split_column_by_characters", "column": "Code", "mode": "lower_upper", "count": 0}, 'Splitter.SplitTextByCharacterTransition({"a".."z"}, {"A".."Z"})'),
    ({"op": "split_column_by_characters", "column": "Code", "mode": "digit_nondigit", "count": 0}, 'each not List.Contains({"0".."9"}, _)'),
]


@pytest.mark.parametrize("step,fragment", M_CASES)
def test_m_text_and_round_trip_and_save_reopen(step, fragment) -> None:
    script = steps_to_m_script([step], "Source")
    assert fragment in script
    assert parse_m_script(script, "Source") == [step]
    assert validate_steps(json.loads(json.dumps([step]))) == [step]  # the project file keeps the step as JSON


def test_date_start_of_month_keeps_the_date_time_type() -> None:
    types = column_types_after_steps(
        ["When"],
        [{"op": "transform_column_types", "columns": [["When", "datetime"]]},
         {"op": "transform_column_function", "column": "When", "function": "date_start_of_month", "args": []}],
    )
    assert types["When"] == "datetime"


def test_step_names_are_unique_and_from_the_command() -> None:
    from analytics_studio.power_query_step_names import assign_step_names
    steps = [
        {"op": "transform_column_function", "column": "Code", "function": "text_length", "args": []},
        {"op": "transform_column_function", "column": "Code", "function": "add_suffix", "args": ["x"]},
        {"op": "split_column_by_characters", "column": "Code", "mode": "lower_upper", "count": 0},
    ]
    assert assign_step_names(steps) == ["Extracted Text Length", "Added Suffix", "Split Column by Character Transition"]


# ---- split by characters
SPLIT_CASES = [
    ("right", 3, "Code-123", ["Code-", "123"]),
    ("right", 3, "ab", ["", "ab"]),
    ("repeat", 3, "abcdefgh", ["abc", "def", "gh"]),
    ("lower_upper", 0, "helloWorld", ["hello", "World"]),
    ("lower_upper", 0, "HelloWorldFoo", ["Hello", "World", "Foo"]),
    ("upper_lower", 0, "ABcd", ["AB", "cd"]),
    ("digit_nondigit", 0, "AB12cd34", ["AB12", "cd34"]),
    ("nondigit_digit", 0, "AB12cd34", ["AB", "12cd", "34"]),
]


@pytest.mark.parametrize("mode,count,text,expected", SPLIT_CASES)
def test_split_text_by_characters_matches_plain_python(mode, count, text, expected) -> None:
    assert split_text_by_characters(text, mode, count) == expected


def test_split_step_makes_numbered_columns_and_pads_with_null() -> None:
    steps = [{"op": "split_column_by_characters", "column": "Code", "mode": "repeat", "count": 4}]
    result = apply_transformations(_candidate(), steps)
    # plain Python: the longest text is "HelloWorld42x" (13 characters) = 4 chunks of up to 4; an empty text has no chunk
    chunks = [None if c is None else [c[i:i + 4] for i in range(0, len(c), 4)] for c in CODES]
    width = max(len(c) for c in chunks if c is not None)
    assert result.headers == [f"Code.{n}" for n in range(1, width + 1)] + ["When", "Amount"]
    for n in range(width):
        assert [row[f"Code.{n + 1}"] for row in result.rows] == [
            None if c is None or n >= len(c) else c[n] for c in chunks]
    assert column_types_after_steps(["Code", "When", "Amount"], steps)["Code.1"] == "text"


@pytest.mark.parametrize("mode,count,text", [
    ("repeat", 3, "abcdefgh"), ("repeat", 3, ""), ("right", 2, "abcde"), ("right", 5, "abc"), ("lower_upper", 0, "helloWorldFoo"), ("upper_lower", 0, "ABcdEFgh"),
    ("digit_nondigit", 0, "AB12cd34"), ("nondigit_digit", 0, "AB12cd34"),
])
def test_split_matches_the_m_engine(mode, count, text) -> None:
    """The M engine (checked against Power BI Desktop) gives the same parts as the step."""
    from analytics_studio.power_query_m import _m_character_splitter
    if mode == "right":
        formula = f'Text.Combine({{Text.Start([T], List.Max({{0, Text.Length([T]) - {count}}})), Text.End([T], {count})}}, "|")'
    else:
        formula = f'Text.Combine({_m_character_splitter(mode, count)}([T]), "|")'
    compiled = usable_m_formula(formula)
    assert compiled is not None
    assert evaluate_m_formula(compiled, {"T": text}) == "|".join(split_text_by_characters(text, mode, count))


# ---- the real editor
def _dialog(app) -> TransformDataDialog:
    dialog = TransformDataDialog(_candidate())
    dialog.resize(1280, 760)
    dialog.show()
    app.processEvents()
    return dialog


def test_ribbon_menus_in_the_editor(app) -> None:
    dialog = _dialog(app)
    try:
        assert dialog._add_step(dict(TYPED))
        # a date column: Year is on, Length is off with a reason
        dialog.preview.selectColumn(1)
        date_button = dialog.findChild(QToolButton, "powerQueryTransformDateButton")
        extract_button = dialog.findChild(QToolButton, "powerQueryTransformExtractButton")
        dialog._column_command_menu_state(date_button.menu())
        dialog._column_command_menu_state(extract_button.menu())
        by_name = {a.objectName(): a for a in date_button.menu().actions() + extract_button.menu().actions()}
        assert by_name["pqColumnCommand_transform_date_year"].isEnabled()
        length = by_name["pqColumnCommand_transform_text_length"]
        assert not length.isEnabled() and "needs a text column" in length.toolTip()
        # run Year in place from the editor
        before = len(dialog._steps)
        assert dialog._run_column_command("date_year", add_column=False)
        assert len(dialog._steps) == before + 1 and dialog._steps[-1]["op"] == "transform_column_function"
        names = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())]
        assert names[-1] == "Extracted Year"
        # the formula bar shows valid M, and selecting the step in the list does not crash the editor
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Table.TransformColumns" in dialog.formula_bar.text() and "Date.Year" in dialog.formula_bar.text()
    finally:
        dialog.reject()


def test_add_column_command_writes_a_new_column_and_split_items_are_enabled(app) -> None:
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(0)
        assert dialog._run_column_command("text_length", add_column=True)
        assert dialog._preview_candidate.headers[-1] == "Length"
        assert dialog._steps[-1]["op"] == "add_custom_column" and dialog._steps[-1]["output_type"] == "whole_number"
        dialog.preview.selectColumn(0)
        assert dialog._run_split_by_characters("repeat", 4)
        assert dialog._preview_candidate.headers[:3] == ["Code.1", "Code.2", "Code.3"]
        for name in ("splitColumnByCharactersAction", "splitColumn_lower_upper_Action", "splitColumn_upper_lower_Action",
                     "splitColumn_digit_nondigit_Action", "splitColumn_nondigit_digit_Action"):
            actions = [a for a in dialog.findChildren(QAction) if a.objectName() == name]
            assert actions and all(a.isEnabled() for a in actions), name
    finally:
        dialog.reject()
