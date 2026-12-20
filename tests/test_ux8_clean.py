"""UX8.3: Date commands (Week of Month, Start / End of Week, End of Day), Duration, Transform > JSON, Invoke Custom Function.

Expected values are plain Python on the synthetic rows below or a named measured answer file (file and key in each test). Labels, new column
names and step names are NEEDS-PBI-CHECK labels (see the OPEN_ITEMS lines of UX8.3).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QToolButton

from analytics_studio import pq_column_commands as pcc
from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.power_query_m import parse_m_script, steps_to_m_script
from analytics_studio.transformations import TransformationError, apply_transformations

TESTS = Path(__file__).parent
SHOTS = Path(os.environ.get("UX8_SHOTS", str(Path(tempfile.gettempdir()) / "ux8_3_png")))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux8 clean"])


def _measured(file: str, key: str) -> str:
    """The Power BI answer text of one measured row (``id`` or ``key`` as in the answer file)."""
    for row in json.loads((TESTS / file).read_text()):
        if row.get("id") == key or row.get("key") == key:
            return row.get("pbi") or row.get("powerbi")
    raise KeyError(key)


# ---- A: Week of Month, Start of Week, End of Week, End of Day
STAMPS = ["2024-03-31", "2026-12-31", "2024-03-06", None, "2023-02-28", "2024-01-01", "2024-02-29"]


def _dates():
    return [None if v is None else dt.date.fromisoformat(v) for v in STAMPS]


def _start_of_week(d):  # Power BI default first day of the week: Sunday (measured, see the test below)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def _week_of_month(d):
    offset = (d.replace(day=1).weekday() + 1) % 7  # weekdays from Sunday of the 1st
    return (d.day - 1 + offset) // 7 + 1


DATE_A_CASES = [
    ("date_week_of_month", _week_of_month),
    ("date_start_of_week", _start_of_week),
    ("date_end_of_week", lambda d: _start_of_week(d) + dt.timedelta(days=6)),
    ("date_end_of_day", lambda d: d),  # a date stays a date (measured d1_324 etc.)
]
CANDIDATE_A = ImportCandidate("inline", ["When"], [{"When": v} for v in STAMPS], {}, [])
TYPED_DATE = {"op": "transform_column_types", "columns": [["When", "date"]]}


def _ints(values):
    return [None if v is None else (int(v) if hasattr(v, "to_integral_value") else v) for v in values]


@pytest.mark.parametrize("key,fn", DATE_A_CASES)
def test_week_and_day_commands_in_place_and_as_new_column(key, fn) -> None:
    want = [None if d is None else fn(d) for d in _dates()]
    command = pcc.COMMANDS[key]
    got = [r["When"] for r in apply_transformations(CANDIDATE_A, [TYPED_DATE, {"op": "transform_column_function", "column": "When", "function": key, "args": []}]).rows]
    assert _ints(got) == want
    out_type = pcc.resolved_output_type(key, [], "date")
    step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, "[When]", []), "output_type": out_type}
    added = [r[command.new_column_name] for r in apply_transformations(CANDIDATE_A, [TYPED_DATE, step]).rows]
    assert _ints(added) == want


def test_plain_python_rules_equal_the_measured_power_bi_answers() -> None:
    # Date.WeekOfMonth: tests/pq_audit1_answers.json key 326 (2024-03-31 = 6); tests/pq_datetime_answers.json d1_218 (2026-12-31 = 5), d1_70 (1900-01-01 = 1)
    assert _measured("pq_audit1_answers.json", "326") == 'V:text:"V:6"' and _week_of_month(dt.date(2024, 3, 31)) == 6
    assert _measured("pq_datetime_answers.json", "d1_218") == 'V:text:"V:5"' and _week_of_month(dt.date(2026, 12, 31)) == 5
    assert _measured("pq_datetime_answers.json", "d1_70") == 'V:text:"V:1"' and _week_of_month(dt.date(1900, 1, 1)) == 1
    # Date.StartOfWeek: pq_datetime_answers.json d1_95 (2026-12-31 -> 2026-12-27, a Sunday)
    assert _measured("pq_datetime_answers.json", "d1_95") == 'V:text:"V:\\"2026-12-27\\""' and _start_of_week(dt.date(2026, 12, 31)) == dt.date(2026, 12, 27)
    # Date.EndOfWeek on a datetime: pq_audit1_answers.json key 336 (3/9/2024 11:59:59 PM = the Saturday of 2024-03-06's week)
    assert "3/9/2024" in _measured("pq_audit1_answers.json", "336") and _start_of_week(dt.date(2024, 3, 6)) + dt.timedelta(days=6) == dt.date(2024, 3, 9)
    # Date.EndOfDay(#date(2026,6,15)) = 2026-06-15: pq_datetime_answers.json d1_324
    assert _measured("pq_datetime_answers.json", "d1_324") == 'V:text:"V:\\"2026-06-15\\""'


def test_week_and_day_commands_m_text_round_trip_and_types() -> None:
    for key, fn_name in (("date_week_of_month", "Date.WeekOfMonth"), ("date_start_of_week", "Date.StartOfWeek"),
                         ("date_end_of_week", "Date.EndOfWeek"), ("date_end_of_day", "Date.EndOfDay")):
        command = pcc.COMMANDS[key]
        step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, "[When]", []),
                "output_type": pcc.resolved_output_type(key, [], "date")}
        script = steps_to_m_script([TYPED_DATE, step], "Source")
        assert f"{fn_name}([When])" in script
        assert parse_m_script(script, "Source")[-1] == step
        assert pcc.formula_output_type(f"{fn_name}([When])", {"When": "date"}) == pcc.resolved_output_type(key, [], "date")
    assert pcc.resolved_output_type("date_week_of_month", [], "date") == "whole_number"
    assert pcc.resolved_output_type("date_start_of_week", [], "datetime") == "datetime"
    assert pcc.disabled_reason("date_week_of_month", "text", column_name="Code") is not None


def _dialog(app, candidate=None) -> TransformDataDialog:
    dialog = TransformDataDialog(candidate or CANDIDATE_A)
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    assert dialog._add_step(dict(TYPED_DATE))
    return dialog


def _menu_action(dialog, button_name, action_name):
    button = dialog.findChild(QToolButton, button_name)
    assert button is not None, button_name
    dialog._column_command_menu_state(button.menu())
    return next(a for a in button.menu().actions() if a.objectName() == action_name), button


def test_date_menus_list_the_new_items_and_run_from_a_real_click(app) -> None:
    dialog = _dialog(app)
    try:
        dialog.preview.selectColumn(0)
        for button_name, tab in (("powerQueryAddDateButton", "add"), ("powerQueryTransformDateButton", "transform")):
            button = dialog.findChild(QToolButton, button_name)
            labels = [a.text() for a in button.menu().actions()]
            for label in ("Week of Month", "Start of Week", "End of Week", "End of Day"):
                assert label in labels, (tab, label)
        action, button = _menu_action(dialog, "powerQueryAddDateButton", "pqColumnCommand_add_date_week_of_month")
        assert action.isEnabled()
        SHOTS.mkdir(parents=True, exist_ok=True)
        menu = button.menu()
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        app.processEvents()
        menu.grab().save(str(SHOTS / "add_date_menu.png"))
        menu.hide()
        action.trigger()
        app.processEvents()
        assert dialog._preview_candidate.headers[-1] == "Week of Month"
        assert _ints([r["Week of Month"] for r in dialog._preview_candidate.rows]) == [None if d is None else _week_of_month(d) for d in _dates()]
        dialog.preview.selectColumn(0)
        action, _ = _menu_action(dialog, "powerQueryTransformDateButton", "pqColumnCommand_transform_date_start_of_week")
        action.trigger()
        app.processEvents()
        assert [r["When"] for r in dialog._preview_candidate.rows] == [None if d is None else _start_of_week(d) for d in _dates()]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Date.StartOfWeek" in dialog.formula_bar.text()  # the app writes a bare function in Table.TransformColumns
        dialog.grab().save(str(SHOTS / "date_start_of_week_after.png"))
    finally:
        dialog.reject()
