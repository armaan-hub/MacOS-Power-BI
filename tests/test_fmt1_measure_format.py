"""FMT1a: a saved measure can carry a number format (display only).

Invented data only. A format changes the text a card, table, matrix, measure list, preview or status shows.
It never changes DAX results, chart values, sorting, cross-filters or exports.
"""

from __future__ import annotations

import json
import os
import time
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPointF, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from analytics_studio import dax_dates, dax_format
from analytics_studio.controller import StudioController, _format_report_number
from analytics_studio.file_import import parse_file
from analytics_studio.measures import MeasureError, normalize_measure, validate_measures
from analytics_studio.project import (
    FORMAT_VERSION,
    MAX_FORMAT_VERSION,
    ProjectFileError,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
    validate_project,
)

TOTAL_FORMAT = "#,0.00"
MEASURE = "__dax_measure__:Total"
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["fmt1 measure format tests"])


def _controller(app: QApplication, tmp_path: Path) -> StudioController:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("Category,Amount,Month\nA,10,Jan\nB,25,Feb\nA,12,Feb\n", encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    assert controller.create_measure("Total", "SUM([Amount])")
    return controller


def _measures(controller: StudioController) -> list[dict]:
    return controller._project["model"]["measures"]


def _without_text(series: list[dict]) -> list[dict]:
    """FMT2: a chart series with the "text" keys (point and segment) removed, every other key and order kept."""
    clean = []
    for item in series:
        point = {key: value for key, value in item.items() if key != "text"}
        if "segments" in point:
            point["segments"] = [{k: v for k, v in s.items() if k != "text"} for s in point["segments"]]
        clean.append(point)
    return clean


# ----------------------------------------------------------------- the pattern and the field

@pytest.mark.parametrize("text", [
    "0", "#,0", "0.0", "0.00", "#,0.00", "0%", "#,0%", "0.00%", "#,0.00%",
    "0.000000000000000", "#,0.000000000000000%",
])
def test_patterns_the_app_builds_are_accepted(text: str) -> None:
    assert dax_format.is_measure_format(text)


@pytest.mark.parametrize("text", [
    "", "#0", "0.", "0.0000000000000000", "0.00E+00", "$#,0", "#,0.00%%", " 0", "0,0",
    "#,0.0 %", "General Number", "@", "0.00;0.00", None, 5, True,
])
def test_other_patterns_are_refused(text: object) -> None:
    assert not dax_format.is_measure_format(text)


def test_normalize_keeps_a_format_and_drops_an_empty_one() -> None:
    kept = normalize_measure("Share", "1", format_string="#,0.00%")
    assert kept["format_string"] == "#,0.00%"
    assert "format_string" not in normalize_measure("Share", "1", format_string="")
    assert "format_string" not in normalize_measure("Share", "1")
    with pytest.raises(MeasureError):
        normalize_measure("Share", "1", format_string="0.0.0")


def test_validate_measures_accepts_the_field_and_refuses_a_bad_pattern() -> None:
    saved = validate_measures([{"name": "Total", "expression": "SUM([Amount])", "format_string": "0.00"}])
    assert saved[0]["format_string"] == "0.00"
    with pytest.raises(MeasureError):
        validate_measures([{"name": "Total", "expression": "1", "format_string": "0.0000000000000000"}])


# ----------------------------------------------------------------- the one display helper

def test_general_output_is_unchanged() -> None:
    assert _format_report_number(Decimal("1234.5")) == "1,234.50"
    assert _format_report_number(Decimal("10")) == "10"
    assert _format_report_number(Decimal("0.5")) == "0.50"
    assert _format_report_number(Decimal("-1234567")) == "-1,234,567"
    assert _format_report_number(Decimal("NaN")) == "NaN"
    assert _format_report_number(Decimal("Infinity")) == "Infinity"
    assert _format_report_number(Decimal("-Infinity")) == "-Infinity"
    assert _format_report_number(True) == "True"
    assert _format_report_number("abc") == "abc"


def test_formatted_numbers_round_like_dax_format() -> None:
    assert _format_report_number(Decimal("201") / Decimal("200"), "0.00") == "1.01"
    # A Double read at 15 significant digits first: 2.4999999999999999 is 2.5 there, so it rounds up to 3.
    assert _format_report_number(Decimal("2.4999999999999999"), "0") == "3"
    assert _format_report_number(Decimal("-2.5"), "0") == "-3"
    assert _format_report_number(Decimal("0.125"), "0.00%") == "12.50%"
    assert _format_report_number(Decimal("1234567.891"), "#,0") == "1,234,568"


def test_an_int64_keeps_every_digit() -> None:
    assert _format_report_number(Decimal("9223372036854775806"), "#,0") == "9,223,372,036,854,775,806"


def test_dates_keep_their_date_text_under_a_format() -> None:
    day = dax_dates.DaxDateTime(Decimal(46000))
    assert _format_report_number(day, "#,0") == dax_dates.date_text(day)
    assert _format_report_number(day, "0.00") == _format_report_number(day)


def test_non_finite_values_keep_their_text_under_a_format() -> None:
    assert _format_report_number(Decimal("NaN"), "0.00") == "NaN"
    assert _format_report_number(Decimal("-Infinity"), "0.00") == "-Infinity"
    assert _format_report_number(True, "0.00") == "True"
    assert _format_report_number("abc", "0.00") == "abc"


# ----------------------------------------------------------------- the project file

def test_a_file_without_formats_is_written_as_95_and_one_with_a_format_as_96(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    path = tmp_path / "plain.aproj"
    save_project(path, controller._project)
    assert json.loads(path.read_text(encoding="utf-8"))["format_version"] == 95

    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    formatted = tmp_path / "formatted.aproj"
    save_project(formatted, controller._project)
    saved = json.loads(formatted.read_text(encoding="utf-8"))
    assert saved["format_version"] == 96
    assert saved["model"]["measures"][0]["format_string"] == TOTAL_FORMAT

    assert controller.setMeasureFormat("Total", "")
    cleared = tmp_path / "cleared.aproj"
    save_project(cleared, controller._project)
    assert json.loads(cleared.read_text(encoding="utf-8"))["format_version"] == 95


def test_reopen_refresh_rename_and_edit_keep_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    path = tmp_path / "kept.aproj"
    save_project(path, controller._project)

    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["model"]["measures"][0]["format_string"] == TOTAL_FORMAT

    assert controller.update_measure("Total", "Grand total", "SUM([Amount])")
    assert controller._measure_format("Grand total") == TOTAL_FORMAT
    assert controller.update_measure("Grand total", "Grand total", "SUM([Amount]) + 0")
    assert controller._measure_format("Grand total") == TOTAL_FORMAT


def test_a_95_file_opens_and_a_format_in_a_95_file_is_refused() -> None:
    document = new_project("plain")
    document["model"]["measures"] = [{"name": "Total", "expression": "SUM([Amount])"}]
    document["format_version"] = 95
    assert validate_project(document)["model"]["measures"][0] == {"name": "Total", "expression": "SUM([Amount])"}

    formatted = deepcopy(document)
    formatted["model"]["measures"][0]["format_string"] = "0.00"
    with pytest.raises(ProjectFileError):
        validate_project(formatted)


def test_a_96_file_loads_and_a_97_file_is_too_new() -> None:
    document = new_project("formatted")
    document["model"]["measures"] = [{"name": "Total", "expression": "SUM([Amount])", "format_string": "0.00"}]
    document["format_version"] = 96
    assert validate_project(document)["model"]["measures"][0]["format_string"] == "0.00"

    document["format_version"] = 102  # UX22.A3: 101 is now the newest version this build reads
    with pytest.raises(UnsupportedProjectVersion):
        validate_project(document)


# ----------------------------------------------------------------- the setter

def test_setter_saves_clears_and_refuses_without_changing_anything(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    before = deepcopy(controller._project)
    assert controller.setMeasureFormat("Nope", "0") is False
    assert "no longer exists" in controller.statusMessage
    assert controller._project == before

    assert controller.setMeasureFormat("Total", "0.0.0") is False
    assert "format" in controller.statusMessage
    assert controller._project == before

    controller._dirty = False
    assert controller.setMeasureFormat("Total", "#,0.00%") is True
    assert controller._measure_format("Total") == "#,0.00%"
    assert controller._dirty is True

    assert controller.setMeasureFormat("total", "") is True
    assert controller._measure_format("Total") is None
    assert "format_string" not in _measures(controller)[0]


# ----------------------------------------------------------------- the surfaces

def test_card_table_matrix_list_and_preview_follow_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("card", "Total card", 14, 14, 120, 80)
    controller.add_field_to_well("Fields", MEASURE)
    controller.add_visual("card", "Total KPI", 150, 14, 120, 80)
    controller.add_visual("table", "Total table", 14, 120, 300, 200)
    controller.add_field_to_well("Fields", "Category")
    controller.add_field_to_well("Fields", MEASURE)
    controller.add_visual("matrix", "Total matrix", 340, 120, 300, 200)
    controller.add_field_to_well("Rows", "Category")
    controller.add_field_to_well("Columns", "Month")
    controller.add_field_to_well("Values", MEASURE)
    assert controller.visualCardData("Total card")["value"] == "47"
    assert controller.visualCardData("Total KPI")["value"] == "47"

    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.visualCardData("Total card")["value"] == "47.00"
    assert controller.visualCardData("Total KPI")["value"] == "47.00"
    assert controller.modelMeasures[0]["value"] == "47.00"
    table_values = [row["values"] for row in controller.visualTableData("Total table")["rows"]]
    assert sorted(table_values) == [["A", "22.00"], ["B", "25.00"]]
    matrix_values = [row["values"] for row in controller.visualMatrixData("Total matrix")["rows"]]
    assert controller.visualMatrixData("Total matrix")["columns"] == ["Category", "Feb", "Jan"]
    assert any("12.00" in row and "10.00" in row for row in matrix_values)

    assert controller._preview_measure_expression("Total", "SUM([Amount])", editing_name="Total") == "47.00"
    assert controller._preview_measure_expression("Fresh", "SUM([Amount])") == "47"


def test_status_after_an_edit_shows_the_formatted_value(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    assert controller.update_measure("Total", "Total", "SUM([Amount])")
    assert controller.statusMessage == "Updated measure Total = 47.00"


def test_async_report_refresh_applies_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    controller._refresh_report_async()
    deadline = time.monotonic() + 20.0
    while controller._measure_values.get("Total") != "47.00" and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert controller._measure_values.get("Total") == "47.00"


def test_large_store_answers_take_the_format(app: QApplication) -> None:
    controller = StudioController(app, QSettings(os.devnull, QSettings.Format.IniFormat))
    answer = SimpleNamespace(value=Decimal("47"))
    assert controller._store_answer_display(answer, TOTAL_FORMAT) == "47.00"
    assert controller._store_answer_display(answer, None) == "47"
    assert controller._store_answer_display(SimpleNamespace(value=None), TOTAL_FORMAT) == "—"


# ----------------------------------------------------------------- what must not change

def test_raw_values_charts_and_exports_do_not_change(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("bar", "Total bars", 14, 14, 300, 200)
    controller.add_field_to_well("X-axis", "Category")
    controller.add_field_to_well("Y-axis", MEASURE)
    series_before = controller.visualSeries("Total bars")
    rows_by_table, measure_context, filter_ids = controller._report_filter_context()
    raw_before = controller._measure_value_for_visual_group(
        "Total", measure_context, filter_ids, {}, controller._active_model_table_id()
    )

    export_before = tmp_path / "before.csv"
    export_after = tmp_path / "after.csv"
    assert controller.export_data_path(export_before)
    assert controller.setMeasureFormat("Total", "0")
    assert controller.export_data_path(export_after)

    # FMT2: a formatted measure adds only "text" keys; every other key and the order stay the same.
    series_after = controller.visualSeries("Total bars")
    assert _without_text(series_after) == series_before
    assert [list(item) for item in _without_text(series_after)] == [list(item) for item in series_before]
    assert all(item.get("text") for item in series_after)
    raw_after = controller._measure_value_for_visual_group(
        "Total", measure_context, filter_ids, {}, controller._active_model_table_id()
    )
    assert raw_after == raw_before and isinstance(raw_after, Decimal)
    assert export_before.read_bytes() == export_after.read_bytes()


def test_the_version_constants_are_95_written_and_96_read() -> None:
    assert FORMAT_VERSION == 95
    assert MAX_FORMAT_VERSION == 101  # UX22.A3


# ----------------------------------------------------------------- older build, table rename, page duplicate, store

def test_an_older_build_limit_95_opens_a_plain_project_and_refuses_a_formatted_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import analytics_studio.project as project_module

    monkeypatch.setattr(project_module, "FORMAT_VERSION", 95)
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 95)
    plain = new_project("plain")
    plain["model"]["measures"] = [{"name": "Total", "expression": "SUM([Amount])"}]
    plain_path = tmp_path / "plain.aproj"
    save_project(plain_path, plain)
    loaded, recovered = load_project(plain_path)
    assert recovered is False
    assert loaded["format_version"] == 95

    formatted = deepcopy(plain)
    formatted["format_version"] = 96
    formatted["model"]["measures"][0]["format_string"] = "0.00"
    formatted_path = tmp_path / "formatted.aproj"
    formatted_path.write_text(json.dumps(formatted), encoding="utf-8")
    with pytest.raises(UnsupportedProjectVersion):
        load_project(formatted_path)


def test_a_table_rename_keeps_the_measure_format() -> None:
    from analytics_studio.controller import _rename_table_references_in_project

    project = new_project("rename")
    project["model"]["measures"] = [
        {"name": "Total", "expression": "SUM(Sales[Amount])", "format_string": "#,0.00"},
    ]
    _rename_table_references_in_project(project, "Sales", "Orders")
    measure = project["model"]["measures"][0]
    assert measure["expression"] == "SUM('Orders'[Amount])"
    assert measure["format_string"] == "#,0.00"


def test_a_duplicated_page_still_shows_the_format(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    controller.add_visual("card", "Total card", 14, 14, 120, 80)
    controller.add_field_to_well("Fields", MEASURE)
    assert controller.setMeasureFormat("Total", TOTAL_FORMAT)
    source_page_id = controller._active_page_id
    controller.duplicate_page(source_page_id)
    assert controller._active_page_id != source_page_id
    assert controller.visualCardData("Total card")["value"] == "47.00"


def _store_and_memory_texts(app: QApplication, tmp_path: Path) -> tuple[dict[str, str], dict[str, str], str]:
    """The same two measures and formats on a large-table store and in memory: their shown texts."""
    from tests.test_controller_dax_route_app import _small_rows, make_store_controller

    names = {"Qty Sum": ("SUM(t[qty])", "#,0.00"), "Avg Qty": ("DIVIDE(SUM(t[qty]),7)", "0.000")}
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    store, _ = make_store_controller(store_dir, _small_rows())
    try:
        for name, (expression, fmt) in names.items():
            assert store.create_measure(name, expression)
            assert store.setMeasureFormat(name, fmt)
        store_texts = {name: store._measure_values[name] for name in names}
        listed = {item["name"]: item["value"] for item in store.modelMeasures}
        assert listed == store_texts
        preview = store._preview_measure_expression("Qty Sum", names["Qty Sum"][0], editing_name="Qty Sum")
    finally:
        store._close_project_store()

    memory_dir = tmp_path / "memory"
    memory_dir.mkdir()
    csv_path = memory_dir / "t.csv"
    csv_path.write_text(
        "id,region,product,qty,amt,neg,pay,paid\n"
        + "\n".join(f"{i},East,P01,{i % 7},{i}.50,-1.00,2024-01-01,TRUE" for i in range(1, 801)) + "\n",
        encoding="utf-8",
    )
    twin = StudioController(app, QSettings(str(memory_dir / "settings.ini"), QSettings.Format.IniFormat))
    assert twin._commit_import(csv_path, parse_file(csv_path))
    for name, (expression, fmt) in names.items():
        assert twin.create_measure(name, expression)
        assert twin.setMeasureFormat(name, fmt)
    memory_texts = {name: twin._measure_values[name] for name in names}
    assert preview == store_texts["Qty Sum"]
    return store_texts, memory_texts, preview


def test_store_and_in_memory_measures_with_the_same_format_show_the_same_text(
    app: QApplication, tmp_path: Path
) -> None:
    store_texts, memory_texts, _ = _store_and_memory_texts(app, tmp_path)
    assert store_texts == memory_texts, (store_texts, memory_texts)


# ----------------------------------------------------------------- the ribbon's Format controls (real QML, offscreen)


def _pump(app: QApplication) -> None:
    for _ in range(4):
        app.processEvents()
        QTest.qWait(10)


def _child(window: QObject, name: str) -> QObject:
    item = window.findChild(QObject, name)
    if item is None:
        found: list[QObject] = []

        def walk(parent: QObject) -> None:
            for candidate in parent.childItems():
                if candidate.objectName() == name:
                    found.append(candidate)
                walk(candidate)

        walk(window.contentItem())
        item = next((m for m in found if m.isVisible()), found[0] if found else None)
    assert item is not None, name
    return item


@pytest.fixture
def ribbon(app: QApplication, tmp_path: Path):
    controller = _controller(app, tmp_path)
    QQuickStyle.setStyle("Basic")
    engine = QQmlEngine()
    component = QQmlComponent(engine)
    component.loadUrl(QUrl.fromLocalFile(str(QML)))
    window = component.createWithInitialProperties({"studioController": controller})
    assert window is not None, "\n".join(e.toString() for e in component.errors())
    window.resize(1500, 900)
    window.show()
    window.requestActivate()
    QTest.qWaitForWindowExposed(window)
    controller.setCurrentView("Data")
    _pump(app)
    yield SimpleNamespace(controller=controller, window=window, app=app)
    controller._dirty = False
    controller.formulaBar.cancel()
    window.close()
    window.deleteLater()
    component.deleteLater()
    engine.deleteLater()
    _pump(app)


def _open_saved(ribbon: SimpleNamespace) -> None:
    ribbon.controller.formulaBar.beginEditMeasure("Total")
    _pump(ribbon.app)


def _pick(ribbon: SimpleNamespace, box: QObject, key: Qt.Key, times: int = 1) -> None:
    box.forceActiveFocus()
    _pump(ribbon.app)
    for _ in range(times):
        QTest.keyClick(ribbon.window, key)
        _pump(ribbon.app)


def _click(ribbon: SimpleNamespace, name: str) -> None:
    button = _child(ribbon.window, name)
    # Always the static call. item.metaObject() leaves a QMetaObject wrapper registered at the QML type's address
    # while the item's wrapper lives; PySide then hands it back for a later item allocated there, and a later test's
    # child walk fails with "QMetaObject has no attribute objectName".
    QMetaObject.invokeMethod(button, "click")
    _pump(ribbon.app)


def test_format_box_is_disabled_with_a_reason_for_a_new_measure_and_an_unsaved_edit(ribbon: SimpleNamespace) -> None:
    ribbon.window.runCommand("data.newMeasure")
    _pump(ribbon.app)
    box = _child(ribbon.window, "measureFormatBox")
    assert not box.property("enabled")
    assert "save the new measure" in str(box.property("disabledReason")).lower()
    ribbon.controller.formulaBar.cancel()
    _pump(ribbon.app)

    _open_saved(ribbon)
    assert _child(ribbon.window, "measureFormatBox").property("enabled")
    ribbon.controller.formulaBar.setText("Total = SUM([Amount]) + 1")
    _pump(ribbon.app)
    box = _child(ribbon.window, "measureFormatBox")
    assert not box.property("enabled")
    assert "unsaved edit" in str(box.property("disabledReason")).lower()


def test_choosing_formats_in_the_ribbon_saves_them_and_general_removes_the_format(ribbon: SimpleNamespace) -> None:
    _open_saved(ribbon)
    box = _child(ribbon.window, "measureFormatBox")
    _pick(ribbon, box, Qt.Key.Key_Down)  # Whole number
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0"
    assert box.property("currentIndex") == 1
    assert _child(ribbon.window, "measureDecimalBox").property("enabled")

    _pick(ribbon, box, Qt.Key.Key_Down)  # Decimal number
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0.00"
    assert box.property("currentIndex") == 2

    _pick(ribbon, box, Qt.Key.Key_Up, times=2)  # General
    assert "format_string" not in _measures(ribbon.controller)[0]
    assert box.property("currentIndex") == 0
    assert not _child(ribbon.window, "measureDecimalBox").property("enabled")


def test_decimals_percent_and_separator_build_only_accepted_patterns(ribbon: SimpleNamespace) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.00")
    _open_saved(ribbon)
    spin = _child(ribbon.window, "measureDecimalBox")
    _pick(ribbon, spin, Qt.Key.Key_Up)
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0.000"
    _pick(ribbon, spin, Qt.Key.Key_Down, times=2)
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0.0"

    _click(ribbon, "measureFormatPercentButton")
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0.0%"
    _click(ribbon, "measureFormatSeparatorButton")
    assert _measures(ribbon.controller)[0]["format_string"] == "0.0%"
    _click(ribbon, "measureFormatPercentButton")
    assert _measures(ribbon.controller)[0]["format_string"] == "0.0"
    for measure in _measures(ribbon.controller):
        assert dax_format.is_measure_format(measure["format_string"])


def test_reopening_shows_the_saved_format_in_the_controls(ribbon: SimpleNamespace) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.00%")
    _open_saved(ribbon)
    assert _child(ribbon.window, "measureFormatBox").property("currentIndex") == 3
    assert _child(ribbon.window, "measureDecimalBox").property("value") == 2
    assert _child(ribbon.window, "measureFormatPercentButton").property("checked")
    assert _child(ribbon.window, "measureFormatSeparatorButton").property("checked")

    assert ribbon.controller.setMeasureFormat("Total", "0")
    _pump(ribbon.app)
    assert _child(ribbon.window, "measureFormatBox").property("currentIndex") == 1
    assert _child(ribbon.window, "measureDecimalBox").property("value") == 0
    assert not _child(ribbon.window, "measureFormatSeparatorButton").property("checked")


def test_dollar_button_stays_disabled(ribbon: SimpleNamespace) -> None:
    _open_saved(ribbon)
    assert not _child(ribbon.window, "measureFormatButton").property("enabled")


def test_setting_the_same_format_does_not_dirty_the_project(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(app, tmp_path)
    assert controller.setMeasureFormat("Total", "#,0.00")
    controller._dirty = False
    assert controller.setMeasureFormat("Total", "#,0.00") is True
    assert controller._dirty is False
    assert controller.setMeasureFormat("Total", "#,0.00%") is True
    assert controller._dirty is True
    controller._dirty = False
    assert controller.setMeasureFormat("Total", "") is True
    assert controller.setMeasureFormat("Total", "") is True
    assert controller._dirty is True


def _type_decimals(ribbon: SimpleNamespace, text: str) -> QObject:
    """Click into the Decimals box like a user and replace its text without committing it ("" only clears it)."""
    spin = _child(ribbon.window, "measureDecimalBox")
    editor = spin.property("contentItem")
    centre = editor.mapToScene(QPointF(editor.width() / 2, editor.height() / 2)).toPoint()
    QTest.mouseClick(ribbon.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
    _pump(ribbon.app)
    QTest.keyClick(ribbon.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(ribbon.window, Qt.Key.Key_Backspace)
    for character in text:
        QTest.keyClick(ribbon.window, character)
    _pump(ribbon.app)
    assert editor.property("text") == text
    return spin


def _leave_decimals(ribbon: SimpleNamespace, how: str) -> None:
    if how == "enter":
        QTest.keyClick(ribbon.window, Qt.Key.Key_Return)
    else:
        _child(ribbon.window, "measureFormatBox").forceActiveFocus()
    _pump(ribbon.app)


def _formats(controller: StudioController) -> dict:
    return {m["name"]: m.get("format_string") for m in _measures(controller)}


def _shown_decimals(spin: QObject) -> str:
    return spin.property("contentItem").property("text")


@pytest.mark.parametrize("how", ["enter", "leave"])
def test_typed_decimals_are_saved_for_the_shown_measure(ribbon: SimpleNamespace, how: str) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.00")
    _open_saved(ribbon)
    spin = _type_decimals(ribbon, "5")
    _leave_decimals(ribbon, how)
    assert _formats(ribbon.controller)["Total"] == "#,0.00000"
    assert _shown_decimals(spin) == "5"


@pytest.mark.parametrize("switch", ["beginEditMeasure", "beginEditMeasure_no_focus", "previewMeasure"])
@pytest.mark.parametrize("how", ["enter", "leave"])
def test_typed_decimals_never_reach_another_measure(ribbon: SimpleNamespace, switch: str, how: str) -> None:
    controller = ribbon.controller
    assert controller.create_measure("Other", "SUM([Amount])")
    assert controller.setMeasureFormat("Total", "#,0.00")
    assert controller.setMeasureFormat("Other", "#,0.00")  # same decimals: nothing else refreshes the box
    _open_saved(ribbon)
    spin = _type_decimals(ribbon, "5")
    # Ribbon-external buttons take no click focus on macOS, so the box still holds its text when Other is shown.
    if switch == "previewMeasure":
        assert controller.formulaBar.previewMeasure("Other")
    else:
        assert controller.formulaBar.beginEditMeasure("Other", focus=switch == "beginEditMeasure")
    _pump(ribbon.app)
    _leave_decimals(ribbon, how)
    assert _formats(controller) == {"Total": "#,0.00", "Other": "#,0.00"}
    assert _shown_decimals(spin) == "2"


@pytest.mark.parametrize("button, expected", [
    ("measureFormatPercentButton", "#,0.00%"),
    ("measureFormatSeparatorButton", "0.00"),
])
def test_pending_decimals_are_dropped_when_a_toggle_is_clicked(
    ribbon: SimpleNamespace, button: str, expected: str
) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.00")
    _open_saved(ribbon)
    spin = _type_decimals(ribbon, "5")
    _click(ribbon, button)  # no click focus, as on macOS
    assert _formats(ribbon.controller)["Total"] == expected
    assert _shown_decimals(spin) == "2"
    _leave_decimals(ribbon, "leave")
    assert _formats(ribbon.controller)["Total"] == expected


@pytest.mark.parametrize("how", ["enter", "leave"])
def test_clearing_the_decimals_box_changes_nothing(ribbon: SimpleNamespace, how: str) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.000")
    _open_saved(ribbon)
    ribbon.controller._dirty = False
    spin = _type_decimals(ribbon, "")
    _leave_decimals(ribbon, how)
    assert _formats(ribbon.controller)["Total"] == "#,0.000"
    assert _shown_decimals(spin) == "3"
    assert ribbon.controller._dirty is False


def test_format_box_shows_its_longest_choice_and_no_reason_when_enabled(ribbon: SimpleNamespace) -> None:
    _open_saved(ribbon)
    box = _child(ribbon.window, "measureFormatBox")
    assert box.property("enabled") is True
    assert box.property("disabledReason") == ""
    assert ribbon.controller.setMeasureFormat("Total", "#,0")
    _pump(ribbon.app)
    label = box.property("contentItem")
    assert box.property("displayText") == "Whole number"
    room = label.width() - label.property("leftPadding") - label.property("rightPadding")
    assert label.property("contentWidth") <= room


def test_repicking_the_shown_format_changes_nothing(ribbon: SimpleNamespace) -> None:
    assert ribbon.controller.setMeasureFormat("Total", "#,0.0000")
    _open_saved(ribbon)
    ribbon.controller._dirty = False
    box = _child(ribbon.window, "measureFormatBox")
    assert box.property("currentIndex") == 2  # Decimal number
    QMetaObject.invokeMethod(box, "activated", Q_ARG(int, 2))
    _pump(ribbon.app)
    assert _measures(ribbon.controller)[0]["format_string"] == "#,0.0000"
    assert ribbon.controller._dirty is False
