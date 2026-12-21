"""UX9.3: Power Query editor: Invoke Custom Function (B1), the Unpivot Other Columns arrow (B2), the second preview column (B3),
the wide Data view (B4) and the 800 px Number Column group (B5).

Expected values are plain Python on the synthetic rows below. Labels, the default column name and the step name of Invoke Custom
Function are NEEDS-PBI-CHECK (OPEN_ITEMS OI-098)."""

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
from analytics_studio.power_query_m import steps_to_m_script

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


def test_invoke_function_on_a_column_adds_the_results(app) -> None:
    dialog = _editor(app)
    seen = _drive_invoke(app, dialog, function="DoublePlusOne", column="Qty", shot="invoke_function_dialog.png")
    assert seen["ok_enabled"]
    assert dialog._steps[-1]["op"] == "add_custom_column"
    assert dialog._steps[-1]["expression"] == "DoublePlusOne([Qty])"
    assert dialog._preview_candidate.headers[-1] == InvokeCustomFunctionDialog.DEFAULT_NAME
    got = [r[InvokeCustomFunctionDialog.DEFAULT_NAME] for r in dialog._preview_candidate.rows]
    assert got == [Decimal(q["Qty"] * 2 + 1) for q in _rows()]  # plain Python: 3, 5, 7, 9
    assert dialog.step_list.item(dialog.step_list.count() - 1).text() == "Added Custom"
    m = steps_to_m_script(dialog._steps, "Q", query_functions=dialog._query_functions)
    assert 'Table.AddColumn' in m and 'each DoublePlusOne([Qty])' in m and f'"{InvokeCustomFunctionDialog.DEFAULT_NAME}"' in m
    dialog.grab().save(str(SHOTS / "invoke_function_applied.png"))
    dialog.reject()


def test_invoke_function_text_function_and_typed_value(app) -> None:
    dialog = _editor(app)
    _drive_invoke(app, dialog, name="Loud", function="Shout", column="Code")
    assert [r["Loud"] for r in dialog._preview_candidate.rows] == [r["Code"].upper() + "!" for r in _rows()]
    _drive_invoke(app, dialog, name="Const", function="Shout", mode="value", value='ab"c')
    assert [r["Const"] for r in dialog._preview_candidate.rows] == ['AB"C!'] * 4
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
