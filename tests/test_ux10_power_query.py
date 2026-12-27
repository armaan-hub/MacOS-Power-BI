"""UX10.4: Power Query editor: functions with several parameters (OI-126), the formula bar of date / function formulas (OI-101),
the column header click (OI-117) and the words of the Fixed decimal refusal (OI-048). Expected values are plain Python."""

from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import (
    InvokeCustomFunctionDialog, ManageQueryFunctionsDialog, QueryFunctionDefinitionDialog, TransformDataDialog,
)
from analytics_studio.power_query_m import parse_m_script, steps_to_m_script
from analytics_studio.query_functions import QueryFunctionError, normalize_query_function, query_function_to_m

SHOTS = Path(os.environ.get("UX10_SHOTS", str(Path(tempfile.gettempdir()) / "ux10_4_png")))
SHOTS.mkdir(parents=True, exist_ok=True)

JOIN = {"name": "Join", "parameters": [{"name": "a", "type": "text"}, {"name": "b", "type": "text"}],
        "return_type": "text", "expression": 'a & "-" & b'}
TIMES = {"name": "Times", "parameters": [{"name": "q", "type": "decimal_number"}, {"name": "p", "type": "decimal_number"}],
         "return_type": "decimal_number", "expression": "q * p"}
ROWS = [("A", "x", "2", "1.5"), ("B", "y", "3", "2.25"), ("C", "z", "4", "10")]
TYPES = {"Left": "text", "Right": "text", "Qty": "decimal_number", "Price": "decimal_number"}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux10 power query"])


def _spin(app, n=6):
    for _ in range(n):
        app.processEvents()


def _candidate():
    rows = [{"Left": a, "Right": b, "Qty": Decimal(q), "Price": Decimal(p)} for a, b, q, p in ROWS]
    return ImportCandidate("inline", list(TYPES), rows, {}, [], column_types=dict(TYPES))


def _editor(app, functions=None):
    dialog = TransformDataDialog(_candidate(), query_functions=[JOIN, TIMES] if functions is None else functions)
    dialog.resize(1300, 800)
    dialog.show()
    _spin(app)
    for column in ("Qty", "Price"):  # a user types the columns first (Change Type)
        dialog._add_step({"op": "convert_type", "column": column, "type": "decimal_number"}, power_bi_name=True)
    _spin(app)
    return dialog


def _shot(widget, name):
    """Dark and light are one picture since UX1.8: both names are saved."""
    image = widget.grab()
    for palette in ("dark", "light"):
        image.save(str(SHOTS / f"{name}_{palette}.png"))


def _in_modal(app, kind, act):
    def run() -> None:
        sub = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        try:
            act(sub)
        finally:
            if sub.isVisible():
                sub.reject()

    QTimer.singleShot(200, run)


def _invoke(app, dialog, function, picks, shot=None):
    """Click the ribbon button, choose a column or type a value per parameter, click OK."""
    seen: dict = {}

    def act(sub) -> None:
        sub.function_combo.setCurrentIndex(sub.function_combo.findData(function))
        for number, (mode, choice) in enumerate(picks):
            _label, _holder, mode_combo, column_combo, value_edit = sub.parameter_rows[number]
            mode_combo.setCurrentIndex(mode_combo.findData(mode))
            if mode == "column":
                column_combo.setCurrentIndex(column_combo.findData(choice))
            else:
                value_edit.clear()
                QTest.keyClicks(value_edit, choice)
        _spin(app)
        seen.update(ok=sub.ok_button.isEnabled(), reason=sub.reason_label.text(),
                    rows=sum(1 for row in sub.parameter_rows if row[0].isVisible()))
        if shot:
            _shot(sub, shot)
        if sub.ok_button.isEnabled():
            QTest.mouseClick(sub.ok_button, Qt.MouseButton.LeftButton)

    _in_modal(app, InvokeCustomFunctionDialog, act)
    next(b for b in dialog.findChildren(QToolButton) if b.objectName() == "powerQueryInvokeCustomFunctionButton").click()
    _spin(app)
    return seen


@pytest.mark.parametrize("function, picks, formula, expected", [
    ("Join", [("column", "Left"), ("column", "Right")], "Join([Left], [Right])", [f"{a}-{b}" for a, b, _q, _p in ROWS]),
    ("Times", [("column", "Qty"), ("column", "Price")], "Times([Qty], [Price])",
     [Decimal(q) * Decimal(p) for _a, _b, q, p in ROWS]),
    ("Times", [("column", "Qty"), ("value", "1.5")], "Times([Qty], 1.5)", [Decimal(q) * Decimal("1.5") for _a, _b, q, _p in ROWS]),
])
def test_invoke_function_with_two_parameters(app, function, picks, formula, expected) -> None:
    dialog = _editor(app)
    seen = _invoke(app, dialog, function, picks, shot=f"invoke_{function}_{picks[1][0]}")
    assert seen["ok"], seen["reason"]
    assert seen["rows"] == 2
    step = dialog._steps[-1]
    assert (step["op"], step["expression"]) == ("add_custom_column", formula)
    assert [row[step["name"]] for row in dialog._preview_candidate.rows] == expected
    m = steps_to_m_script(dialog._steps, "Q", query_functions=dialog._query_functions, initial_column_types=TYPES)
    assert formula in m and query_function_to_m(dialog._query_functions[0 if function == "Join" else 1]) in m
    steps = parse_m_script(m, "Q", query_functions=dialog._query_functions, initial_column_types=TYPES)
    assert steps == [{k: v for k, v in s.items() if k != "cells"} for s in dialog._steps]  # M has no word for the mark
    assert formula in dialog.formula_bar.text()
    dialog.hide()


def test_invoke_reason_names_the_parameter(app) -> None:
    dialog = _editor(app)
    seen = _invoke(app, dialog, "Times", [("column", "Qty"), ("column", "Right")])
    assert not seen["ok"] and seen["reason"].startswith("Column Right is text, but the parameter p takes decimal number.")
    assert [step["op"] for step in dialog._steps] == ["convert_type"] * 2
    dialog.hide()


def test_wrong_number_of_arguments_is_refused_in_words(app) -> None:
    dialog = _editor(app)
    for formula, words in [
        ("Join([Left])", "The function Join takes 2 arguments (a, b), but 1 was given."),
        ("Join([Left], [Right], [Left])", "The function Join takes 2 arguments (a, b), but 3 were given."),
        ("Join()", "The function Join takes 2 arguments (a, b), but 0 were given."),
    ]:
        said = dialog._validate_custom_column_draft("New", formula, None)  # what the Custom Column dialog shows
        assert words in str(said), said
    good = steps_to_m_script([*dialog._steps, {"op": "add_custom_column", "name": "New", "expression": "Join([Left], [Right])"}],
                             "Q", query_functions=[JOIN], initial_column_types=TYPES)
    with pytest.raises(Exception) as caught:  # the same call with one argument, typed into the Advanced Editor
        parse_m_script(good.replace("each Text.From(Join([Left], [Right]))", "each Join([Left])"), "Q",
                       query_functions=[JOIN], initial_column_types=TYPES)
    assert "takes 2 arguments (a, b), but 1 was given." in str(caught.value)
    dialog.hide()


def test_one_parameter_function_keeps_its_saved_shape() -> None:
    one = {"name": "Twice", "parameter": "x", "parameter_type": "decimal_number",
           "return_type": "decimal_number", "expression": "x * 2"}
    assert normalize_query_function(one) == one
    as_list = {k: v for k, v in one.items() if not k.startswith("parameter")}
    as_list["parameters"] = [{"name": "x", "type": "decimal_number"}]
    assert normalize_query_function(as_list) == one
    assert query_function_to_m(one) == "Twice = (x as nullable number) as nullable number => x * 2"
    base = {"name": "F", "return_type": "text", "expression": "a"}
    for parameters in ([], [{"name": f"p{i}", "type": "text"} for i in range(6)],
                       [{"name": "a", "type": "text"}, {"name": "A", "type": "text"}]):
        with pytest.raises(QueryFunctionError):
            normalize_query_function({**base, "parameters": parameters})


def test_define_a_two_parameter_function_in_the_dialog(app) -> None:
    seen: dict = {}

    def manage(sub) -> None:
        def define(form) -> None:
            QTest.keyClicks(form.name_edit, "Join")
            QTest.mouseClick(form.add_parameter_button, Qt.MouseButton.LeftButton)
            for row, name in zip(form.parameter_rows, ("a", "b")):
                row[1].clear()
                QTest.keyClicks(row[1], name)
            form.expression_edit.setPlainText('a & "-" & b')
            _spin(app)
            _shot(form, "define_two_parameters")
            form._accept_function()
            seen["error"] = form.error_label.text()

        _in_modal(app, QueryFunctionDefinitionDialog, define)
        sub.new_button.click()
        seen["signature"] = sub.table.item(0, 1).text()
        sub._accept_functions()
        seen["functions"] = sub.functions

    dialog = ManageQueryFunctionsDialog([], set())
    _in_modal(app, ManageQueryFunctionsDialog, manage)
    dialog.exec()
    assert seen["error"] == ""
    assert seen["signature"] == "(a as Text, b as Text)"
    assert seen["functions"] == [JOIN]


def test_old_fix37_project_with_a_one_parameter_function_opens_unchanged() -> None:
    """The fixture was written by fix37 code (save_project); it opens with the same function, steps and values."""
    from analytics_studio.project import load_project
    from analytics_studio.query_parameters import parameter_values
    from analytics_studio.transformations import apply_transformations

    project, recovered = load_project(Path(__file__).resolve().parent / "fixtures" / "ux104_old_function_project.npa")
    assert not recovered
    assert project["query_functions"] == [{"name": "Twice", "parameter": "x", "parameter_type": "decimal_number",
                                           "return_type": "decimal_number", "expression": "x * 2"}]
    source = project["data_sources"][0]
    assert [step["op"] for step in source["transform_steps"]] == ["convert_type", "add_custom_column"]
    assert source["transform_steps"][1]["expression"] == "Twice([Amount])"
    candidate = ImportCandidate("inline", source["headers"], source["rows"], {}, [])
    result = apply_transformations(candidate, source["transform_steps"],
                                   parameters=parameter_values([], project["query_functions"]))
    assert [Decimal(str(row["Double"])) for row in result.rows] == [Decimal("3"), Decimal("8")]


DATE_FORMULAS = [
    ("[D] - #date(2024,3,1)", "duration", lambda d: d - date(2024, 3, 1)),
    ("Date.AddDays([D], 3)", "date", lambda d: d + timedelta(days=3)),
    ("Duration.Days([D] - #date(2024,3,1))", "whole_number", lambda d: (d - date(2024, 3, 1)).days),
]


@pytest.mark.parametrize("formula, output_type, python", DATE_FORMULAS)
def test_formula_bar_shows_date_and_function_formulas(app, formula, output_type, python) -> None:
    """OI-101: the formula bar shows the step's M, and that text reads back to the same step."""
    days = [date(2024, 3, d) for d in (5, 9, 16)]
    candidate = ImportCandidate("inline", ["D"], [{"D": d.isoformat()} for d in days], {}, [], column_types={"D": "text"})
    dialog = TransformDataDialog(candidate)
    dialog.resize(1300, 800)
    dialog.show()
    dialog._add_step({"op": "convert_type", "column": "D", "type": "date"}, power_bi_name=True)
    dialog._add_step({"op": "add_custom_column", "name": "N", "expression": formula, "output_type": output_type}, power_bi_name=True)
    _spin(app)
    got = [row["N"] for row in dialog._preview_candidate.rows]
    bar = dialog.formula_bar.text()
    assert dialog.formula_bar.isEnabled() and formula in bar and "Table.AddColumn" in bar, dialog.formula_bar.placeholderText()
    types = dialog._query_states.get(dialog._active_query_id, {}).get("source_column_types", {})
    m = steps_to_m_script(dialog._steps, "Q", initial_column_types=types)
    assert parse_m_script(m, "Q", initial_column_types=types) == dialog._steps
    expected = [python(d) for d in days]  # plain Python on the synthetic dates
    if output_type == "whole_number":
        assert [Decimal(str(value)) for value in got] == [Decimal(value) for value in expected]
    elif output_type == "date":
        assert [str(value)[:10] for value in got] == [value.isoformat() for value in expected]
    else:
        assert got == expected
    # a formula that gives another type is still refused
    wrong = m.replace("type duration", "type logical").replace("type date", "type logical").replace("Int64.Type", "type logical")
    with pytest.raises(Exception):
        parse_m_script(wrong, "Q", initial_column_types=types, script_fallback="never")
    _shot(dialog, f"formula_bar_{output_type}")
    dialog.hide()


def _header_point(header, section):
    """The middle of a column's name area."""
    return QPoint(header.sectionViewportPosition(section) + header.sectionSize(section) // 2, 13)


def _selected(dialog):
    return sorted({index.column() for index in dialog.preview.selectionModel().selectedIndexes()})


def test_header_name_click_selects_and_only_the_arrow_opens_the_popup(app) -> None:
    """OI-117: two header clicks in a row both select; no popup until the arrow."""
    from PySide6.QtWidgets import QMenu

    dialog = _editor(app)
    header = dialog.preview_header
    opened: list = []
    for section in (1, 0):
        QTimer.singleShot(150, lambda: opened.append(app.activePopupWidget()) or (opened[-1] and opened[-1].close()))
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=_header_point(header, section))
        QTest.qWait(200)
        assert _selected(dialog) == [section]
    assert opened == [None, None]
    _shot(dialog, "header_selected")

    seen: dict = {}

    def click_other_header() -> None:
        menu = app.activePopupWidget()
        seen["menu"] = isinstance(menu, QMenu) and menu.objectName()
        _shot(menu, "header_popup")
        target = header.viewport().mapToGlobal(_header_point(header, 1))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.mapFromGlobal(target))
        seen["closed"] = not menu.isVisible()
        if menu.isVisible():
            menu.close()

    QTimer.singleShot(200, click_other_header)
    button = next(b for b in header._filter_buttons if b.property("logicalIndex") == 0 and b.isVisible())
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    _spin(app)
    assert seen == {"menu": "powerQueryColumnMenu", "closed": True}
    assert _selected(dialog) == [1]
    dialog.hide()


@pytest.mark.parametrize("m_type, label", [("Currency.Type", "Fixed decimal number"), ("Percentage.Type", "Percentage")])
def test_using_locale_refusal_is_in_the_users_words(m_type, label) -> None:
    script = f'let Source = Q, Typed = Table.TransformColumnTypes(Source, {{{{"Qty", {m_type}}}}}, "de-DE") in Typed'
    with pytest.raises(Exception) as caught:
        parse_m_script(script.replace("Source = Q", 'Source = #"Q"'), "Q")
    said = str(caught.value)
    assert f"Using Locale to {label} is not available yet" in said and ".Type" not in said
