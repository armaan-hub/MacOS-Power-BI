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


# ---- B: Duration type and group
from decimal import Decimal  # noqa: E402

PAIRS = [("2024-03-01", "2024-03-05"), ("2024-03-01", None), ("2024-03-10", "2024-03-11"), ("2024-12-25", "2024-01-01"), ("2024-01-01", "2024-01-01")]
DUR_CANDIDATE = ImportCandidate("inline", ["Start", "End"], [{"Start": a, "End": b} for a, b in PAIRS], {}, [])
DUR_TYPED = {"op": "transform_column_types", "columns": [["Start", "date"], ["End", "date"]]}
DUR_STEP = {"op": "add_custom_column", "name": "Span", "expression": "[End] - [Start]", "output_type": "duration"}


def _plain_spans():
    return [None if b is None else dt.date.fromisoformat(b) - dt.date.fromisoformat(a) for a, b in PAIRS]  # plain Python


def _dur_rows(extra=()):
    return apply_transformations(DUR_CANDIDATE, [DUR_TYPED, DUR_STEP, *extra]).rows


def test_subtracting_two_date_columns_gives_a_duration_column() -> None:
    from analytics_studio.power_query_m import infer_custom_column_output_type
    from analytics_studio.transformations import column_types_after_steps

    assert [r["Span"] for r in _dur_rows()] == _plain_spans()
    assert column_types_after_steps(["Start", "End"], [DUR_TYPED, DUR_STEP])["Span"] == "duration"
    assert infer_custom_column_output_type("[End] - [Start]", {"Start": "date", "End": "date"}) == "duration"
    # measured: #date(2024,3,1) - #date(2024,2,1) is a duration shown "29.00:00:00": tests/pq_audit1_answers.json key 348
    assert _measured("pq_audit1_answers.json", "348") == 'V:text:"V:DU29.00:00:00"'
    assert _plain_spans()[0] == dt.timedelta(days=4)
    from analytics_studio.power_query_values import cell_to_text
    assert [None if v is None else cell_to_text(v) for v in _plain_spans()] == ["4.00:00:00", None, "1.00:00:00", "-359.00:00:00", "00:00:00"]
    assert cell_to_text(dt.timedelta(days=29)) == "29.00:00:00"  # the engine's measured text form (key 348)
    assert cell_to_text(dt.timedelta(days=-2, hours=3)) == "-1.21:00:00"


def test_duration_step_m_text_round_trip_and_the_convert_type_step() -> None:
    script = steps_to_m_script([DUR_TYPED, DUR_STEP], "Source")
    assert 'each [End] - [Start], type duration)' in script
    assert parse_m_script(script, "Source")[-1] == DUR_STEP
    convert = {"op": "convert_type", "column": "Span", "type": "duration"}
    script2 = steps_to_m_script([DUR_TYPED, DUR_STEP, convert], "Source")
    assert '{"Span", type duration}' in script2 and parse_m_script(script2, "Source")[-1] == convert
    # a duration to Duration keeps its values; a duration to text is its M text form
    assert [r["Span"] for r in _dur_rows([convert])] == _plain_spans()
    texts = [r["Span"] for r in _dur_rows([{"op": "convert_type", "column": "Span", "type": "text"}])]
    assert texts[0] == "4.00:00:00" and texts[1] is None


def test_text_to_duration_uses_the_engine_conversion() -> None:
    cand = ImportCandidate("inline", ["T"], [{"T": "1.02:03:04"}, {"T": "00:00:30"}, {"T": None}], {}, [])
    rows = apply_transformations(cand, [{"op": "convert_type", "column": "T", "type": "duration"}]).rows
    assert [r["T"] for r in rows] == [dt.timedelta(days=1, hours=2, minutes=3, seconds=4), dt.timedelta(seconds=30), None]  # plain Python


def _py_days(d):
    return d.days if d >= dt.timedelta(0) else -((-d).days)  # M truncates toward zero: tests/pq_datetime_answers.json d1_56 (-2 d 3:04:05.5 -> -1)


def _py_split(d):
    sign = -1 if d < dt.timedelta(0) else 1
    total = abs(d)
    days = total.days
    secs = total.seconds
    return sign * days, sign * (secs // 3600), sign * ((secs % 3600) // 60), sign * (secs % 60 + total.microseconds / 1e6)


DURATION_CASES = [
    ("duration_days", lambda d: _py_split(d)[0], "whole_number"),
    ("duration_hours", lambda d: _py_split(d)[1], "whole_number"),
    ("duration_minutes", lambda d: _py_split(d)[2], "whole_number"),
    ("duration_seconds", lambda d: _py_split(d)[3], "decimal_number"),
    ("duration_total_days", lambda d: d / dt.timedelta(days=1), "decimal_number"),
    ("duration_total_hours", lambda d: d / dt.timedelta(hours=1), "decimal_number"),
    ("duration_total_seconds", lambda d: d.total_seconds(), "decimal_number"),
]
ODD = dt.timedelta(days=1, hours=2, minutes=3, seconds=4)


@pytest.mark.parametrize("key,fn,out_type", DURATION_CASES)
def test_duration_commands_as_new_column_and_in_place(key, fn, out_type) -> None:
    command = pcc.COMMANDS[key]
    spans = _plain_spans()
    want = [None if d is None else fn(d) for d in spans]
    step = {"op": "add_custom_column", "name": command.new_column_name, "expression": pcc.expression(key, "[Span]", []), "output_type": out_type}
    assert pcc.resolved_output_type(key, [], "duration") == out_type
    got = [r[command.new_column_name] for r in _dur_rows([step])]
    assert [None if v is None else float(v) for v in got] == [None if v is None else pytest.approx(float(v)) for v in want]
    in_place = _dur_rows([{"op": "transform_column_function", "column": "Span", "function": key, "args": []}])
    assert [None if r["Span"] is None else float(r["Span"]) for r in in_place] == [None if v is None else pytest.approx(float(v)) for v in want]
    script = steps_to_m_script([DUR_TYPED, DUR_STEP, step], "Source")
    assert parse_m_script(script, "Source")[-1] == step


def test_duration_commands_equal_the_measured_power_bi_answers() -> None:
    # key 353: Duration.Days(#date(2024,12,25) - #date(2024,1,1)) = 359 (plain Python on the same dates)
    assert _measured("pq_audit1_answers.json", "353") == 'V:text:"V:359"' and (dt.date(2024, 12, 25) - dt.date(2024, 1, 1)).days == 359
    day = dt.timedelta(days=1, hours=2, minutes=3, seconds=4)
    assert _measured("pq_datetime_answers.json", "d1_155") == 'V:text:"V:1"' and _py_split(day)[0] == 1  # Duration.Days(#duration(1,2,3,4))
    assert _measured("pq_datetime_answers.json", "d1_59") == 'V:text:"V:4"' and _py_split(day)[3] == 4  # Duration.Seconds(#duration(1,2,3,4))
    assert _measured("pq_datetime_answers.json", "d1_133") == 'V:text:"V:26.051111111111108"' and day / dt.timedelta(hours=1) == pytest.approx(26.051111111111108, rel=1e-15)
    neg = dt.timedelta(days=-2, hours=3, minutes=4, seconds=5.5)
    assert _measured("pq_datetime_answers.json", "d1_56") == 'V:text:"V:-1"' and _py_split(neg)[0] == -1  # Duration.Days(#duration(-2,3,4,5.5))
    assert _measured("pq_datetime_answers.json", "d1_247") == 'V:text:"V:-20"' and _py_split(neg)[1] == -20  # Duration.Hours(...)


def test_duration_commands_are_greyed_on_a_non_duration_column_with_a_reason() -> None:
    assert pcc.disabled_reason("duration_days", "date", column_name="Start") == "Days needs a duration column; column 'Start' is date."
    assert pcc.disabled_reason("duration_days", "duration") is None
    assert pcc.disabled_reason("date_start_of_week", "duration", column_name="Span") is not None


def test_a_duration_loads_into_the_model_as_a_number_of_days_and_survives_save_and_reopen() -> None:
    # Power BI loads a duration column as a double number of days (WIRE1, measured: tests/pq_wire_answers.json), so the model holds Decimal days
    import copy as _copy
    from unittest.mock import patch

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    from analytics_studio.controller import StudioController
    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    qapp = QApplication.instance() or QApplication(["ux8 clean"])
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        path = root / "dates.csv"
        path.write_text("Start,End\n" + "\n".join(f"{a},{b or ''}" for a, b in PAIRS) + "\n", encoding="utf-8")
        controller = StudioController(qapp, settings)

        def choose(dialog):
            dialog._accept_candidate("transform")
            return QDialog.DialogCode.Accepted

        def close_and_apply(dialog):
            assert dialog._add_step(dict(DUR_TYPED))
            assert dialog._add_step(dict(DUR_STEP))
            assert dialog._preview_candidate.rows[0]["Span"] == dt.timedelta(days=4)  # the preview shows the duration itself
            dialog._accept_candidate()
            return QDialog.DialogCode.Accepted

        with patch.object(FileImportPreviewDialog, "exec", new=choose), patch.object(TransformDataDialog, "exec", new=close_and_apply):
            assert controller._import_file_path(path)
        days = [None if d is None else Decimal(d.days) for d in _plain_spans()]
        assert [r["Span"] for r in controller._rows] == days
        assert controller._project["model"]["tables"][0]["column_types"]["Span"] == "decimal_number"
        saved = root / "dur.npa"
        assert controller._save_to(saved)
        before = _copy.deepcopy(controller._rows)
        reopened = StudioController(qapp, settings)
        assert reopened.open_project_path(saved)
        assert reopened._rows == before
        assert reopened._project["model"]["tables"][0]["column_types"]["Span"] == "decimal_number"
        assert "\"output_type\": \"duration\"" in json.dumps(reopened._project["data_sources"][0])  # the saved step keeps the duration type


def _dur_dialog(app) -> TransformDataDialog:
    dialog = TransformDataDialog(DUR_CANDIDATE)
    dialog.resize(1600, 760)
    dialog.show()
    app.processEvents()
    assert dialog._add_step(dict(DUR_TYPED))
    assert dialog._add_step(dict(DUR_STEP))
    return dialog


def test_duration_menus_in_the_editor_with_real_clicks(app) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = _dur_dialog(app)
    try:
        labels = [c.label for c in pcc.commands_in("duration", add_column=True)]
        assert labels == ["Days", "Hours", "Minutes", "Seconds", "Total Days", "Total Hours", "Total Seconds"]
        for name in ("powerQueryAddDurationButton", "powerQueryTransformDurationButton"):
            button = dialog.findChild(QToolButton, name)
            assert button is not None and [a.text() for a in button.menu().actions()] == labels
        # greyed on a date column, with the reason; on for the duration column
        dialog.preview.selectColumn(0)
        action, _ = _menu_action(dialog, "powerQueryAddDurationButton", "pqColumnCommand_add_duration_days")
        assert not action.isEnabled() and "needs a duration column" in action.toolTip()
        dialog.preview.selectColumn(2)
        action, button = _menu_action(dialog, "powerQueryAddDurationButton", "pqColumnCommand_add_duration_days")
        assert action.isEnabled()
        SHOTS.mkdir(parents=True, exist_ok=True)
        assert dialog._preview_candidate.headers[2] == "Span"  # OI-101: the picture is saved once the Duration column exists
        dialog.grab().save(str(SHOTS / "duration_column_preview.png"))  # the Span column (a duration) in the preview
        menu = button.menu()
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        app.processEvents()
        menu.grab().save(str(SHOTS / "add_duration_menu.png"))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        app.processEvents()
        assert dialog._preview_candidate.headers[-1] == "Days"
        want = [None if d is None else _py_split(d)[0] for d in _plain_spans()]
        assert [None if r["Days"] is None else int(r["Days"]) for r in dialog._preview_candidate.rows] == want
        dialog.preview.selectColumn(2)
        action, _ = _menu_action(dialog, "powerQueryTransformDurationButton", "pqColumnCommand_transform_duration_total_hours")
        action.trigger()
        app.processEvents()
        assert [None if r["Span"] is None else float(r["Span"]) for r in dialog._preview_candidate.rows] == [None if d is None else d.total_seconds() / 3600 for d in _plain_spans()]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Duration.TotalHours" in dialog.formula_bar.text()
        dialog.grab().save(str(SHOTS / "duration_total_hours_after.png"))
    finally:
        dialog.reject()


def test_change_type_to_duration_is_on_in_every_menu_and_runs_from_a_real_click(app) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    cand = ImportCandidate("inline", ["Code", "T"], [{"Code": "a", "T": "1.02:03:04"}, {"Code": "b", "T": "00:00:30"}, {"Code": "c", "T": None}], {}, [])
    dialog = TransformDataDialog(cand)
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    try:
        ribbon = [a for a in dialog.findChildren(__import__("PySide6.QtGui", fromlist=["QAction"]).QAction) if a.text() == "Duration"]
        assert ribbon and all(a.isEnabled() for a in ribbon)
        dialog.preview.selectColumn(1)
        menu = dialog._build_change_type_menu(1)
        action = next(a for a in menu.actions() if a.text() == "Duration")
        assert action.isEnabled()
        SHOTS.mkdir(parents=True, exist_ok=True)
        menu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        app.processEvents()
        menu.grab().save(str(SHOTS / "change_type_menu_duration.png"))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        app.processEvents()
        assert dialog._steps[-1]["op"] in {"convert_type", "transform_column_types"} and "duration" in str(dialog._steps[-1])
        assert [r["T"] for r in dialog._preview_candidate.rows] == [dt.timedelta(days=1, hours=2, minutes=3, seconds=4), dt.timedelta(seconds=30), None]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "type duration" in dialog.formula_bar.text()
        dialog.grab().save(str(SHOTS / "change_type_duration_after.png"))
    finally:
        dialog.reject()


# ---- C: Transform > JSON
JSON_TEXTS = ['{"a":[1,2,{"b":null}],"c":150,"d":"x"}', '[1,"two",true]', None, '{bad', '{"name":"Ann","city":"Oslo"}']
JSON_CANDIDATE = ImportCandidate("inline", ["Id", "J"], [{"Id": str(i), "J": t} for i, t in enumerate(JSON_TEXTS)], {}, [])
JSON_STEP = {"op": "transform_column_function", "column": "J", "function": "json_parse", "args": []}


def _plain_json(text):  # plain Python (json module) with exact numbers, the expected cell content
    from decimal import Decimal

    return None if text is None else json.loads(text, parse_float=Decimal, parse_int=Decimal)


def test_transform_json_gives_record_and_list_cells_like_the_measured_answers() -> None:
    from analytics_studio.power_query_values import NestedList, NestedRecord, nested_kind
    from analytics_studio.transformations import is_cell_error

    # measured: tests/pq_audit1_answers.json key 439 (Json.Document of a record with a list, a number and a text) and
    # tests/pq_fix5_answers.json FIX5b-06 (a list of numbers)
    assert _measured("pq_audit1_answers.json", "439") == 'V:text:"V:{\\"a\\":[1,2,{\\"b\\":null}],\\"c\\":150,\\"d\\":\\"\\\\u00e9\\"}"'
    rows = apply_transformations(JSON_CANDIDATE, [JSON_STEP]).rows
    cells = [r["J"] for r in rows]
    assert cells[0] == _plain_json(JSON_TEXTS[0]) and isinstance(cells[0], NestedRecord) and isinstance(cells[0]["a"], NestedList)
    assert cells[1] == _plain_json(JSON_TEXTS[1]) and nested_kind(cells[1]) == "List"
    assert cells[2] is None  # Json.Document(null) is null: the engine's own answer (tests/pq_small_fns, FIX25 "Null gives null")
    assert is_cell_error(cells[3]) and cells[3].message  # invalid JSON: the engine's error text sits in the cell
    assert cells[4] == _plain_json(JSON_TEXTS[4])
    assert [r["Id"] for r in rows] == [str(i) for i in range(5)]


def test_transform_json_m_text_round_trip_and_expand() -> None:
    script = steps_to_m_script([JSON_STEP], "Source")
    assert '{{"J", Json.Document, type any}}' in script
    assert parse_m_script(script, "Source")[-1] == JSON_STEP
    # the UX6.3 Expand applies to a JSON column of records
    cand = ImportCandidate("inline", ["J"], [{"J": '{"name":"Ann","city":"Oslo"}'}, {"J": '{"name":"Bo","city":"Rome"}'}], {}, [])
    expand = {"op": "expand_record_column", "column": "J", "fields": ["name", "city"], "new_names": ["J.name", "J.city"]}
    rows = apply_transformations(cand, [JSON_STEP, expand]).rows
    assert [(r["J.name"], r["J.city"]) for r in rows] == [("Ann", "Oslo"), ("Bo", "Rome")]  # plain Python
    assert pcc.disabled_reason("json_parse", "whole_number", column_name="Id") == "JSON needs a text column; column 'Id' is whole number."


def test_transform_json_in_the_editor_header_menu_with_a_real_click(app) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog = TransformDataDialog(JSON_CANDIDATE)
    dialog.resize(1320, 760)
    dialog.show()
    app.processEvents()
    try:
        dialog.preview.selectColumn(1)
        menu = dialog._build_header_context_menu(1)
        transform = next(a for a in menu.actions() if a.text() == "Transform").menu()
        action = next(a for a in transform.actions() if a.text() == "JSON")
        assert action.isEnabled()
        SHOTS.mkdir(parents=True, exist_ok=True)
        menu.popup(dialog.preview.mapToGlobal(dialog.preview.rect().center()))
        transform.popup(menu.mapToGlobal(menu.actionGeometry(next(a for a in menu.actions() if a.text() == "Transform")).topRight()))
        app.processEvents()
        transform.grab().save(str(SHOTS / "transform_json_menu.png"))
        QTest.mouseClick(transform, Qt.MouseButton.LeftButton, pos=transform.actionGeometry(action).center())
        app.processEvents()
        assert dialog._steps[-1] == JSON_STEP
        kinds = [type(r["J"]).__name__ for r in dialog._preview_candidate.rows]
        assert kinds[:2] == ["NestedRecord", "NestedList"]
        dialog.step_list.setCurrentRow(dialog.step_list.count() - 1)
        app.processEvents()
        assert "Json.Document" in dialog.formula_bar.text()
        dialog.grab().save(str(SHOTS / "transform_json_after.png"))
        # a number column has the item greyed with the reason
        dialog.preview.selectColumn(0)
        menu2 = dialog._build_header_context_menu(0)
        item = next(a for a in next(a for a in menu2.actions() if a.text() == "Transform").menu().actions() if a.text() == "JSON")
        assert item.isEnabled()  # Id is text here, so it is on; the greyed case is the unit test above
    finally:
        # OI-274: a popped-up menu keeps the mouse grab, and the next test's clicks go to it.
        while app.activePopupWidget() is not None:
            app.activePopupWidget().close()
        dialog.reject()
