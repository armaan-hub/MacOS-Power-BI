"""UX9.3: Power Query editor: Invoke Custom Function (B1), the Unpivot Other Columns arrow (B2), the second preview column (B3),
the wide Data view (B4) and the 800 px Number Column group (B5).

Expected values are plain Python on the synthetic rows below. Labels, the default column name and the step name of Invoke Custom
Function are NEEDS-PBI-CHECK (OPEN_ITEMS OI-124: NEEDS-PBI-CHECK, not measured)."""

from __future__ import annotations

import os
import tempfile
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import InvokeCustomFunctionDialog, TransformDataDialog
from analytics_studio.power_query_m import m_compatibility_issues, steps_to_m_script

SHOTS = Path(os.environ.get("UX9_SHOTS", str(Path(tempfile.gettempdir()) / "ux9_3_png")))
SHOTS.mkdir(parents=True, exist_ok=True)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux9 power query"])


def _spin(app, n=6):
    for _ in range(n):
        app.processEvents()


def _rows():
    return [
        {"Qty": Decimal(q), "Code": c, "Label": lab}
        for q, c, lab in [(1, "A", "x"), (2, "B", "y"), (3, "C", "z"), (4, "D", "w")]
    ]


def _candidate():
    return ImportCandidate("inline", ["Qty", "Code", "Label"], _rows(), {}, [],
                           column_types={"Qty": "whole_number", "Code": "text", "Label": "text"})


DOUBLE = {"name": "DoublePlusOne", "parameter": "x", "parameter_type": "decimal_number",
          "return_type": "decimal_number", "expression": "x * 2 + 1"}
SHOUT = {"name": "Shout", "parameter": "t", "parameter_type": "text", "return_type": "text",
         "expression": "Text.Upper(t) & \"!\""}


def _editor(app, functions=None):
    dialog = TransformDataDialog(_candidate(), query_functions=functions if functions is not None else [DOUBLE, SHOUT])
    dialog.resize(1300, 800)
    dialog.show()
    _spin(app)
    return dialog


def _drive_invoke(app, dialog, *, name=None, function=None, mode=None, column=None, value=None, shot=None):
    """Click the ribbon button; the modal dialog is filled and OK clicked from a timer, like a user would."""
    seen: dict = {}

    def fill() -> None:
        sub = next(w for w in app.topLevelWidgets() if isinstance(w, InvokeCustomFunctionDialog) and w.isVisible())
        if name is not None:
            sub.name_edit.setText(name)
        if function is not None:
            sub.function_combo.setCurrentIndex(sub.function_combo.findData(function))
        if mode is not None:
            sub.mode_combo.setCurrentIndex(sub.mode_combo.findData(mode))
        if column is not None:
            sub.column_combo.setCurrentIndex(sub.column_combo.findData(column))
        if value is not None:
            sub.value_edit.setText(value)
        _spin(app)
        seen["ok_enabled"] = sub.ok_button.isEnabled()
        seen["reason"] = sub.reason_label.text()
        if shot:
            sub.grab().save(str(SHOTS / shot))
        (sub.accept if sub.ok_button.isEnabled() else sub.reject)()

    QTimer.singleShot(200, fill)
    button = next(b for b in dialog.findChildren(QToolButton) if b.objectName() == "powerQueryInvokeCustomFunctionButton")
    button.click()
    _spin(app)
    return seen


def _real_types(dialog) -> dict:
    return dialog._query_states.get(dialog._active_query_id, {}).get("source_column_types", {})


def test_invoke_function_on_a_column_adds_the_results(app) -> None:
    dialog = _editor(app)
    # the function takes a decimal number: the column is typed decimal first (Change Type), as a user must
    dialog._add_step({"op": "convert_type", "column": "Qty", "type": "decimal_number"}, power_bi_name=True)
    _spin(app)
    seen = _drive_invoke(app, dialog, function="DoublePlusOne", column="Qty", shot="invoke_function_dialog.png")
    assert seen["ok_enabled"], seen["reason"]
    assert dialog._steps[-1]["op"] == "add_custom_column"
    assert dialog._steps[-1]["expression"] == "DoublePlusOne([Qty])"
    assert dialog._preview_candidate.headers[-1] == InvokeCustomFunctionDialog.DEFAULT_NAME
    got = [r[InvokeCustomFunctionDialog.DEFAULT_NAME] for r in dialog._preview_candidate.rows]
    assert got == [Decimal(q["Qty"] * 2 + 1) for q in _rows()]  # plain Python: 3, 5, 7, 9
    assert dialog.step_list.item(dialog.step_list.count() - 1).text() == "Added Custom"
    # the M text: no compatibility issue with the editor's real column types, and the formula bar shows the step's M
    assert m_compatibility_issues(dialog._steps, query_functions=dialog._query_functions, initial_column_types=_real_types(dialog)) == []
    m = steps_to_m_script(dialog._steps, "Q", query_functions=dialog._query_functions, initial_column_types=_real_types(dialog))
    assert 'Table.AddColumn' in m and 'each DoublePlusOne([Qty])' in m and f'"{InvokeCustomFunctionDialog.DEFAULT_NAME}"' in m
    bar = dialog.formula_bar.text()
    assert "unavailable" not in dialog.formula_bar.placeholderText() and dialog.formula_bar.isEnabled()
    assert "Table.AddColumn" in bar and "DoublePlusOne([Qty])" in bar
    from analytics_studio.local_table_dialogs import PowerQueryMEditorDialog

    advanced = PowerQueryMEditorDialog(
        dialog._source_candidate, dialog._steps, dialog._query_name, dialog,
        step_names=dialog._step_names_for(dialog._steps), source_column_types=_real_types(dialog),
        query_functions=dialog._query_functions,
    )
    try:
        text = advanced.editor.toPlainText()
    finally:
        advanced.reject()
    assert "Table.AddColumn" in text and "DoublePlusOne([Qty])" in text  # the Advanced Editor shows the step too
    dialog.grab().save(str(SHOTS / "invoke_function_applied.png"))
    dialog.reject()


def test_invoke_function_refuses_a_column_whose_type_does_not_fit_the_parameter(app) -> None:
    dialog = _editor(app)
    before = len(dialog._steps)
    # Qty is still a whole number here and the function takes a decimal number; Code is text
    seen = _drive_invoke(app, dialog, function="DoublePlusOne", column="Qty")
    assert not seen["ok_enabled"] and "Qty" in seen["reason"] and "decimal number" in seen["reason"]
    seen = _drive_invoke(app, dialog, function="DoublePlusOne", column="Code")
    assert not seen["ok_enabled"] and "text" in seen["reason"]
    assert len(dialog._steps) == before
    dialog.reject()


def test_invoke_function_text_function_and_typed_value(app) -> None:
    dialog = _editor(app)
    _drive_invoke(app, dialog, name="Loud", function="Shout", column="Code")
    assert [r["Loud"] for r in dialog._preview_candidate.rows] == [r["Code"].upper() + "!" for r in _rows()]
    _drive_invoke(app, dialog, name="Const", function="Shout", mode="value", value='ab"c')
    assert [r["Const"] for r in dialog._preview_candidate.rows] == ['AB"C!'] * 4
    assert m_compatibility_issues(dialog._steps, query_functions=dialog._query_functions, initial_column_types=_real_types(dialog)) == []
    assert "Shout(" in dialog.formula_bar.text() and "Table.AddColumn" in dialog.formula_bar.text()
    dialog.reject()


def test_invoke_function_refuses_a_used_name_and_missing_function(app) -> None:
    dialog = _editor(app)
    before = len(dialog._steps)
    seen = _drive_invoke(app, dialog, name="Qty", function="DoublePlusOne", column="Qty")
    assert not seen["ok_enabled"] and "already exists" in seen["reason"]
    assert len(dialog._steps) == before
    dialog.reject()
    empty = _editor(app, functions=[])
    seen = _drive_invoke(app, empty)
    assert not seen["ok_enabled"] and "Manage Functions" in seen["reason"]
    assert not empty._steps
    empty.reject()


def test_invoke_function_value_must_fit_the_parameter(app) -> None:
    dialog = _editor(app)
    seen = _drive_invoke(app, dialog, function="DoublePlusOne", mode="value", value="abc")
    assert not seen["ok_enabled"]
    seen = _drive_invoke(app, dialog, name="Five", function="DoublePlusOne", mode="value", value="5")
    assert seen["ok_enabled"]
    assert [r["Five"] for r in dialog._preview_candidate.rows] == [Decimal(11)] * 4
    dialog.reject()


# ---- B3: the key goes to the widget the driver names, also when its window is not the active one
def test_driver_key_reaches_the_preview_when_the_editor_is_not_active(app, monkeypatch) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QWidget

    from analytics_studio.drive import actions

    dialog = _editor(app)
    preview = dialog.preview
    dialog._add_step({"op": "convert_type", "column": "Qty", "type": "decimal_number"}, power_bi_name=True)
    _spin(app)
    first = preview.visualRect(preview.model().index(0, 0))
    QTest.mouseClick(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, first.center())
    _spin(app)
    assert preview.currentIndex().column() == 0
    other = QWidget()  # another window takes the activation, as the main window does after a ribbon menu closes
    other.show()
    other.activateWindow()
    other.setFocus()
    _spin(app, 12)
    sent = []
    monkeypatch.setattr(actions, "perform", lambda ctx, finish, inject, label, extra=None: (inject(), sent.append(label)))
    monkeypatch.setattr(actions.locators, "resolve", lambda text: SimpleNamespace(kind="widget", obj=preview, label=text))
    ctx = SimpleNamespace(quick_windows=lambda: [])
    actions.cmd_key(ctx, {"keys": "Right", "on": "name=powerQueryDataPreview"}, lambda *a, **k: None)
    _spin(app)
    assert sent == ["key"]
    assert preview.currentIndex().column() == 1  # the second column of the same row
    other.close()
    dialog.reject()


# ---- B4: the Data view with 16 columns always shows its horizontal scroll bar and the last column is reachable
def test_wide_data_view_shows_its_scroll_bar_and_the_last_column_after_a_scroll(tmp_path) -> None:
    import sys

    sys.path.insert(0, str(Path(__file__).parent))
    import test_ux8_bookmarks as bm
    from PySide6.QtCore import QSettings

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    headers = [f"Column number {i + 1}" for i in range(16)]
    csv = tmp_path / "wide.csv"
    csv.write_text(",".join(headers) + "\n" + ",".join(str(i * 7) for i in range(16)) + "\n", encoding="utf-8")
    controller = StudioController(bm.ux6._app(), QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv, parse_file(csv))
    win = bm._Win(controller)
    try:
        controller.setCurrentView("Data")
        win.settle(0.6)
        table = win.find("dataViewTable")
        bar = win.find("dataViewHorizontalScrollBar")
        assert table is not None and bar is not None
        page, content = float(table.property("width")), float(table.property("contentWidth"))
        assert content > page and content >= 16 * 120  # 16 columns of at least 120 px (plain arithmetic)
        assert bar.isVisible() and float(bar.property("height")) > 0
        shot = win.window.grabWindow()
        handle = win.point(bar, 0.3 * float(bar.property("size")), 0.5)  # a point inside the bar's handle at position 0
        assert (shot.pixel(handle.x(), handle.y()) & 0xFFFFFF) != 0xFFFFFF, "the scroll bar handle is not drawn before a scroll (always-on)"
        assert abs(float(bar.property("size")) - page / content) < 0.02
        out = Path(os.environ.get("UX9_SHOTS", str(SHOTS)))
        out.mkdir(parents=True, exist_ok=True)
        for palette in ("dark", "light"):  # one light theme since UX1.8: both pictures are the same
            assert win.window.grabWindow().save(str(out / f"data_view_16_columns_start_{palette}.png"))
        table.setProperty("contentX", content - page)
        win.settle(0.5)
        assert abs(float(table.property("contentX")) - (content - page)) < 1.0
        assert float(bar.property("position")) + float(bar.property("size")) > 0.98  # the last column is in view
        for palette in ("dark", "light"):
            assert win.window.grabWindow().save(str(out / f"data_view_16_columns_last_column_{palette}.png"))
    finally:  # a window left open here took the mouse moves of a later driver test in the same process
        win.close()


# ---- B5: at 800 px the Add Column > From Date and Number group is one folded button; it still opens its menu with every entry
FOLDED_NUMBER_ENTRIES = {  # the entries the same group shows as separate buttons at 1300 px (the ribbon at full width), written out here
    "Date", "Time", "Rounding", "Duration", "Standard", "Statistics", "Trigonometry", "Information", "Scientific",
}


def _add_column_tab(app, dialog):
    from PySide6.QtWidgets import QTabWidget

    tabs = next(t for t in dialog.findChildren(QTabWidget) if t.objectName() == "powerQueryRibbonTabs")
    for i in range(tabs.count()):
        if tabs.tabText(i) == "Add Column":
            tabs.setCurrentIndex(i)
    _spin(app, 10)
    return tabs.currentWidget()


def _open_dialog_at(app, width):
    dialog = TransformDataDialog(_candidate(), query_functions=[])
    dialog.resize(width, 700)
    dialog.show()
    _spin(app, 10)
    return dialog


def test_number_group_at_1300_px_has_the_entries_as_buttons(app) -> None:
    dialog = _open_dialog_at(app, 1300)
    page = _add_column_tab(app, dialog)
    shown = {b.text().replace("\n", " ") for b in page.findChildren(QToolButton) if b.isVisible()}
    assert FOLDED_NUMBER_ENTRIES <= shown
    dialog.reject()


@pytest.mark.parametrize("width", [800, 760])
def test_folded_number_group_opens_its_menu_with_every_entry_and_runs_a_command(app, width) -> None:
    dialog = _open_dialog_at(app, width)
    page = _add_column_tab(app, dialog)
    folded = [b for b in page.findChildren(QToolButton) if b.isVisible() and b.objectName() == "powerQueryRibbonCollapsedGroup"]
    assert folded, "at this width the number group is folded into one button"
    button = next(b for b in folded if "Number" in b.text() or "Number" in b.toolTip())
    dialog._add_step({"op": "convert_type", "column": "Qty", "type": "whole_number"}, power_bi_name=True)  # Information needs a number column
    _spin(app)
    page = _add_column_tab(app, dialog)
    button = next(b for b in page.findChildren(QToolButton) if b.isVisible() and b.objectName() == "powerQueryRibbonCollapsedGroup" and "Number" in b.text())
    preview = dialog.preview
    from PySide6.QtCore import QItemSelectionModel

    preview.clearSelection()
    preview.selectionModel().select(preview.model().index(0, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Columns)
    _spin(app)
    seen: dict = {}

    def inspect_open_menu() -> None:  # the click opens the popup with its own event loop: look at it from a timer, like a user's eyes
        menu = button.menu()
        seen["visible"] = menu is not None and menu.isVisible()
        seen["labels"] = {a.text() for a in menu.actions()}
        seen["subs"] = {a.text(): [x.text() for x in a.menu().actions()] for a in menu.actions() if a.menu() is not None}
        menu.grab().save(str(SHOTS / f"number_column_folded_menu_{width}px.png"))
        dialog.grab().save(str(SHOTS / f"number_column_folded_{width}px.png"))
        information = next(a for a in menu.actions() if a.text() == "Information")
        menu.setActiveAction(information)
        QTest.keyClick(menu, Qt.Key.Key_Right)  # opens the Information submenu (its items are enabled or greyed as it opens)
        _spin(app, 8)
        seen["sub_visible"] = information.menu().isVisible()
        total = next(a for a in information.menu().actions() if a.text() == "Is Even")
        seen["sum_enabled"] = total.isEnabled()
        total.trigger()  # a click on Information > Is Even
        menu.close()

    QTimer.singleShot(400, inspect_open_menu)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)  # opens the folded group's menu
    _spin(app, 10)
    assert seen["visible"], "the folded group opens its menu"
    assert FOLDED_NUMBER_ENTRIES <= seen["labels"], FOLDED_NUMBER_ENTRIES - seen["labels"]
    assert seen["subs"]["Statistics"][:3] == ["Sum", "Minimum", "Maximum"]
    assert seen["subs"]["Information"] == ["Is Even", "Is Odd", "Sign"]
    assert seen["subs"]["Rounding"][:3] == ["Round...", "Round Up", "Round Down"]
    assert seen["sub_visible"] and seen["sum_enabled"]
    # Add Column > Information > Is Even on the Qty column (1, 2, 3, 4): a new column holds False, True, False, True (plain Python)
    assert dialog._preview_candidate.headers[:3] == ["Qty", "Code", "Label"] and len(dialog._preview_candidate.headers) == 4
    assert [r[dialog._preview_candidate.headers[3]] for r in dialog._preview_candidate.rows] == [int(r["Qty"]) % 2 == 0 for r in _rows()]
    dialog.reject()
