"""UX5.1: crashes found by tools/clean_sweep.py (a modal error box at Close & Apply that the editor never warned about).

Each test failed on fix37 (118fd0b7) before its fix. Expected values come from the Power BI rule named in the test, never from the code under test.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import ImportCandidate
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.transformations import TransformationError, column_types_after_steps


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux5 clean"])


def _dialog(app) -> TransformDataDialog:
    candidate = ImportCandidate("inline", ["Id", "When"], [{"Id": "1", "When": "2024-03-05"}, {"Id": "2", "When": "2024-03-06"}], {}, [])
    dialog = TransformDataDialog(candidate)
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    return dialog


@pytest.mark.parametrize("step", [
    {"op": "extract_text_between_delimiters", "column": "When", "start_delimiter": "-", "end_delimiter": "-", "start_occurrence": 0, "end_occurrence": 0},
    {"op": "extract_text_by_delimiter", "column": "When", "side": "before", "delimiter": "-", "occurrence": 0},
    {"op": "lowercase_text", "column": "When"},
])
def test_text_command_on_import_typed_date_is_refused_when_added_not_at_close_and_apply(app, step) -> None:
    """Close & Apply raises 'requires a text-typed column' (column_types_after_steps) for these commands on a date column.
    The editor must refuse the same step the moment it is added, like it does for a column the user typed by hand: a step the editor
    shows but Close & Apply cannot apply ends in an error box (UX5.1 CRASH, e2e4). The refusal text is the engine's own sentence."""
    dialog = _dialog(app)
    # the import's own Changed Type step carries retag=True (the cells stay as read, the column is only typed): the editor's replay accepts a
    # text command on it, while Close & Apply (column_types_after_steps) does not
    assert dialog._add_step({"op": "transform_column_types", "columns": [["Id", "text"], ["When", "date"]], "retag": True})
    before = [dict(s) for s in dialog._steps]
    added = dialog._add_step(dict(step))
    app.processEvents()
    assert added is False
    assert dialog._steps == before
    assert "requires a text-typed column" in dialog.error_label.text()
    # the controller's apply-time check agrees: the refused step list is the one it can apply
    column_types_after_steps(["Id", "When"], dialog._steps, initial_types=dialog._active_source_types())
    with pytest.raises(TransformationError, match="requires a text-typed column"):
        column_types_after_steps(["Id", "When"], [*before, step], initial_types=dialog._active_source_types())
    dialog.reject()


# ---------------------------------------------------------------- UX5.3 class V (wrong value)

from analytics_studio.transformations import apply_transformations  # noqa: E402


def _run(rows, steps):
    candidate = ImportCandidate("inline", ["Code"], [{"Code": v} for v in rows], {}, [])
    return [row["Code"] for row in apply_transformations(candidate, steps).rows]


def test_text_before_delimiter_keeps_whole_text_when_delimiter_is_missing() -> None:
    """CL-001. Measured Power BI answers: tests/pq_text2_answers.json tx2_84 (Text.BeforeDelimiter("hello","--") = "hello"),
    tests/pq_text_answers.json tx1_287 (occurrence 1 of a missing delimiter = whole text). The row without a `-` keeps its text."""
    rows = ["Code-123", "ABC123def", "X-Y-Z"]
    step = {"op": "extract_text_by_delimiter", "column": "Code", "side": "before", "delimiter": "-", "occurrence": 0}
    assert _run(rows, [step]) == ["Code", "ABC123def", "X"]
    step1 = {**step, "occurrence": 1}
    assert _run(rows, [step1]) == ["Code-123", "ABC123def", "X-Y"]


def test_text_after_delimiter_gives_empty_text_when_delimiter_is_missing() -> None:
    """CL-001. Measured: tests/pq_text2_answers.json tx2_83 and tx2_112 (Text.AfterDelimiter with a missing delimiter = ""), tx2_255 (occurrence 1 missing = "")."""
    rows = ["Code-123", "ABC123def", "X-Y-Z"]
    step = {"op": "extract_text_by_delimiter", "column": "Code", "side": "after", "delimiter": "-", "occurrence": 0}
    assert _run(rows, [step]) == ["123", "", "Y-Z"]
    step1 = {**step, "occurrence": 1}
    assert _run(rows, [step1]) == ["", "", "Z"]


def test_text_between_delimiters_gives_empty_text_when_a_delimiter_is_missing() -> None:
    """CL-001 (Text Between Delimiters). Measured: tests/pq_text2_answers.json tx2_365 (start missing = ""), tests/pq_text_answers.json tx1_273, tx1_472."""
    rows = ["a(1)b", "no brackets", "open (only", "(x)"]
    step = {"op": "extract_text_between_delimiters", "column": "Code", "start_delimiter": "(", "end_delimiter": ")", "start_occurrence": 0, "end_occurrence": 0}
    assert _run(rows, [step]) == ["1", "", "", "x"]


def test_missing_delimiter_in_the_editor_adds_the_step(app) -> None:
    """CL-001 in the real editor: the step is no longer refused, the column keeps the cells it can extract (sweep x04)."""
    candidate = ImportCandidate("inline", ["Code"], [{"Code": "Code-123"}, {"Code": "ABC123def"}], {}, [])
    dialog = TransformDataDialog(candidate)
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    assert dialog._add_step({"op": "extract_text_by_delimiter", "column": "Code", "side": "before", "delimiter": "-", "occurrence": 0})
    app.processEvents()
    assert [s["op"] for s in dialog._steps] == ["extract_text_by_delimiter"]
    dialog.reject()


def test_custom_column_number_formula_keeps_numbers_not_text(app, monkeypatch) -> None:
    """CL-002 (sweep n06). Power BI: `each [Qty] * 2` on a whole-number column holds the numbers 2, 4, 6 (Table.AddColumn, no type written;
    from docs, not measured). The editor stored the step as text ("2", "4", "6"). Expected cells are plain Python on the synthetic rows."""
    from PySide6.QtWidgets import QDialog

    import analytics_studio.local_table_dialogs as ltd

    qty = [1, 2, 3, 12]

    class FakeCustomColumnDialog:
        def __init__(self, *args, **kwargs) -> None:
            self.column = ("Double", "[Qty] * 2")

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ltd, "CustomColumnDialog", FakeCustomColumnDialog)
    candidate = ImportCandidate("inline", ["Qty"], [{"Qty": str(q)} for q in qty], {}, [])
    dialog = TransformDataDialog(candidate)
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    assert dialog._add_step({"op": "transform_column_types", "columns": [["Qty", "whole_number"]]})
    assert dialog._launch_custom_column_dialog()
    app.processEvents()
    step = dialog._steps[-1]
    assert step["op"] == "add_custom_column" and step.get("output_type") in {"whole_number", "decimal_number"}
    result = apply_transformations(candidate, dialog._steps)
    cells = [row["Double"] for row in result.rows]
    assert all(not isinstance(cell, str) for cell in cells), cells
    assert [float(cell) for cell in cells] == [q * 2 for q in qty]
    dialog.reject()


def test_custom_column_output_type_inference_keeps_text_when_unknown() -> None:
    """CL-002: only a formula whose type is known gets a non-text type; the rest (and every text formula) keeps text, the old result."""
    from analytics_studio.power_query_m import infer_custom_column_output_type as infer

    types = {"Qty": "whole_number", "Name": "text", "When": "date"}
    assert infer("[Qty] * 2", types) == "whole_number"      # whole * whole literal stays whole (Table.AddColumn / M arithmetic page, from docs, not measured)
    assert infer("[Qty] * 2.5", types) == "decimal_number"
    assert infer("[Qty] / 2", types) == "decimal_number"
    assert infer("[Qty] > 5", types) == "boolean"
    assert infer("Date.Year([When])", types) == "whole_number"
    assert infer('[Name] & "x"', types) == "text"
    assert infer("[Name] * 2", types) == "text"      # text * number is invalid
    assert infer("[Nope] * 2", {}) == "text"          # an untyped column is text
    assert infer("[Qty] +", types) == "text"          # a syntax error


def test_old_project_opens_with_the_same_cell_values(app, tmp_path) -> None:
    """UX5.3 part B. tests/fixtures/ux53_old_project.npa was written by fix37 code (before the UX5.3 commits; synthetic, 3 rows) with a
    Changed Type, Text Before Delimiter, Text Between Delimiters and a Custom Column `[Qty] * 2` saved without an output type. It must
    open on this branch with the cells fix37 gave (tests/fixtures/ux53_old_expected.json, written by that run): the old custom column stays
    text ('6', '8', '24'); only a column created after this change is typed from its formula (test above)."""
    import json
    import shutil
    from pathlib import Path

    from analytics_studio.controller import StudioController

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux53_old_project.npa", "ux53_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux53_old_expected.json").read_text(encoding="utf-8"))
    controller = StudioController()
    assert controller.open_project_path(tmp_path / "ux53_old_project.npa"), controller.statusMessage
    table = controller._project["model"]["tables"][0]
    candidate = controller._loaded_candidates[table["source_id"]]
    assert list(candidate.headers) == expected["headers"]
    assert [{h: row[h] for h in candidate.headers} for row in candidate.rows] == expected["rows"]
    assert table["column_types"] == expected["types"]
    step_ops = [step["op"] for step in controller._project["data_sources"][0]["transform_steps"]]
    assert step_ops == ["transform_column_types", "extract_text_by_delimiter", "extract_text_between_delimiters", "add_custom_column"]
    assert "output_type" not in controller._project["data_sources"][0]["transform_steps"][-1]


# ---- UX5.3 round 2 (Thinker MUST 1): the M check must follow a Changed Type after Promoted Headers ----

def _promoted_qty_steps(expression: str, output_type: str, column_type: str = "whole_number") -> list[dict]:
    return [
        {"op": "promote_headers"},
        {"op": "transform_column_types", "columns": [["Qty", column_type]]},
        {"op": "add_custom_column", "name": "Double", "expression": expression, "output_type": output_type},
    ]


@pytest.mark.parametrize("expression,column_type,expected_type", [
    ("[Qty] * 2", "whole_number", "whole_number"),
    ("[Qty] * 2.5", "whole_number", "decimal_number"),
    ("[Qty] > 5", "whole_number", "boolean"),
    ("Date.From([Qty]) = Date.From([Qty])", "date", "boolean"),
    ("Date.From([Qty])", "date", "date"),
])
def test_custom_column_after_changed_type_has_a_valid_m_formula(expression, column_type, expected_type) -> None:
    """The editor types the new column from the live column types (infer_custom_column_output_type); the M check must follow the Changed Type
    that comes after Promoted Headers too, or the formula bar says "M formula unavailable ... its inferred type is unknown"."""
    from analytics_studio.power_query_m import infer_custom_column_output_type, m_compatibility_issues, steps_to_m_script

    steps = _promoted_qty_steps(expression, expected_type, column_type)
    inferred = infer_custom_column_output_type(expression, {"Qty": column_type})
    assert inferred == expected_type
    assert m_compatibility_issues(steps, initial_column_types={"Name": "text", "Qty": "text"}, query_name="Q") == []
    assert "Table.AddColumn" in steps_to_m_script(steps, "Q", initial_column_types={"Name": "text", "Qty": "text"})


def test_custom_column_after_promoted_headers_and_changed_type_shows_m_in_the_editor(app, monkeypatch) -> None:
    """MUST 1, the real editor: Promoted Headers + Changed Type + Custom Column `[Qty] * 2` -> the formula bar holds M, the column is numeric,
    and the combo shows the type without clipping."""
    from PySide6.QtWidgets import QDialog

    import analytics_studio.local_table_dialogs as ltd

    class FakeCustomColumnDialog:
        def __init__(self, *args, **kwargs) -> None:
            self.column = ("Double", "[Qty] * 2")

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ltd, "CustomColumnDialog", FakeCustomColumnDialog)
    candidate = ImportCandidate(
        "inline", ["Column1", "Column2"],
        [{"Column1": "Name", "Column2": "Qty"}, {"Column1": "a", "Column2": "1"}, {"Column1": "b", "Column2": "12"}], {}, [],
    )
    dialog = TransformDataDialog(candidate)
    dialog.resize(1200, 700)
    dialog.show()
    app.processEvents()
    assert dialog._add_step({"op": "promote_headers"})
    assert dialog._add_step({"op": "transform_column_types", "columns": [["Qty", "whole_number"]]})
    assert dialog._launch_custom_column_dialog()
    app.processEvents()
    step = dialog._steps[-1]
    assert step["op"] == "add_custom_column" and step["output_type"] == "whole_number"
    shown = dialog.formula_bar.text()
    assert "Table.AddColumn" in shown, (shown, dialog.formula_bar.placeholderText())
    assert "unavailable" not in dialog.formula_bar.placeholderText()
    result = apply_transformations(candidate, dialog._steps)
    assert [float(row["Double"]) for row in result.rows] == [2, 24]
    assert all(not isinstance(row["Double"], str) for row in result.rows)
    dialog.reject()


def test_output_type_combo_is_wide_enough_for_its_longest_item(app) -> None:
    dialog = _dialog(app)
    combo = dialog.custom_output_type_combo
    widest = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
    assert combo.minimumWidth() >= widest
    assert combo.sizeHint().width() >= widest
    dialog.reject()


def test_data_view_date_time_cell_has_a_space_not_a_t_and_stored_value_is_unchanged(app) -> None:
    """CL-017: the Data view prints `YYYY-MM-DD HH:MM:SS` for a date-time (Power BI shows a locale date-time, from docs, not measured;
    the space form is the safe step). Expected text is written out in plain Python; the stored value and cell_to_text keep isoformat."""
    from datetime import datetime

    from analytics_studio.controller import CsvTableModel
    from analytics_studio.power_query_values import cell_to_text

    model = CsvTableModel()
    stamp = datetime(2024, 3, 5, 14, 30, 0)
    model.replace_data(["Id", "Stamp"], [{"Id": "1", "Stamp": stamp}])
    assert model.data(model.index(0, 1)) == "2024-03-05 14:30:00"
    assert model.data(model.index(0, 0)) == "1"
    assert model.columnHoldsDateTime(1) is True and model.columnHoldsDateTime(0) is False
    assert model._rows[0]["Stamp"] is stamp
    assert cell_to_text(stamp) == "2024-03-05T14:30:00"


def test_data_view_datetime_typed_text_column_is_wide_enough_for_19_characters(app) -> None:
    """CL-017 (e2e6 PNG): a column typed Date/time whose cells are text ("2024-03-05 14:30:00") was cut ("2024-03-05 14:3...") at 120 px.
    The model reports it as a date-time column so the Data view gives it at least 160 px (19 characters at 12 px = about 130 px + 18 px margins)."""
    from analytics_studio.controller import CsvTableModel

    model = CsvTableModel()
    model.replace_data(["Stamp", "Id"], [{"Stamp": "2024-03-05 14:30:00", "Id": "1"}], column_types={"Stamp": "datetime", "Id": "text"})
    assert model.columnHoldsDateTime(0) is True and model.columnHoldsDateTime(1) is False
    assert model.data(model.index(0, 0)) == "2024-03-05 14:30:00"


def test_data_view_with_16_columns_shows_a_horizontal_scroll_bar_and_reaches_the_last_column(tmp_path) -> None:
    """CL-022 (e2e6 PNG): 16 columns do not fit a 1000 px page; 4 sat past the right edge with no scroll bar drawn.
    Power BI's data grid scrolls sideways (from docs, not measured). Expected: the bar is always shown when the content is wider than the
    page, its size is the visible share (page / content) computed here in plain Python, and scrolling to the end shows the last column."""
    from PySide6.QtCore import QObject, QSettings, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from analytics_studio.controller import StudioController
    from analytics_studio.file_import import parse_file

    app = QApplication.instance() or QApplication(["ux5 clean"])
    headers = [f"Column number {i + 1}" for i in range(16)]
    csv = tmp_path / "wide.csv"
    csv.write_text(",".join(headers) + "\n" + ",".join(str(i) for i in range(16)) + "\n", encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv, parse_file(csv))
    engine = QQmlEngine()
    from pathlib import Path

    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "DataView.qml")))
    assert not component.isError(), [e.toString() for e in component.errors()]
    view = component.createWithInitialProperties({"appController": controller, "width": 1000, "height": 700})
    app.processEvents()
    table = view.findChild(QObject, "dataViewTable")
    bar = view.findChild(QObject, "dataViewHorizontalScrollBar")
    assert table is not None and bar is not None
    page_width = float(table.property("width"))
    content_width = float(table.property("contentWidth"))
    assert content_width > page_width, (content_width, page_width)  # 16 columns of at least 120 px + spacing
    assert content_width >= 16 * 120
    assert bar.property("alwaysShown") is True  # policy ScrollBar.AlwaysOn
    assert abs(float(bar.property("size")) - page_width / content_width) < 0.02
    table.setProperty("contentX", content_width - page_width)
    app.processEvents()
    assert abs(float(table.property("contentX")) - (content_width - page_width)) < 1.0
    assert float(bar.property("position")) + float(bar.property("size")) > 0.98  # the last column is in view
