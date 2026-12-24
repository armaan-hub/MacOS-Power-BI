"""UX13.4: cleaning, model and window. Real app and dialogs, offscreen, synthetic rows. PNGs go to UX13_4_PNG_DIR."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import pytest  # noqa: E402
from PySide6.QtCore import QSettings, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import test_ux6_analytics as ux6  # noqa: E402
from analytics_studio.controller import StudioController  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.relationship_dialog import RelationshipDialog  # noqa: E402
import pytest

PNG_DIR = Path(os.environ.get("UX13_4_PNG_DIR") or ROOT.parent / "ux13_shots" / "ux13_4_png")

@pytest.fixture(autouse=True)
def _no_window_stays_open():
    """OI-097 / OI-274: a window left visible here is found (or covers a click) by a later driver test in the same process."""
    yield
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    for widget in app.topLevelWidgets() if app else []:
        if widget.isVisible():
            widget.hide()  # not close(): a pending-changes prompt would wait for an answer


def controller_for(tmp_path: Path, **tables: str) -> StudioController:
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    for name, text in tables.items():
        source = tmp_path / f"{name}.csv"
        source.write_text(text, encoding="utf-8")
        assert controller._commit_import(source, parse_file(source)), controller.statusMessage
    return controller


def png(widget, name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert widget.grab().save(str(PNG_DIR / f"{name}.png"))


def answer_box(button, seen: list[str], then=None) -> None:
    """Clicks `button` of the next modal message box and records its text."""
    def poll():
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(20, poll)
            return
        seen.append(box.text())
        QTest.mouseClick(box.button(button), Qt.MouseButton.LeftButton)

    QTimer.singleShot(20, poll)


# OI-149: a second active relationship between two tables
def relationship_dialog(tmp_path):
    controller = controller_for(
        tmp_path,
        shipments="OrderDate,ShipDate,Amount\n2024-01-01,2024-01-03,5\n2024-01-02,2024-01-04,7\n",
        days="Day,Label\n2024-01-01,a\n2024-01-02,b\n2024-01-03,c\n2024-01-04,d\n",
    )
    dialog = RelationshipDialog(
        controller._table_catalog, [], lambda candidate: controller._validate_relationship_candidate(candidate)
    )
    dialog.show()
    return controller, dialog


def add(dialog, column: str) -> None:
    QTest.mouseClick(dialog.new_button, Qt.MouseButton.LeftButton)
    ids = {dialog.from_table.itemText(i): i for i in range(dialog.from_table.count())}
    dialog.from_table.setCurrentIndex(ids["shipments"])
    dialog.to_table.setCurrentIndex(ids["days"])
    dialog.from_column.setCurrentIndex(dialog.from_column.findData(column))
    dialog.to_column.setCurrentIndex(dialog.to_column.findData("Day"))
    QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)


def test_second_active_relationship_is_kept_inactive_only_when_the_user_keeps_it(tmp_path):
    _controller, dialog = relationship_dialog(tmp_path)
    add(dialog, "OrderDate")
    seen: list[str] = []
    answer_box(QMessageBox.StandardButton.No, seen)
    add(dialog, "ShipDate")
    QTest.qWait(100)
    assert seen and "already have an active relationship" in seen[0]
    assert [r["from_column"] for r in dialog._relationships] == ["OrderDate"]
    assert dialog.status_label.text().startswith("Not added")
    answer_box(QMessageBox.StandardButton.Yes, seen)
    add(dialog, "ShipDate")
    QTest.qWait(100)
    assert [(r["from_column"], r["is_active"]) for r in dialog._relationships] == [("OrderDate", True), ("ShipDate", False)]
    png(dialog, "oi149_second_inactive")
    dialog._save()
    assert dialog.result() == RelationshipDialog.DialogCode.Accepted
    assert [r["is_active"] for r in dialog.relationships] == [True, False]


# OI-209: a measure cycle read from a project file
def cycle_project(tmp_path, length: int):
    import json

    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5\nSouth,7\n")
    names = [f"M{i}" for i in range(length)]
    for name in names:
        assert controller.create_measure(name, "SUM(sales[Amount])"), controller.statusMessage
    controller.add_visual("table", "t", 20, 20, 400, 300)
    controller.add_field_to_well("Fields", "Region")
    controller.add_field_to_well("Fields", f"__dax_measure__:{names[0]}")
    path = tmp_path / "cycle.npa"
    assert controller._save_to(path), controller.statusMessage
    raw = json.loads(path.read_text(encoding="utf-8"))
    for index, measure in enumerate(raw["model"]["measures"]):
        measure["expression"] = f"[{names[(index + 1) % length]}] + 1"
    path.write_text(json.dumps(raw), encoding="utf-8")
    opened = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert opened.open_project_path(path), opened.statusMessage
    return opened


@pytest.mark.parametrize("length", [1, 2, 3])
def test_measure_cycle_from_a_file_says_so_in_every_visual(tmp_path, length):
    import test_ux8_tooltip_pages as ux85

    opened = cycle_project(tmp_path, length)
    table_id, error = opened._measure_reference_table_id("M0")
    assert table_id is None and error.startswith("Measure dependency cycle includes 'M"), error
    for kind, name, x, well in (
        ("card", "c", 440, "Fields"), ("column", "col", 20, "Y-axis"), ("matrix", "m", 440, "Values"),
    ):
        opened.add_visual(kind, name, x, 340 if kind != "card" else 20, 400, 300)
        if kind != "card":
            opened.add_field_to_well("Rows" if kind == "matrix" else "X-axis", "Region")
        opened.add_field_to_well(well, "__dax_measure__:M0")
    cycle = "Measure dependency cycle includes 'M"
    assert cycle in str(opened.visualTableData("t").get("error", ""))
    assert cycle in str(opened.visualCardData("c").get("message", "")), opened.visualCardData("c")
    assert cycle in opened.visualErrorMessage("col"), opened.visualErrorMessage("col")
    assert cycle in str(opened.visualMatrixData("m").get("error", ""))
    win = ux85._Win(opened)
    try:
        opened.setCurrentView("Report")
        win.settle(0.8)
        assert cycle in str(win.find("cardVisual_c").property("cardData"))
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        win.window.grabWindow().save(str(PNG_DIR / f"oi209_cycle_{length}_table_card_column_matrix.png"))
    finally:
        win.close()



# OI-206: the step after a NaN step says the value in words
def test_filter_after_a_nan_step_says_nan_in_words(tmp_path):
    from analytics_studio.transformations import TransformationError, apply_transformations

    source = tmp_path / "a.csv"
    source.write_text("a\n-4\n9\n", encoding="utf-8")
    steps = [
        {"op": "transform_column_function", "column": "a", "function": "number_sqrt", "args": []},
        {"op": "filter_rows", "column": "a", "operator": "greater_than", "value": "1"},
    ]
    with pytest.raises(TransformationError) as error:
        apply_transformations(parse_file(source), steps, initial_types={"a": "decimal_number"})
    assert str(error.value) == "Value NaN (not a number) in row 1 of column 'a' is not a valid number."


def test_values_in_error_messages_are_words():
    from datetime import date, datetime
    from decimal import Decimal

    from analytics_studio.power_query_expression import ExpressionError, _as_date, _as_number

    for call, value, want in ((_as_number, date(2024, 1, 2), "Value 2024-01-02 cannot"), (_as_date, Decimal("1.5"), "Value 1.5 cannot"), (_as_number, datetime(2024, 1, 2, 3), "Value 2024-01-02T03:00:00 cannot")):
        with pytest.raises(ExpressionError) as error:
            call(value)
        assert str(error.value).startswith(want)


# OI-009: a saved decimal_number Custom Column over a whole-number column has M
@pytest.mark.parametrize("formula", ["[Qty] * 2", "[Qty]", "[Qty] + [Qty]", "-[Qty]"])
def test_saved_decimal_custom_column_on_a_whole_column_has_m(formula):
    from analytics_studio import power_query_m as m

    types = {"Qty": "whole_number"}
    steps = [{"op": "add_custom_column", "name": "d", "expression": formula, "output_type": "decimal_number"}]
    script = m.steps_to_m_script(steps, "q", initial_column_types=types)
    back = m.parse_m_script(script, "q", initial_column_types=types)
    assert [(s["name"], s.get("output_type")) for s in back if s["op"] == "add_custom_column"] == [("d", "decimal_number")], script


# OI-160: a Custom Column's formula is in the formula bar, whatever its type and whatever the sample row gives
@pytest.mark.parametrize("formula, output_type", [
    ("#duration(1,0,0,0)", "duration"), ("Date.FromText([T])", "date"),
    ("Number.From([D]-#date(2024,1,1))", "whole_number"), ('if [T] = "zz" then 1 else null', "decimal_number"),
    ('if [T] = "zz" then #date(2024,1,1) else null', "date"),
])
def test_formula_bar_shows_the_custom_column_formula(formula, output_type):
    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.local_table_dialogs import TransformDataDialog

    ux6._app()
    candidate = ImportCandidate("inline", ["D", "T"], [{"D": "2024-03-05", "T": "2024-03-05"}], {}, [], column_types={"D": "text", "T": "text"})
    dialog = TransformDataDialog(candidate)
    dialog.resize(1300, 800)
    dialog.show()
    dialog._add_step({"op": "convert_type", "column": "D", "type": "date"}, power_bi_name=True)
    dialog._add_step({"op": "add_custom_column", "name": "N", "expression": formula, "output_type": output_type}, power_bi_name=True)
    QTest.qWait(50)
    assert len(dialog._steps) == 2, dialog.formula_bar.placeholderText()
    assert formula in dialog.formula_bar.text() and "Table.AddColumn" in dialog.formula_bar.text(), dialog.formula_bar.placeholderText()
    png(dialog, f"oi160_{output_type}")


# OI-161: a click on the header of a column cut at the edge brings its arrow button into view
def test_click_on_a_cut_column_header_shows_its_arrow_button(tmp_path):
    from PySide6.QtCore import QPoint

    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.local_table_dialogs import TransformDataDialog

    ux6._app()
    names = [f"Column{i}" for i in range(12)]
    dialog = TransformDataDialog(ImportCandidate("inline", names, [{n: "1" for n in names}], {}, [], column_types={n: "text" for n in names}))
    dialog.resize(1100, 700)
    dialog.show()
    QTest.qWait(150)
    header = dialog.preview_header
    width = header.viewport().width()
    cut = next(i for i in range(12) if header.sectionViewportPosition(i) + header.sectionSize(i) > width)

    def buttons():
        return {b.property("logicalIndex") for b in header._filter_buttons if b.isVisible()}

    def click_header():
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(header.sectionViewportPosition(cut) + 10, header.height() - 5))
        QTest.qWait(600)

    assert header.sectionViewportPosition(cut) < width - 20 and cut not in buttons()
    click_header()
    assert cut in buttons()
    dialog.preview.horizontalScrollBar().setValue(0)  # the column stays selected, cut at the edge again
    QTest.qWait(100)
    assert cut not in buttons()
    click_header()
    assert cut in buttons()
    png(dialog, "oi161_column_scrolled_into_view")


# OI-022: two SQLite tables: the Navigator note and the status name both
def test_loading_two_sqlite_tables_names_both_with_their_rows(tmp_path, monkeypatch):
    import sqlite3
    import time


    from analytics_studio.import_preview_dialog import FileImportPreviewDialog

    path = tmp_path / "rv.sqlite"
    with sqlite3.connect(path) as con:
        con.executescript("create table customers(id int); insert into customers values (1),(2),(3); create table orders(id int); insert into orders values (1),(2);")
    notes: list[str] = []

    def drive(dialog):
        def wait():
            deadline = time.monotonic() + 10
            while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(0.005)

        dialog.show()
        wait()
        notes.append(dialog.format_note.text())
        dialog.navigator_select_multiple.setChecked(True)
        root = dialog.navigator_tree.topLevelItem(0)
        for i in range(root.childCount()):
            root.child(i).setCheckState(0, Qt.CheckState.Checked)
        wait()
        png(dialog, "oi022_navigator")
        QTest.mouseClick(dialog.import_button, Qt.MouseButton.LeftButton)
        return int(dialog.result())

    monkeypatch.setattr(FileImportPreviewDialog, "exec", drive)
    controller = controller_for(tmp_path)
    assert controller.import_data_path(path), controller.statusMessage
    assert "one or more tables or views" in notes[0]
    assert controller.statusMessage == "Loaded rv.sqlite · customers 3 rows, orders 2 rows"


# OI-227: a large column made Duration says so in the ribbon Data type box and in the field list
def test_large_duration_column_says_duration_in_ribbon_and_field_list(tmp_path):
    from test_m1_store_convert_combos import _click_header, _on
    from test_ux12_duration import convert, large

    from tests.test_controller_store_remove_column_menu import Window

    app = ux6._app()
    controller = large(app, tmp_path, ["0.06:00:00", "1.12:00:00"])
    assert convert(app, controller, "Amount"), controller.statusMessage
    window = Window(controller)
    try:
        index = controller.headers.index("Amount") if hasattr(controller, "headers") else controller._headers.index("Amount")
        _click_header(window, index)
        assert _on(window, "columnToolsDataType", "currentValue") == "duration"
        assert _on(window, "columnToolsDataType", "displayText") == "Duration"
        kinds = [f["dataType"] for t in controller.fieldTree for f in t["fields"] if f["binding"] == "Amount"]
        assert kinds == ["duration"]
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        window.window.grabWindow().save(str(PNG_DIR / "oi227_duration_ribbon_and_fields.png"))
    finally:
        window.close()
        controller._close_project_store()


# OI-199: the line between two related cards and its marks are drawn in the gap, not under the cards
def test_model_view_draws_a_visible_relationship_line(tmp_path):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor

    controller = controller_for(tmp_path, customers="CustomerID,Segment\n1,a\n2,b\n", sales="CustomerID,Amount\n1,5\n2,7\n1,3\n")
    ids = {t["name"]: str(t["id"]) for t in controller._table_catalog}
    assert controller._save_validated_relationships(controller._validate_relationship_candidate([{
        "relationship_version": 1, "id": "r1", "from": "sales[CustomerID]", "to": "customers[CustomerID]",
        "from_table_id": ids["sales"], "from_column": "CustomerID", "to_table_id": ids["customers"],
        "to_column": "CustomerID", "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]))
    import test_ux8_tooltip_pages as ux85

    win = ux85._Win(controller)
    try:
        controller.setCurrentView("Model")
        win.settle(1.5)
        diagram = win.find("modelRelationshipDiagram")
        link = win.find("modelDiagramRelationshipLink_r1")
        assert diagram is not None and link is not None
        image = win.window.grabWindow()
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        assert image.save(str(PNG_DIR / "oi199_model_view_line.png"))
        scale = image.width() / win.window.width()
        centre = link.mapToScene(QPointF(link.width() / 2, link.height() / 2))
        green = QColor("#107c71")

        def line_pixel(dx):
            return any(
                abs((c := image.pixelColor(int((centre.x() + dx) * scale), int((centre.y() + dy) * scale))).green() - green.green()) < 60
                and c.red() < 120 and c.green() > c.red() + 40
                for dy in range(-4, 5)
            )

        assert line_pixel(-16) and line_pixel(16), "no line beside the round button"
    finally:
        win.close()


# OI-135 (b): a navigator or button takes no part in Visual interactions
def test_navigators_and_buttons_are_not_in_visual_interactions(tmp_path):
    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5\nSouth,7\n")
    controller.add_visual("column", "c", 20, 20, 400, 300)
    controller.add_visual("table", "t", 450, 20, 400, 300)
    controller.insertNavigator("page")
    controller.insertReportButton("back")
    types = {v["title"]: v["type"] for v in controller._active_page()["visuals"]}
    assert {"navigator", "button"} <= set(types.values()), types
    controller.selectVisual("c")
    assert [item["title"] for item in controller.activeVisualInteractions] == ["t"]


# OI-164 (a): a slicer keeps its pick through a rename and through the undo of the rename
def test_slicer_pick_follows_a_rename_and_its_undo(tmp_path):
    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5\nSouth,7\n")
    controller.add_visual("slicer", "s", 20, 20, 200, 200)
    controller.add_field_to_well("Fields", "Region")
    controller.add_visual("card", "c", 300, 20, 200, 120)
    controller.add_field_to_well("Fields", "Amount")

    def total():
        return str(controller.visualCardData("c"))

    before = total()
    controller.toggle_cross_filter("s", "North")
    picked = total()
    assert picked != before, controller.statusMessage
    controller._record_report_step()
    controller.selectVisual("s")
    controller.set_visual_property("title", "Area pick")
    assert total() == picked
    assert controller.undo()
    assert total() == picked and controller._cross_filters.get("s") == ["North"]


# OI-167: a field's right-click menu opens at the pointer
def test_field_menu_opens_at_the_pointer(tmp_path):
    import test_ux8_tooltip_pages as ux85

    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5\nSouth,7\n")
    win = ux85._Win(controller)
    try:
        win.settle(0.5)
        field = win.find("reportFieldSelect_Amount")
        assert field is not None
        at = win.point(field)
        QTest.mouseClick(win.window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, at)
        win.settle(0.6)
        menu = win.popup("fieldContextMenu")
        assert win.popup_open("fieldContextMenu")
        corner = menu.property("contentItem").mapToScene(menu.property("contentItem").position() * 0)
        width, height = menu.property("width"), menu.property("height")
        png_path = PNG_DIR / "oi167_field_menu.png"
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        win.window.grabWindow().save(str(png_path))
        # Qt keeps a menu inside the window: the pointer is at one of its corners or edges
        assert corner.x() - 12 <= at.x() <= corner.x() + width + 12, (at, corner, width, height)
        assert corner.y() - 12 <= at.y() <= corner.y() + height + 12, (at, corner, width, height)
    finally:
        win.close()


# OI-042: a measure's number format can be set from the Data fields list
def test_measure_format_from_the_field_menu(tmp_path):
    from PySide6.QtCore import QPoint

    import test_ux8_tooltip_pages as ux85

    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5000\nSouth,7000\n")
    assert controller.create_measure("Total", "SUM(sales[Amount])"), controller.statusMessage
    win = ux85._Win(controller)
    try:
        win.settle(0.5)
        field = win.find("reportFieldSelect___dax_measure__:Total")
        assert field is not None
        QTest.mouseClick(win.window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, win.point(field))
        win.settle(0.6)
        item = next(i for i in win.popup_items("fieldContextMenu") if i.objectName() == "fieldMenuFormatDecimal")
        win.window.grabWindow().save(str(PNG_DIR / "oi042_format_menu.png"))
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(item))
        win.settle(0.4)
        assert controller._measure_format("Total") == "#,0.00", controller.statusMessage
    finally:
        win.close()


# OI-024: the cell preview pane shows the content of a selected Record cell
def test_cell_preview_shows_the_selected_record(tmp_path):
    from analytics_studio.local_table_dialogs import TransformDataDialog

    ux6._app()
    source = tmp_path / "t.json"
    source.write_text('[{"id":1,"r":{"a":1,"b":"x"}}]', encoding="utf-8")
    dialog = TransformDataDialog(parse_file(source))
    dialog.resize(1100, 700)
    dialog.show()
    QTest.qWait(100)
    assert not dialog.cell_preview.isVisible()
    index = dialog.preview.model().index(0, 1)
    QTest.mouseClick(dialog.preview.viewport(), Qt.MouseButton.LeftButton, pos=dialog.preview.visualRect(index).center())
    QTest.qWait(100)
    assert dialog.cell_preview.isVisible()
    assert dialog.cell_preview.toPlainText() == 'Record\n{\n  "a": 1,\n  "b": "x"\n}', dialog.cell_preview.toPlainText()
    png(dialog, "oi024_cell_preview")


# OI-002: Data view selectors have one small chevron
def test_data_view_chevrons(tmp_path):
    import test_ux8_tooltip_pages as ux85

    controller = controller_for(tmp_path, sales="Region,Amount\nNorth,5\nSouth,7\n")
    win = ux85._Win(controller)
    try:
        controller.setCurrentView("Data")
        win.settle(0.8)
        for name in ("activeTableComboBox", "typeColumnCombo", "typeValueCombo"):
            indicator = win.find(name).property("indicator")
            assert indicator.property("text") == "⌄", name
        win.window.grabWindow().save(str(PNG_DIR / "oi002_data_view_chevrons.png"))
    finally:
        win.close()


# old project: a relationship and a Custom Column, written by the fix37 code before UX13.4
def test_old_project_with_a_relationship_and_a_custom_column_opens_the_same(tmp_path):
    import shutil

    for name in ("ux134_project.npa", "ux134_sales.csv", "ux134_customers.csv"):
        shutil.copy(ROOT / "tests" / "fixtures" / name, tmp_path / name)
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux134_project.npa"), controller.statusMessage
    relationships = controller._project["model"]["relationships"]
    assert [(r["from_column"], r["is_active"], r["cardinality"]) for r in relationships] == [("CustomerID", True, "many_to_one")]
    sales = next(t for t in controller._table_catalog if t["name"] == "ux134_sales")
    rows = controller._loaded_candidates[sales["sourceId"]].rows
    assert [float(r["Twice"]) for r in rows] == [10.0, 14.0, 6.0]  # 2 x (5, 7, 3)


# OI-227: a large table keeps saying Duration in the field list when another table is the shown one
def test_field_list_says_duration_for_a_large_table_that_is_not_shown(tmp_path):
    import test_ux12_store_tables as tables
    from test_ux12_duration import convert, large

    app = ux6._app()
    controller = large(app, tmp_path, ["0.06:00:00", "1.12:00:00"])
    try:
        assert convert(app, controller, "Amount"), controller.statusMessage
        large_id = controller._active_model_table_id()
        assert tables.get_small(controller, tmp_path / "customers.csv", tables.CUSTOMERS), controller.statusMessage
        assert controller._active_model_table_id() != large_id
        kinds = [f["dataType"] for t in controller.fieldTree for f in t["fields"] if f["binding"] == "Amount"]
        assert kinds == ["duration"], kinds
    finally:
        controller._close_project_store()
