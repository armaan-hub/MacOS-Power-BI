"""UX15.4: Model view, column ribbon, Manage relationships, in-memory distinct count. Expected values: plain Python."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

SHOTS = Path(os.environ.get("UX15_4_SHOTS", "/tmp/ux15_4_png"))
SHOTS.mkdir(parents=True, exist_ok=True)

DC_HEADERS = ["Group", "Score", "Code", "Qty", "Amount"]  # the sweep measures read Qty and Amount
SCORES = ["1", "1.0", "2.5", "-0.0", "0", "", "3"]
CODES = ["1", "1.0", "a", "A", "0", "", "-0.0"]


@pytest.fixture(scope="module")
def numbers(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = DC_HEADERS
    try:
        rows = [["g", SCORES[i % 7], CODES[i % 7], "1", "1"] for i in range(70)]
        built = sweep.build_controllers(tmp_path_factory.mktemp("ux15dc"), rows)
    finally:
        sweep.HEADERS = saved  # before the yield: the other tests of this file read the sweep's own headers
    yield built


# OI-261: a number column counts numbers; a text column counts texts (ASCII case folded) as before
@pytest.mark.parametrize("column,want", [
    ("Score", len({float(v) if v else None for v in SCORES})),
    ("Code", len({v.lower() for v in CODES})),
])
def test_in_memory_distinct_count(numbers, column, want):
    _app, memory, _store = numbers
    assert memory._project["model"]["tables"][0]["column_types"]["Score"] != "text"
    assert memory._project["model"]["tables"][0]["column_types"]["Code"] == "text"
    name = f"Distinct {column}"
    assert memory.create_measure(name, f"DISTINCTCOUNT(sales[{column}])"), memory.statusMessage
    sweep.reset(memory)
    sweep.add(memory, "card", [("Fields", f"__dax_measure__:{name}")])
    assert sweep.getter("card")(memory)["value"] == str(want)


def test_in_memory_matrix_distinct_count_of_numbers(numbers):
    _app, memory, _store = numbers
    sweep.reset(memory)
    sweep.add(memory, "matrix", [("Rows", "Group"), ("Values", "Score")], agg={("Values", "Score"): "distinctcount"})
    data = memory.visualMatrixData("v")
    want = len({float(v) for v in SCORES if v})  # the matrix count skips blank
    assert data["rows"][0]["values"][-1] == str(want), data


# OI-254: every refusal a user reads says "large tables"
def test_no_refusal_says_store_tables():
    from analytics_studio.store import pq_plan

    texts = {name: value for name, value in vars(pq_plan).items() if name.endswith("_TEXT") and isinstance(value, str)}
    assert "large tables" in texts["NUMERIC_FILTER_CONVERTED_TEXT"]
    assert not [name for name, value in texts.items() if "store table" in value.lower()]


# OI-257: the Data view column ribbon shows "Don't summarize" and "No sort by column" whole, at three window widths
def test_column_ribbon_values_are_whole(tmp_path):
    import test_ux192_column_tools as tools
    from PySide6.QtCore import QPointF

    case = tools.ColumnToolsRibbonTests("test_no_column_selected_has_no_column_tools_tab")
    case.setUpClass()
    case.setUp()
    try:
        case.select_column_header(2)

        def visible(name, item=None):
            for child in (item or case.window.contentItem()).childItems():
                if child.objectName() == name and child.isVisible():
                    return child
                found = visible(name, child)
                if found is not None:
                    return found

        for width in (1100, 1366, 1600):
            case.window.resize(width, 900)
            case.process()
            assert case.window.grabWindow().save(str(SHOTS / f"column_ribbon_{width}.png"))
            for name, value in (("columnToolsSummarization", "Don't summarize"), ("columnToolsSortBy", "No sort by column")):
                box = visible(name)
                if name == "columnToolsSortBy":  # -1 is shown blank until the list is used; put the first entry in
                    box.setProperty("currentIndex", 0)
                    case.process()
                text = box.property("contentItem")
                assert text.property("text") == value
                room = text.width() - text.property("leftPadding") - text.property("rightPadding")
                assert text.property("contentWidth") <= room, (width, name, text.property("contentWidth"), room)
                assert box.mapToScene(QPointF(box.width(), 0)).x() <= width, (width, name)
    finally:
        case.tearDown()


# OI-281: a disabled entry of the Power Query column header menu looks disabled (its text is lighter than an enabled one)
def test_header_menu_disabled_items_look_disabled():
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication

    import test_ux182_header_menus as menus

    app = QApplication.instance() or QApplication(["ux15"])
    dialog = menus.TransformDataDialog(menus._source(), steps=None, query_name="Sales")
    menu = dialog._build_header_context_menu(0)
    try:
        menu.popup(QPoint(10, 10))
        app.processEvents()
        picture = menu.grab()
        assert picture.save(str(SHOTS / "header_menu_disabled.png"))
        image = picture.toImage()
        ratio = image.devicePixelRatio()

        def darkest(action) -> int:
            box = menu.actionGeometry(action)
            return min(image.pixelColor(x, y).lightness()
                       for x in range(int(box.left() * ratio), int(box.right() * ratio))
                       for y in range(int(box.top() * ratio), int(box.bottom() * ratio)))

        items = [a for a in menu.actions() if a.text() and not a.menu()]
        enabled = [darkest(a) for a in items if a.isEnabled()]
        disabled = [darkest(a) for a in items if not a.isEnabled()]
        assert enabled and disabled
        assert min(disabled) > max(enabled) + 60, (enabled, disabled)
    finally:
        menu.close()
        dialog.deleteLater()


# OI-256: beside a large table a second relationship is refused in words at once, never offered as inactive
def test_no_inactive_offer_beside_a_large_table(tmp_path):
    from unittest.mock import patch

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    import test_ux11_store_relationship as star_tests
    from analytics_studio.relationship_dialog import RelationshipDialog
    from analytics_studio.store.star import REASON_INACTIVE

    app = QApplication.instance() or QApplication(["ux15"])
    controller = star_tests.build(app, tmp_path)
    try:
        star_tests.relate(controller)
        sales, customers = star_tests.ids(controller)
        asked, said, seen = [], [], {}

        def drive(dialog):
            dialog.show()
            app.processEvents()
            dialog._start_new()
            for table, column, table_id, name in (
                (dialog.from_table, dialog.from_column, sales, "Channel"),
                (dialog.to_table, dialog.to_column, customers, "CustomerID"),
            ):
                table.setCurrentIndex(table.findData(table_id))
                column.setCurrentIndex(column.findData(name))
            dialog.cardinality.setCurrentIndex(dialog.cardinality.findData("many_to_one"))
            QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
            app.processEvents()
            seen["count"] = len(dialog._relationships)
            seen["status"] = dialog.status_label.text()
            dialog.grab().save(str(SHOTS / "relationship_beside_large.png"))
            dialog.accept()  # Save
            return dialog.result()

        def question(*args):
            asked.append(args[2])
            return QMessageBox.StandardButton.Yes

        with patch.object(RelationshipDialog, "exec", drive), \
                patch.object(QMessageBox, "question", question), \
                patch.object(QMessageBox, "warning", lambda *args: said.append(args[2])):
            saved = controller.manage_relationships()
        assert not asked, asked
        assert said == [REASON_INACTIVE] and seen == {"count": 1, "status": REASON_INACTIVE}, (said, seen)
        assert saved, controller.statusMessage  # the first relationship is stored as it was, nothing to delete
        assert [r["from_column"] for r in controller._project["model"]["relationships"]] == ["CustomerID"]
    finally:
        controller._close_project_store()


# OI-275: after a click on a field and Space, the card with the selection border is the table the inspector names
def test_model_view_border_and_inspector_name_the_same_table(tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtQml import QQmlProperty
    from PySide6.QtTest import QTest

    import test_ux192_column_tools as tools
    from analytics_studio.file_import import parse_file

    case = tools.ColumnToolsRibbonTests("test_no_column_selected_has_no_column_tools_tab")
    case.setUpClass()
    case.setUp()
    try:
        second = tmp_path / "Shops.csv"
        second.write_text("Shop,Size\na,1\n", encoding="utf-8")
        assert case.controller._commit_import(second, parse_file(second))
        case.controller.setCurrentView("Model")
        case.process()
        tables = {t["name"]: str(t["id"]) for t in case.controller._project["model"]["tables"]}

        def shown(item=None):
            for child in (item or case.window.contentItem()).childItems():
                if child.isVisible():
                    yield child
                    yield from shown(child)

        def click_field(table: str, column: str) -> None:
            field = next(i for i in shown() if i.objectName() in (
                f"modelFieldSelect_{tables[table]}_{column}", f"modelDiagramFieldSelect_{tables[table]}_{column}"))
            centre = field.mapToScene(QPointF(field.width() / 2, field.height() / 2)).toPoint()
            QTest.mouseClick(case.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
            case.process()
            QTest.keyClick(case.window, Qt.Key.Key_Space)
            case.process()

        def bordered(prefix: str) -> list[str]:
            return [str(i.objectName()).removeprefix(prefix) for i in shown()
                    if str(i.objectName()).startswith(prefix) and QQmlProperty(i, "border.width").read() == 2]

        for table, column in (("Orders", "Quantity"), ("Shops", "Size"), ("Orders", "Customer")):
            click_field(table, column)
            assert case.window.grabWindow().save(str(SHOTS / f"model_view_{table}.png"))
            named = [str(i.property("text")) for i in shown() if str(i.property("text")).startswith("Table: ")]
            assert named == [f"Table: {table}"], named
            cards = bordered("modelTableCard_") + bordered("modelDiagramCard_")
            assert cards and set(cards) == {tables[table]}, (table, cards, tables)
    finally:
        case.tearDown()


# OI-220: a drag and Focus mode on a large table keep the numbers and ask the store nothing
def test_drag_and_focus_mode_on_a_large_table(tmp_path):
    from PySide6.QtCore import QPoint, QPointF, Qt, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest

    data = sweep.rows()
    app, _memory, store = sweep.build_controllers(tmp_path, data, with_memory=False)
    QQuickStyle.setStyle("Basic")
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
    engine = QQmlEngine()
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml")))
    window = component.createWithInitialProperties({"studioController": store})
    assert window is not None, component.errorString()
    try:
        window.resize(1500, 900)
        window.show()
        window.requestActivate()
        QTest.qWaitForWindowExposed(window)
        store.setCurrentView("Report")

        def settle():
            found = sweep.settle(app, store, lambda c: c.visualSeries("v"))
            QTest.qWait(100)
            return found

        def shown(name, item=None):
            for child in (item or window.contentItem()).childItems():
                if child.isVisible():
                    if child.objectName() == name:
                        return child
                    found = shown(name, child)
                    if found is not None:
                        return found

        before = settle()
        assert sum(point["value"] for point in before) == pytest.approx(
            sum(float(row[sweep.HEADERS.index("Amount")]) for row in data if row[sweep.HEADERS.index("Amount")]))
        asked, real = [], store._store_submit
        store._store_submit = lambda slot, key, work: asked.append(slot) or real(slot, key, work)
        visual = store._active_page()["visuals"][-1]
        where = (visual["x"], visual["y"])
        card = shown("reportVisual_" + str(visual["id"]))
        start = card.mapToScene(QPointF(card.width() / 2, 14)).toPoint()
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for step in range(1, 11):
            QTest.mouseMove(window, start + QPoint(12 * step, 6 * step), 10)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(120, 60))
        assert settle() == before
        moved = store._active_page()["visuals"][-1]
        assert (moved["x"], moved["y"]) != where, where
        store.selectVisual("v")
        app.processEvents()
        button = shown("visualHeader_focus")
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint())
        QTest.qWait(200)
        assert window.property("activeHeaderMode") == "focus"
        assert settle() == before
        assert window.grabWindow().save(str(SHOTS / "large_focus_mode.png"))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        QTest.qWait(100)
        assert window.property("activeHeaderMode") == ""
        assert settle() == before
        assert not [slot for slot in asked if slot[0] == "visual"], asked
    finally:
        store._dirty = False  # closing the window must not ask to save
        window.close()
        window.deleteLater()
        component.deleteLater()
        engine.deleteLater()
        store._close_project_store()
