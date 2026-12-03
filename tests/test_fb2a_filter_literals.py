"""FB2a: the generated M for equals / not-equals row filters means what the saved step does.

A row filter on a numeric, logical, date, datetime or time column is written as a typed M literal (``[N] = 2.5``,
``[B] = true``, ``[D] = #date(2026, 1, 31)``) when parsing that literal gives back the stored value text exactly.
Text and unknown columns keep the text literal. The step's own result does not change.
"""

from __future__ import annotations

import os
import unittest
from datetime import date, datetime, time
from decimal import Decimal

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.m_query_source import evaluate_m_query
from analytics_studio.power_query_m import (
    PowerQueryMEditorDialog,
    canonical_step_content,
    m_script_matches_steps,
    parse_m_query_script,
    steps_to_m_script,
)
from analytics_studio.transformations import apply_transformations

M_TYPE = {
    "text": "text", "decimal_number": "number", "whole_number": "Int64.Type",
    "boolean": "logical", "date": "date", "datetime": "datetime", "time": "time",
}


def m_cell(value, column_type):
    if value is None:
        return "null"
    if column_type == "text":
        return '"' + str(value).replace('"', '""') + '"'
    if column_type == "boolean":
        return "true" if value else "false"
    if column_type in {"decimal_number", "whole_number"}:
        return format(value, "f")
    if column_type == "date":
        return f"#date({value.year}, {value.month}, {value.day})"
    if column_type == "datetime":
        return (
            f"#datetime({value.year}, {value.month}, {value.day}, "
            f"{value.hour}, {value.minute}, {value.second})"
        )
    if column_type == "time":
        return f"#time({value.hour}, {value.minute}, {value.second})"
    raise AssertionError(column_type)


def table_literal(types, rows):
    headers = list(types)
    type_text = ", ".join(f"{h} = {M_TYPE[types[h]]}" for h in headers)
    body = ", ".join(
        "{" + ", ".join(m_cell(row[h], types[h]) for h in headers) + "}" for row in rows
    )
    return f"#table(type table [{type_text}], {{{body}}})"


def step_ids(steps, types, rows):
    headers = list(types)
    candidate = ImportCandidate("inline", headers, [dict(r) for r in rows], {}, [])
    result = apply_transformations(candidate, steps, initial_types=types)
    return [row["Id"] for row in result.rows]


def m_ids(steps, types, rows):
    script = steps_to_m_script(steps, "Q", initial_column_types=types)
    literal = table_literal(types, rows)
    assert 'Source = #"Q",' in script, script
    script = script.replace('Source = #"Q",', f"Source = {literal},", 1)
    return [row["Id"] for row in evaluate_m_query(script, "src", "Q").rows]


def filter_step(column, operator, value):
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


def advanced(*clauses):
    return {"op": "filter_rows_advanced", "clauses": [
        {"column": c, "operator": o, "value": v, "join": j} for c, o, v, j in clauses
    ]}


NUMBER_TYPES = {"Id": "text", "N": "decimal_number"}
NUMBER_ROWS = [
    {"Id": "r1", "N": Decimal("2.5")},
    {"Id": "r2", "N": Decimal("-2.5")},
    {"Id": "r3", "N": Decimal("0")},
    {"Id": "r4", "N": Decimal("-0")},
    {"Id": "r5", "N": None},
    {"Id": "r6", "N": Decimal("2.50")},
    {"Id": "r7", "N": Decimal("123456789012345")},
    {"Id": "r8", "N": Decimal("3")},
]

DATE_TYPES = {"Id": "text", "D": "date"}
DATE_ROWS = [
    {"Id": "d1", "D": date(2026, 1, 31)},
    {"Id": "d2", "D": date(2026, 2, 1)},
    {"Id": "d3", "D": None},
    {"Id": "d4", "D": date(2026, 1, 31)},
]

BOOL_TYPES = {"Id": "text", "B": "boolean"}
BOOL_ROWS = [
    {"Id": "b1", "B": True},
    {"Id": "b2", "B": False},
    {"Id": "b3", "B": None},
]

DATETIME_TYPES = {"Id": "text", "T": "datetime"}
DATETIME_ROWS = [
    {"Id": "t1", "T": datetime(2026, 1, 31, 10, 0, 0)},
    {"Id": "t2", "T": datetime(2026, 1, 31, 0, 0, 0)},
]

TIME_TYPES = {"Id": "text", "H": "time"}
TIME_ROWS = [
    {"Id": "h1", "H": time(10, 30, 0)},
    {"Id": "h2", "H": time(9, 0, 0)},
]

TEXT_TYPES = {"Id": "text", "C": "text"}
TEXT_ROWS = [
    {"Id": "x1", "C": "007"},
    {"Id": "x2", "C": "7"},
    {"Id": "x3", "C": "2.5"},
    {"Id": "x4", "C": "2.50"},
    {"Id": "x5", "C": ""},
]

CASES = [
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "2.5"), id="num-equals-2.5"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "not_equals", "2.5"), id="num-not-equals-2.5"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "-2.5"), id="num-equals-negative"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "0"), id="num-equals-zero"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "-0"), id="num-equals-minus-zero"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "123456789012345"), id="num-equals-15-digits"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "equals", "abc"), id="num-equals-unparseable"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "greater_than", "-3"), id="num-greater-negative"),
    pytest.param(NUMBER_TYPES, NUMBER_ROWS, filter_step("N", "less_than", "-1"), id="num-less-negative"),
    pytest.param(DATE_TYPES, DATE_ROWS, filter_step("D", "equals", "2026-01-31"), id="date-equals"),
    pytest.param(DATE_TYPES, DATE_ROWS, filter_step("D", "not_equals", "2026-01-31"), id="date-not-equals"),
    pytest.param(DATE_TYPES, DATE_ROWS, filter_step("D", "equals", "2026-02-30"), id="date-equals-invalid"),
    pytest.param(BOOL_TYPES, BOOL_ROWS, filter_step("B", "equals", "true"), id="bool-equals-true"),
    pytest.param(BOOL_TYPES, BOOL_ROWS, filter_step("B", "not_equals", "true"), id="bool-not-equals-true"),
    pytest.param(BOOL_TYPES, BOOL_ROWS, filter_step("B", "equals", "false"), id="bool-equals-false"),
    pytest.param(DATETIME_TYPES, DATETIME_ROWS, filter_step("T", "equals", "2026-01-31T10:00:00"), id="datetime-equals"),
    pytest.param(TIME_TYPES, TIME_ROWS, filter_step("H", "equals", "10:30:00"), id="time-equals"),
    pytest.param(TEXT_TYPES, TEXT_ROWS, filter_step("C", "equals", "007"), id="text-equals-007"),
    pytest.param(TEXT_TYPES, TEXT_ROWS, filter_step("C", "equals", "2.5"), id="text-equals-2.5"),
    pytest.param(TEXT_TYPES, TEXT_ROWS, filter_step("C", "not_equals", "007"), id="text-not-equals-007"),
]


@pytest.mark.parametrize("types,rows,step", CASES)
def test_step_rows_match_generated_m_rows(types, rows, step):
    assert step_ids([step], types, rows) == m_ids([step], types, rows)


def test_number_equals_writes_typed_literal():
    script = steps_to_m_script([filter_step("N", "equals", "2.5")], "Q", initial_column_types=NUMBER_TYPES)
    assert "each [N] = 2.5)" in script
    assert '"2.5"' not in script


def test_number_not_equals_writes_typed_literal():
    script = steps_to_m_script([filter_step("N", "not_equals", "2.5")], "Q", initial_column_types=NUMBER_TYPES)
    assert "each [N] <> 2.5)" in script


def test_negative_number_writes_typed_literal_and_round_trips():
    step = filter_step("N", "equals", "-2.5")
    script = steps_to_m_script([step], "Q", initial_column_types=NUMBER_TYPES)
    assert "each [N] = -2.5)" in script
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=NUMBER_TYPES)


def test_date_equals_writes_typed_literal_and_round_trips():
    step = filter_step("D", "equals", "2026-01-31")
    script = steps_to_m_script([step], "Q", initial_column_types=DATE_TYPES)
    assert "each [D] = #date(2026, 1, 31)" in script
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=DATE_TYPES)


def test_bool_equals_writes_typed_literal():
    script = steps_to_m_script([filter_step("B", "equals", "true")], "Q", initial_column_types=BOOL_TYPES)
    assert "each [B] = true)" in script


def test_text_column_keeps_text_literal():
    script = steps_to_m_script([filter_step("C", "equals", "007")], "Q", initial_column_types=TEXT_TYPES)
    assert 'each [C] = "007")' in script


def test_hand_typed_leading_zero_on_text_column_still_reads_as_before():
    # The existing parser reads the unquoted number 007 as 7. This change must not alter that for text columns.
    script = (
        'let\n    Source = #"Q",\n'
        '    F = Table.SelectRows(Source, each [C] = 007)\nin\n    F'
    )
    _sources, steps = parse_m_query_script(script, "Q", initial_column_types=TEXT_TYPES)
    assert steps[-1]["value"] == "7"


def test_old_text_literal_script_still_matches_its_step():
    step = filter_step("N", "equals", "2.5")
    script = (
        'let\n    Source = #"Q",\n'
        '    #"Filtered Rows" = Table.SelectRows(Source, each [N] = "2.5")\nin\n    #"Filtered Rows"'
    )
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=NUMBER_TYPES)


def test_date_inside_or_group_round_trips():
    step = advanced(
        ("D", "equals", "2026-01-31", "and"),
        ("D", "equals", "2026-02-01", "or"),
    )
    script = steps_to_m_script([step], "Q", initial_column_types=DATE_TYPES)
    assert "[D] = #date(2026, 1, 31) or [D] = #date(2026, 2, 1)" in script
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=DATE_TYPES)
    assert step_ids([step], DATE_TYPES, DATE_ROWS) == m_ids([step], DATE_TYPES, DATE_ROWS)


def test_checklist_style_or_group_on_number_matches_engine():
    step = advanced(
        ("N", "equals", "2.5", "and"),
        ("N", "equals", "-2.5", "or"),
        ("N", "is_null", "", "or"),
    )
    assert step_ids([step], NUMBER_TYPES, NUMBER_ROWS) == m_ids([step], NUMBER_TYPES, NUMBER_ROWS)
    script = steps_to_m_script([step], "Q", initial_column_types=NUMBER_TYPES)
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=NUMBER_TYPES)


def test_several_filters_in_one_step_match_engine():
    step = advanced(
        ("N", "equals", "2.5", "and"),
        ("D", "equals", "2026-01-31", "or"),
    )
    types = {"Id": "text", "N": "decimal_number", "D": "date"}
    rows = [
        {"Id": "m1", "N": Decimal("2.5"), "D": None},
        {"Id": "m2", "N": Decimal("1"), "D": date(2026, 1, 31)},
        {"Id": "m3", "N": Decimal("2.5"), "D": date(2026, 2, 1)},
    ]
    assert step_ids([step], types, rows) == m_ids([step], types, rows)


def test_round_trip_for_each_typed_literal_kind():
    cases = [
        (NUMBER_TYPES, filter_step("N", "equals", "2.5")),
        (NUMBER_TYPES, filter_step("N", "equals", "-0")),
        (DATE_TYPES, filter_step("D", "equals", "2026-01-31")),
        (BOOL_TYPES, filter_step("B", "not_equals", "false")),
        (DATETIME_TYPES, filter_step("T", "equals", "2026-01-31T10:00:00")),
        (TIME_TYPES, filter_step("H", "equals", "10:30:00")),
    ]
    for types, step in cases:
        script = steps_to_m_script([step], "Q", initial_column_types=types)
        assert m_script_matches_steps(script, "Q", [step], initial_column_types=types), script


def test_text_literal_on_text_column_does_not_read_as_number():
    # A quoted number stays text, so the step compares text with text.
    script = (
        'let\n    Source = #"Q",\n'
        '    F = Table.SelectRows(Source, each [C] = "2.5")\nin\n    F'
    )
    _sources, steps = parse_m_query_script(script, "Q", initial_column_types=TEXT_TYPES)
    assert steps[-1]["value"] == "2.5"


TEXT_KEPT_CASES = [
    # (column type, stored value, reason)
    ("decimal_number", "007", "leading zeros read back as 7"),
    ("decimal_number", "12345678901234567890", "more than 15 significant digits"),
    ("decimal_number", ".5", "reads back as 0.5"),
    ("decimal_number", "2.50", "reads back as 2.5"),
    ("decimal_number", "1E+3", "reads back as 1000"),
    ("decimal_number", "abc", "not a number"),
    ("decimal_number", " 2.5", "surrounding space"),
    ("boolean", "TRUE", "reads back as true"),
    ("date", "2026-2-1", "not ISO text"),
    ("date", "2026-02-30", "not a date"),
    ("datetime", "2026-01-31 10:00:00", "space separator reads back as T form"),
    ("datetime", "2026-01-31", "date only reads back with a time"),
    ("time", "10:30", "reads back with seconds"),
    ("text", "007", "text columns keep the text literal"),
    ("any", "2.5", "unknown column type keeps the text literal"),
    (None, "2.5", "no column type keeps the text literal"),
]


@pytest.mark.parametrize("column_type,value,reason", TEXT_KEPT_CASES)
def test_values_that_do_not_read_back_keep_text_literal(column_type, value, reason):
    types = {"Id": "text", "C": column_type} if column_type else {"Id": "text", "C": "text"}
    step = filter_step("C", "equals", value)
    script = steps_to_m_script([step], "Q", initial_column_types=types)
    assert f'each [C] = "{value}")' in script, reason
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=types), reason


KNOWN_DIFFERENCES = [
    # Step and M cannot agree here: today's text literal is kept and the difference is reported, not changed.
    ("decimal_number", "007", "step: number cell 7 equals \"007\"; M: text literal never equals a number"),
    ("decimal_number", "12345678901234567890", "step compares the exact number; M text literal never equals a number"),
    ("decimal_number", ".5", "step: number cell 0.5 equals \".5\"; M: text literal never equals a number"),
    ("boolean", "TRUE", "step: logical cell equals \"TRUE\"; M: text literal never equals a logical"),
    ("datetime", "2026-01-31 10:00:00", "step compares the T text form; M text literal never equals a datetime"),
]


@pytest.mark.parametrize("column_type,value,reason", KNOWN_DIFFERENCES)
def test_known_differences_keep_today_text_literal(column_type, value, reason):
    types = {"Id": "text", "C": column_type}
    script = steps_to_m_script([filter_step("C", "equals", value)], "Q", initial_column_types=types)
    assert f'each [C] = "{value}")' in script, reason


def test_negative_number_needs_numeric_column():
    script = (
        'let\n    Source = #"Q",\n'
        '    F = Table.SelectRows(Source, each [C] = -7)\nin\n    F'
    )
    with pytest.raises(Exception):
        parse_m_query_script(script, "Q", initial_column_types=TEXT_TYPES)


def test_typed_date_needs_matching_column():
    script = (
        'let\n    Source = #"Q",\n'
        '    F = Table.SelectRows(Source, each [C] = #date(2026, 1, 31))\nin\n    F'
    )
    with pytest.raises(Exception):
        parse_m_query_script(script, "Q", initial_column_types=TEXT_TYPES)


def test_negative_number_parses_on_numeric_column():
    script = (
        'let\n    Source = #"Q",\n'
        '    F = Table.SelectRows(Source, each [N] = -2.5)\nin\n    F'
    )
    _sources, steps = parse_m_query_script(script, "Q", initial_column_types=NUMBER_TYPES)
    assert steps[-1] == filter_step("N", "equals", "-2.5")


def test_greater_than_negative_number_round_trips_on_number_column():
    step = filter_step("N", "greater_than", "-3")
    script = steps_to_m_script([step], "Q", initial_column_types=NUMBER_TYPES)
    assert m_script_matches_steps(script, "Q", [step], initial_column_types=NUMBER_TYPES)


def test_parameter_comparison_is_unchanged():
    step = {"op": "filter_rows", "column": "N", "operator": "equals", "parameter": "Pick"}
    script = steps_to_m_script([step], "Q", initial_column_types=NUMBER_TYPES, parameter_names={"Pick"})
    assert "each [N] = Pick)" in script


def test_round_trip_sweep_of_every_literal_the_renderer_can_emit():
    from analytics_studio.power_query_m import _typed_filter_literal

    values = {
        "decimal_number": ["0", "-0", "2.5", "-2.5", "10", "-10.25", "123456789012345", "-123456789012345", "2.50", "007"],
        "whole_number": ["0", "42", "-42", "9007199254740993"],
        "boolean": ["true", "false"],
        "date": ["2026-01-31", "1900-01-01", "2026-02-30"],
        "datetime": ["2026-01-31T10:00:00", "2026-01-31T00:00:00", "2026-01-31 10:00:00"],
        "time": ["10:30:00", "00:00:00", "10:30"],
    }
    emitted = 0
    for column_type, items in values.items():
        types = {"Id": "text", "C": column_type}
        for value in items:
            literal = _typed_filter_literal(value, column_type)
            if literal is None:
                continue
            emitted += 1
            step = filter_step("C", "equals", value)
            script = steps_to_m_script([step], "Q", initial_column_types=types)
            assert m_script_matches_steps(script, "Q", [step], initial_column_types=types), (column_type, value)
    # 19 of the 27 sample values get a typed literal; the other 8 keep the text literal (rule B).
    assert emitted == 19


class AdvancedEditorDoneTests(unittest.TestCase):
    """Unchanged Done in the real Advanced Editor dialog keeps typed filter steps equal."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["FB2a tests"])

    def tearDown(self) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()
        self.app.processEvents()

    def test_unchanged_done_leaves_typed_filter_steps_equal(self) -> None:
        types = {"Id": "text", "N": "decimal_number", "D": "date", "B": "boolean"}
        headers = list(types)
        rows = [
            {"Id": "p1", "N": "2.5", "D": "2026-01-31", "B": "true"},
            {"Id": "p2", "N": "-2.5", "D": "2026-02-01", "B": "false"},
            {"Id": "p3", "N": "", "D": "", "B": ""},
        ]
        steps = [
            filter_step("N", "equals", "2.5"),
            advanced(("D", "equals", "2026-01-31", "and"), ("N", "not_equals", "-2.5", "or")),
            filter_step("B", "equals", "true"),
        ]
        source = ImportCandidate("inline", headers, rows, {}, [])
        dialog = PowerQueryMEditorDialog(
            source, steps, "Sheet_1", source_column_types=types,
        )
        self.assertIn("[N] = 2.5", dialog.editor.toPlainText())
        self.assertTrue(dialog.done_button.isEnabled())
        with patch.object(QMessageBox, "warning") as warned, patch.object(QMessageBox, "critical") as failed:
            dialog.done_button.click()
        warned.assert_not_called()
        failed.assert_not_called()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(
            [canonical_step_content(s) for s in dialog.steps],
            [canonical_step_content(s) for s in steps],
        )
        dialog.deleteLater()


class FormulaBarEnterTests(unittest.TestCase):
    """Formula-bar Enter on an unchanged typed filter step leaves every step equal."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["FB2a tests"])

    def tearDown(self) -> None:
        for widget in list(QApplication.topLevelWidgets()):
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.reject()
        self.app.processEvents()

    def test_formula_bar_enter_on_unchanged_typed_filters_keeps_steps(self) -> None:
        rows = [
            {"Id": "p1", "N": Decimal("2.5"), "D": date(2026, 1, 31)},
            {"Id": "p2", "N": Decimal("-2.5"), "D": date(2026, 2, 1)},
            {"Id": "p3", "N": None, "D": None},
        ]
        candidate = ImportCandidate("inline", ["Id", "N", "D"], rows, {}, [])
        steps = [
            filter_step("N", "equals", "2.5"),
            filter_step("D", "equals", "2026-01-31"),
            filter_step("N", "not_equals", "-2.5"),
        ]
        dialog = TransformDataDialog(candidate, steps=steps, query_name="Sheet_1")
        dialog.resize(1300, 800)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        before = [canonical_step_content(s) for s in dialog._steps]
        with patch.object(QMessageBox, "warning") as warned, patch.object(QMessageBox, "critical") as failed:
            for index in range(len(steps)):
                getattr(dialog, "_select_step_row", dialog.step_list.setCurrentRow)(index)
                self.app.processEvents()
                self.assertIn("each", dialog.formula_bar.text())
                dialog.formula_bar.returnPressed.emit()
                self.app.processEvents()
                self.assertEqual([canonical_step_content(s) for s in dialog._steps], before, index)
        warned.assert_not_called()
        failed.assert_not_called()
