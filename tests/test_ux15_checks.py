"""UX15.1: checks that did not check."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication, QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QWidget  # noqa: E402

from analytics_studio.drive import actions, server  # noqa: E402
from tests.test_ux12_marks import FLAT, QML  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

SHOTS = Path(os.environ.get("UX15_SHOT_DIR") or Path(__file__).resolve().parents[2] / "ux15_shots" / "ux15_1_png")


SHOTS.mkdir(parents=True, exist_ok=True)


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def driver_ctx():
    qt = app()
    ctx = SimpleNamespace(app=qt, window_ids=lambda popups=True: {}, quick_windows=lambda: [], _last_busy=time.monotonic(),
                          _last_tick=time.monotonic(), _keep=[])
    ctx.touch = lambda: setattr(ctx, "_last_busy", time.monotonic())
    ctx.is_idle = lambda quiet_ms: (time.monotonic() >= getattr(ctx, "_typeahead_until", 0.0)
                                    and time.monotonic() - ctx._last_busy >= quiet_ms / 1000)
    return ctx


def performed(ctx, inject) -> dict:
    got: list[dict] = []
    actions.perform(ctx, lambda result, **kwargs: got.append(result), inject, "key")
    deadline = time.monotonic() + 10
    while not got and time.monotonic() < deadline:
        ctx.app.processEvents()
        time.sleep(0.005)
    assert got, "no reply"
    return got[0]


def test_a_context_that_records_no_activity_is_an_error_not_a_busy_time_of_zero():
    ctx = driver_ctx()
    del ctx._last_busy
    with pytest.raises(AttributeError):
        actions.perform(ctx, lambda result, **kwargs: None, lambda: None, "click")


@pytest.mark.parametrize("key,text,opens", [
    (Qt.Key.Key_A, "a", True), (Qt.Key.Key_Return, "\r", False), (Qt.Key.Key_Down, "", False), (Qt.Key.Key_Left, "", False),
])
def test_only_a_key_that_types_a_character_opens_the_type_ahead_wait(key, text, opens):
    qt, owner = app(), SimpleNamespace(app=app(), _keep=[], _last_busy=0.0, _typeahead_until=0.0)
    server.DriveServer._install_activity_filter(owner)
    combo = QComboBox()
    try:
        qt.sendEvent(combo, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text))
        assert (owner._typeahead_until > time.monotonic()) is opens
    finally:
        qt.removeEventFilter(owner._keep[-1])


def test_a_stray_repaint_during_the_type_ahead_wait_adds_to_busy_s():
    """OI-214 (d), measured: the activity filter counts a paint as activity, so a repaint 0.3 s into the wait is in busy_s."""
    ctx = driver_ctx()
    # OI-397: the filter hears the whole app, so a window an earlier test left repainting would never let it be idle
    for window in QGuiApplication.topLevelWindows():
        window.hide()
    widget = QWidget()
    widget.resize(100, 100)
    widget.show()
    server.DriveServer._install_activity_filter(ctx)
    try:
        def busy(repaint: bool) -> float:
            def inject() -> None:
                ctx._typeahead_until = time.monotonic() + 0.4
                if repaint:
                    QTimer.singleShot(300, widget.update)

            for _ in range(20):
                ctx.app.processEvents()
                time.sleep(0.005)
            return performed(ctx, inject)["busy_s"]

        quiet, stray = busy(False), busy(True)
        print(f"[measured] busy_s without a stray repaint {quiet:.3f} s, with one at +0.3 s {stray:.3f} s")
        assert quiet < 0.1 and 0.28 <= stray < 0.45
    finally:
        ctx.app.removeEventFilter(ctx._keep[-1])
        widget.close()


def test_a_window_an_earlier_test_left_repainting_does_not_stop_the_reply():
    """OI-397: the activity filter is app-wide, so one window left repainting elsewhere means the app is never idle."""
    app()
    left = QWidget()
    left.resize(50, 50)
    left.show()
    ticking = QTimer()
    ticking.timeout.connect(left.update)
    ticking.start(30)
    try:
        test_a_stray_repaint_during_the_type_ahead_wait_adds_to_busy_s()
    finally:
        ticking.stop()
        left.close()


def test_a_marker_or_line_piece_at_no_real_point_is_not_a_mark():
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlExpression
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest

    app()
    view = QQuickView()
    view.setSource(QUrl.fromLocalFile(str(QML / "ChartCard.qml")))
    card = view.rootObject()
    card.setProperty("width", 640)
    card.setProperty("height", 400)
    card.setProperty("chartType", "line")
    card.setProperty("series", FLAT)
    view.show()
    deadline = time.monotonic() + 15
    while card.property("paintCount") < 1 and time.monotonic() < deadline:  # OI-460: wait for the finished paint, as OI-358 does
        QTest.qWait(10)

    def marks(call: str) -> int:
        before = int(card.property("lastMarkCount"))
        expression = QQmlExpression(view.rootContext(), card, call)
        expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return int(card.property("lastMarkCount")) - before

    try:
        assert card.property("paintCount") >= 1
        assert marks("noteDot(10, 10, 3)") == 1 and marks("noteDot(10, NaN, 3)") == 0
        assert marks("noteLine(0, 5, 10, 5, 2.5)") == 1
        assert marks("noteLine(0, 5, 0, 5, 2.5)") == 0 and marks("noteLine(0, NaN, 10, 5, 2.5)") == 0
    finally:
        view.close()
        view.deleteLater()


# ---- OI-153: Delete and Backspace in every text box of the report, the saved sync lists, a drag after a text field ----------
def _report(tmp_path: Path):
    import test_ux10_report_canvas as ux10

    controller = ux10._controller(tmp_path, [("North", "Gadget", 3), ("South", "Widget", 5), ("East", "Gadget", 7)])
    ux10._column(controller, "by region")
    return controller, ux10


def _by_prefix(win, ux85, prefix: str):
    return next((i for i in ux85._items(win.window.contentItem()) if i.objectName().startswith(prefix) and i.isVisible()), None)


@pytest.mark.parametrize("box", ["reportTextInput_", "slicerSearch_", "slicerFrom_", "visualProperty_title", "filterValueSearch",
                                 "bookmarkRenameField_", "fieldRenameInput", "dataPaneSearchFields", "secondFilterValue",
                                 "topNCountSpin", "pageRename", "slicerTo_"])
def test_delete_and_backspace_with_the_focus_in_a_text_box_leave_every_visual(tmp_path: Path, box: str) -> None:
    import test_ux8_tooltip_pages as ux85
    from PySide6.QtCore import QObject
    from PySide6.QtTest import QTest

    controller, _ = _report(tmp_path)
    if box == "reportTextInput_":
        controller.add_visual("text_box", "Notes", 500, 20, 260, 120)
        controller.selectVisual("Notes")
    elif box.startswith("slicer"):
        controller.add_visual("slicer", "picker", 500, 20, 220, 300)
        controller.add_field_to_well("Fields", "Region" if box == "slicerSearch_" else "Sales")
        controller.selectVisual("picker")
        if box == "slicerSearch_":
            controller.set_visual_property("slicerSearch", True)
        else:
            controller.set_visual_property("slicerStyle", "Between")
    else:
        controller.selectVisual("by region")
    win = ux85._Win(controller)
    try:
        if box in ("secondFilterValue", "topNCountSpin"):
            combo = win.window.findChild(QObject, "pageFilterOperatorCombo")
            options = combo.property("model")
            options = options.toVariant() if hasattr(options, "toVariant") else options
            wanted = "top_n" if box == "topNCountSpin" else "equals"
            if box == "topNCountSpin":  # Top N is offered for the selected visual only
                win.window.findChild(QObject, "filterScopeCombo").setProperty("currentIndex", 2)
                win.settle(0.3)
                options = combo.property("model")
                options = options.toVariant() if hasattr(options, "toVariant") else options
                assert any(o["value"] == "top_n" for o in options), options
            combo.setProperty("currentIndex", next((i for i, o in enumerate(options) if o["value"] == wanted), 0))
            if box == "secondFilterValue":
                win.window.findChild(QObject, "pageFilterSecondConditionCheck").setProperty("checked", True)
        elif box == "dataPaneSearchFields":
            controller.setCurrentView("Data")
        elif box == "fieldRenameInput":
            from PySide6.QtQml import QQmlExpression, qmlContext

            popup = win.window.findChild(QObject, "fieldRenamePopup")
            expression = QQmlExpression(qmlContext(popup), popup, "begin('t', 'b', 'Region')")
            expression.evaluate()
            assert not expression.hasError(), expression.error().toString()
        elif box == "visualProperty_title":
            win.window.setProperty("activeVisualTab", "format")
            win.window.setProperty("activeFormatSubTab", "General")
        elif box == "filterValueSearch":
            combo = win.window.findChild(QObject, "pageFilterOperatorCombo")
            options = combo.property("model")
            options = options.toVariant() if hasattr(options, "toVariant") else options
            combo.setProperty("currentIndex", next(i for i, o in enumerate(options) if o["value"] == "is_any_of"))
        elif box == "bookmarkRenameField_":
            first = controller.addBookmark()
            win.window.setProperty("bookmarksPaneVisible", True)
            win.window.setProperty("inspectorVisible", True)
            win.window.setProperty("sidePaneTab", "bookmarks")
            win.settle(0.6)
            win.click("bookmarkRename_" + first)
        win.settle(0.6)
        if box == "pageRename":
            tab = _by_prefix(win, ux85, "reportPageTab_")
            item = next(i for i in ux85._items(tab) if i.metaObject().indexOfProperty("cursorPosition") >= 0)
            item.setProperty("visible", True)
        else:
            item = _by_prefix(win, ux85, box)
        if box == "topNCountSpin" and item is not None:
            item = item.property("contentItem")
        assert item is not None, f"no visible {box}"
        visuals = [v["title"] for v in controller.activeVisualObjects]
        item.forceActiveFocus()
        win.settle(0.3)
        focused = win.window.activeFocusItem()
        assert focused.metaObject().indexOfProperty("cursorPosition") >= 0, f"{box}: the focus is not in a text box"
        assert controller.selectedVisual, f"{box}: no visual is selected, so Delete could not remove one"
        for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            QTest.keyClick(win.window, key)
            win.settle(0.3)
        assert [v["title"] for v in controller.activeVisualObjects] == visuals
        win.window.grabWindow().save(str(SHOTS / f"delete_in_{box.strip('_')}.png"))
    finally:
        win.close()


def test_the_saved_file_holds_the_pruned_sync_list(tmp_path: Path) -> None:
    import json

    controller, _ = _report(tmp_path)
    controller.add_visual("slicer", "picker", 10, 10, 160, 200)
    controller.add_field_to_well("Fields", "Product")
    pages = [controller._active_page_id]
    for _ in range(2):
        controller.add_page()
        pages.append(controller._project["report"]["pages"][-1]["id"])
    controller.setActivePage(0)
    for page_id in pages[1:]:
        assert controller.setSlicerSync("picker", page_id, True), controller.statusMessage

    def saved() -> list:
        assert controller._save_to(tmp_path / "sync.npa"), controller.statusMessage
        report = json.loads((tmp_path / "sync.npa").read_text(encoding="utf-8"))["report"]
        return [v.get("sync") for p in report["pages"] for v in p["visuals"] if v.get("type") == "slicer"]

    assert saved() == [pages]
    controller.delete_page(pages[2])
    assert saved() == [pages[:2]]
    controller.delete_page(pages[1])
    assert saved() == [None]


def test_a_visual_is_still_dragged_after_a_text_field_had_the_focus(tmp_path: Path) -> None:
    import test_ux8_tooltip_pages as ux85
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest

    controller, _ = _report(tmp_path)
    win = ux85._Win(controller)
    try:
        search = win.find("reportFieldSearch")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(search))
        QTest.keyClick(win.window, Qt.Key.Key_R)
        win.settle(0.3)
        assert search.property("activeFocus")
        visual = lambda: controller._active_page()["visuals"][0]  # noqa: E731
        before = (visual()["x"], visual()["y"])
        start, none = win.point(win.find("chartCard_by region"), 0.5, 0.04), Qt.KeyboardModifier.NoModifier
        QTest.mousePress(win.window, Qt.MouseButton.LeftButton, none, start)
        for n in range(1, 9):
            QTest.mouseMove(win.window, start + QPoint(10 * n, 6 * n), 20)
            win.settle(0.05)
        QTest.mouseRelease(win.window, Qt.MouseButton.LeftButton, none, start + QPoint(80, 48))
        win.settle(0.6)
        assert visual()["x"] > before[0] + 40 and visual()["y"] > before[1] + 20, (before, visual())
        QTest.keyClick(win.window, Qt.Key.Key_Delete)  # the dragged visual has the focus now, not the search box
        win.settle(0.4)
        assert controller.activeVisualObjects == []
    finally:
        win.close()


# ---- OI-230: large-table visuals the UX12.4 tests did not reach, against plain Python over the same rows -------------------
@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    import store_sweep as sweep

    qt, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux15_large"), sweep.rows())
    yield qt, store
    store._close_project_store()


def _sums(key, value: str) -> dict:
    import store_sweep as sweep

    column = {name: i for i, name in enumerate(sweep.HEADERS)}
    out: dict = {}
    for row in sweep.rows():
        cell = key(lambda name: row[column[name]])
        out[cell] = out.get(cell, 0.0) + float(row[column[value]] or 0)
    return out


def _large(pair, vtype: str, wells, read):
    import store_sweep as sweep

    qt, store = pair
    sweep.reset(store)
    sweep.add(store, vtype, wells)
    sweep.settle(qt, store, sweep.getter(vtype))
    return sweep.settle(qt, store, read)


def test_large_scatter_with_size_and_legend(pair):
    wells = [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product"), ("Size", "Price"), ("Legend", "Channel")]
    points = _large(pair, "scatter", wells, lambda c: c.visualScatterData("v"))
    key = lambda get: (get("Product"), get("Channel"))  # noqa: E731
    for field, column in (("x", "Qty"), ("y", "Amount"), ("size", "Price")):
        assert {(p["label"], p["group"]): p[field] for p in points} == pytest.approx(_sums(key, column)), field


def test_large_map_with_a_legend(pair):
    wells = [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount"), ("Legend", "Channel")]
    points = _large(pair, "map", wells, lambda c: c.visualMapData("v"))
    assert {(p["label"], p["group"]): p["size"] for p in points} == pytest.approx(_sums(lambda get: (get("City"), get("Channel")), "Amount"))


def test_large_scatter_in_small_multiples(pair):
    wells = [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product"), ("Small multiples", "Channel")]
    drawn = _large(pair, "scatter", wells, lambda c: c.visualPanels("v"))
    key = lambda get: (get("Channel"), get("Product"))  # noqa: E731
    shown = {(panel["label"], p["label"]): (p["x"], p["y"]) for panel in drawn["panels"] for p in panel["scatterPoints"]}
    x, y = _sums(key, "Qty"), _sums(key, "Amount")
    assert shown.keys() == x.keys() and all(shown[k] == pytest.approx((x[k], y[k])) for k in x)


def test_large_values_of_a_number_group(pair):
    import store_sweep as sweep

    got = _large(pair, "table", [("Fields", "Qty"), ("Fields", sweep.MEASURE)], lambda c: c.visualTableData("v"))
    shown = [[float(cell.replace(",", "")) for cell in row["values"]] for row in got["rows"]]
    total = lambda name: sum(_sums(lambda get: "", name).values())  # noqa: E731 - OI-707: Qty is summed: one row
    assert shown == [pytest.approx([total("Qty"), total("Amount")], abs=0.005)]


def test_large_table_pictures_show_as_table_and_clicked_matrix(pair):
    import store_sweep as sweep
    import test_ux8_tooltip_pages as ux85
    from PySide6.QtTest import QTest

    qt, store = pair
    _large(pair, "column", [("X-axis", "Region"), ("Y-axis", "Amount"), ("Small multiples", "Channel")], lambda c: c.visualTableColumns("v"))
    store.setCurrentView("Report")
    win = ux85._Win(store)
    try:
        win.click("visualHeader_more")
        item = next(i for i in win.popup_items("visualHeader_menu") if i.objectName() == "visualHeader_showAsTable")
        assert item.property("enabled")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(item))
        win.settle(1.5)
        assert win.window.property("activeHeaderMode") != ""
        win.window.grabWindow().save(str(SHOTS / "large_show_as_table.png"))
    finally:
        win.close()
    sweep.reset(store)
    sweep.add(store, "matrix", [("Rows", "Region"), ("Values", "Amount")], title="source")
    sweep.settle(qt, store, sweep.getter("matrix", "source"))
    store.toggle_cross_filter("source", "East")
    sweep.add(store, "card", [("Fields", "Amount")])
    store.move_visual(next(str(v["id"]) for v in store.activeVisualObjects if v.get("title") == "v"), 640, 20)  # beside the matrix
    card = sweep.settle(qt, store, sweep.getter("card"))
    assert float(str(card["value"]).replace(",", "")) == pytest.approx(_sums(lambda get: get("Region"), "Amount")["East"], abs=0.005)
    win = ux85._Win(store)
    try:
        win.settle(1.5)
        win.window.grabWindow().save(str(SHOTS / "large_clicked_matrix.png"))
    finally:
        win.close()


# ---- OI-232: typed, ribbon-entered, pasted and Excel tables load beside a large table ------------------------------------
ENTERED = [("Anvil", "5"), ("Gasket", "7")]


@pytest.mark.parametrize("how", ["typed", "enterData", "pasteData", "excel"])
def test_a_small_table_beside_a_large_one_loads_with_its_values(tmp_path: Path, how: str) -> None:
    from unittest.mock import patch

    import openpyxl
    from test_ux12_store_tables import large_first

    from analytics_studio.local_table_dialogs import EnterDataDialog

    qt = app()
    controller = large_first(qt, tmp_path)
    text = "Product\tStock\n" + "".join(f"{a}\t{b}\n" for a, b in ENTERED)

    def fill(dialog) -> int:  # the real dialog: (type) and press OK
        if how != "pasteData":
            dialog.text_edit.setPlainText(text)
        dialog.create_button.click()
        return dialog.result()

    try:
        if how == "excel":
            book = openpyxl.Workbook()
            for row in [("Product", "Stock"), *((a, int(b)) for a, b in ENTERED)]:
                book.active.append(row)
            book.save(tmp_path / "stock.xlsx")
            from analytics_studio.import_preview_dialog import FileImportPreviewDialog

            def load(dialog) -> int:  # the real Navigator: wait for the preview, press Load
                deadline = time.monotonic() + 30
                while not dialog.import_button.isEnabled() and time.monotonic() < deadline:
                    qt.processEvents()
                    time.sleep(0.005)
                dialog.import_button.click()
                return dialog.result()

            with patch.object(FileImportPreviewDialog, "exec", new=load):
                assert controller._import_file_path(tmp_path / "stock.xlsx"), controller.statusMessage
        else:
            qt.clipboard().setText(text if how == "pasteData" else "")
            with patch.object(EnterDataDialog, "exec", new=fill):
                if how == "typed":
                    assert controller.enter_data_dialog(), controller.statusMessage
                else:
                    controller.executeCommand(how)
        assert len(controller.modelTables) == 2, controller.statusMessage
        table = next(t for t in controller._project["model"]["tables"] if t["name"] != "sales")
        candidate = controller._loaded_candidates[table.get("source_id") or table["id"]]
        assert [(str(r["Product"]), str(r["Stock"])) for r in candidate.rows] == ENTERED
    finally:
        controller._close_project_store()


# ---- OI-239: an unrelated small table beside a large one, a plain Amount on the Y-axis; Export data on scatter and map ----
def test_a_plain_amount_chart_with_an_unrelated_small_table_beside_a_large_one(tmp_path: Path) -> None:
    from test_ux11_store_relationship import SALES, add, series
    from test_ux12_store_tables import PRODUCTS, get_small, large_first

    qt = app()
    controller = large_first(qt, tmp_path)
    try:
        assert get_small(controller, tmp_path / "products.csv", PRODUCTS), controller.statusMessage
        controller.selectTable(next(t["sourceId"] for t in controller._table_catalog if t["name"] == "sales"))
        add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
        want: dict = {}
        for _customer, channel, amount in SALES:
            want[channel] = want.get(channel, 0.0) + float(amount or 0)
        assert {k: float(v) for k, v in series(qt, controller, "c").items()} == pytest.approx(want), controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("vtype,wells,key", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")], "Product"),
    ("map", [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")], "City"),
])
def test_export_data_through_the_menu_of_a_large_scatter_and_map(pair, tmp_path: Path, vtype: str, wells, key: str) -> None:
    import csv
    from unittest.mock import patch

    import test_ux10_report_canvas as ux10
    import test_ux8_tooltip_pages as ux85
    from analytics_studio import controller as controller_module

    _large(pair, vtype, wells, lambda c: c.visualTableColumns("v"))
    store = pair[1]
    store.setCurrentView("Report")
    target = tmp_path / "out.csv"
    win = ux85._Win(store)
    try:
        win.settle(1.0)
        with patch.object(controller_module.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            ux10._menu_click(win, "visualHeader_exportData")
            win.settle(1.5)
    finally:
        win.close()
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0][0].endswith(key) and rows[0][-1].endswith("Amount"), rows[0]
    assert {r[0]: float(r[-1]) for r in rows[1:]} == pytest.approx(_sums(lambda get: get(key), "Amount"))


# ---- OI-130: the chart sweep clicks only a mark the snapshot reports; a wrong spot is GAP, no spot is UNCHECKED ------------
class _Chart:
    """A stand-in app: the snapshot lines of the card and its canvas; the table keeps only North after a click on (20, 30)."""

    def __init__(self, marks: str) -> None:
        self.marks, self.cells, self.clicked = marks, ["North", "10", "South", "20"], []

    def click(self, name: str, offset=None) -> None:
        if offset is None:
            return
        self.clicked.append(offset)
        if offset == (20, 30):
            self.cells = ["North", "10"] if len(self.cells) == 4 else ["North", "10", "South", "20"]

    def wait(self, *args, **kwargs) -> None:
        pass

    def drag(self, *args, **kwargs) -> None:
        pass


@pytest.mark.parametrize("marks,mark,status", [
    ("bar[North]@10,20 20x20", (20, 30), "PASS"),
    ("mark[North]@20,30", (20, 30), "PASS"),
    ("bar[North]@200,200 20x20", (210, 210), "GAP"),
    ("mark[North]@90,90", (90, 90), "GAP"),
    ("", None, "UNCHECKED"),
])
def test_the_chart_click_row_follows_the_reported_mark(monkeypatch, marks: str, mark, status: str) -> None:
    import chart_sweep

    monkeypatch.setattr(chart_sweep, "file_rows", lambda file_id: [])
    monkeypatch.setattr(chart_sweep, "group_totals", lambda rows, by, value: {"North": 10.0, "South": 20.0})
    monkeypatch.setattr(chart_sweep, "_table_cell_texts", lambda text: app_.cells)
    monkeypatch.setattr(chart_sweep, "_rect_of_item", lambda text, name: (0, 0, 640, 400))
    app_ = _Chart(marks)
    common = SimpleNamespace(click_named=lambda d, name: None, text_of=lambda d: f"  #chartCanvas_c {d.marks}\n")
    assert chart_sweep.mark_spot(common.text_of(app_), "chartCanvas_c", {"North": 10.0}) == mark
    rows: list[str] = []
    report = SimpleNamespace(add=lambda check, result, *rest: rows.append(result),
                             check=lambda check, ok, *rest: rows.append("PASS" if ok else "GAP"))
    chart_sweep.ui_click_selects(app_, SimpleNamespace(file_id="f", type_id="pie"), report, "chartCard_c", common)
    assert rows == [status]
    assert app_.clicked == ([] if mark is None else [mark] * (2 if status == "PASS" else 1))


@pytest.mark.parametrize("shape", ["legend", "panels"])
def test_the_noted_size_of_a_sloped_line_piece_is_its_drawn_size(shape: str) -> None:
    """OI-214 (c): values 4, 7, 2 give two pieces whose heights are as 3 to 5, one x step wide."""
    from PySide6.QtCore import QUrl
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest

    from tests.test_ux12_marks import point

    app()
    view = QQuickView()
    view.setSource(QUrl.fromLocalFile(str(QML / "ChartCard.qml")))
    card = view.rootObject()
    card.setProperty("width", 640)
    card.setProperty("height", 400)
    card.setProperty("chartType", "line")
    if shape == "legend":
        card.setProperty("series", [{"label": label, "value": v, "segments": [point("x", v)]} for label, v in zip("ABC", (4, 7, 2))])
    else:
        card.setProperty("series", FLAT)
        card.setProperty("panels", [{"label": "one", "series": FLAT}, {"label": "two", "series": FLAT}])
    view.show()

    def drawn() -> list:
        value = card.property("lineSizes")
        return value.toVariant() if hasattr(value, "toVariant") else value

    deadline = time.monotonic() + 15
    while len(drawn()) < 2 and time.monotonic() < deadline:  # OI-358: the Canvas paints on a later frame; wait for that paint
        QTest.qWait(10)
    try:
        sizes = drawn()
        assert len(sizes) >= 2, sizes
        (w0, h0), (w1, h1) = sizes[0], sizes[1]
        print(f"[measured] {shape} line pieces {sizes[:2]}")
        assert h0 > 5 and h1 / h0 == pytest.approx(5 / 3, rel=0.02) and w0 == pytest.approx(w1)
    finally:
        view.close()
        view.deleteLater()
