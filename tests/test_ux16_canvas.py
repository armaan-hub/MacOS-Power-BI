"""UX16.4: canvas rows (OI-314 text box flush before a Format switch or a view switch, and the rows after it).

The real app offscreen with real key and mouse events. Expected values are the typed text itself (plain fact).
Pictures go to UX16_4_PNG_DIR.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))  # OI-462: store_sweep, without another test first

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import test_ux8_tooltip_pages as ux85
import test_ux16_typing as typing_

PNG_DIR = Path(os.environ.get("UX16_4_PNG_DIR") or Path(tempfile.gettempdir()) / "ux16_4_png")
NONE = Qt.KeyboardModifier.NoModifier


def _shot(win, name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


@pytest.mark.parametrize("switch", ["visualPropertyToggle_show_data_labels", "visualPropertyToggle_show_legend"])
def test_oi314_a_format_switch_while_typing_keeps_the_text(tmp_path: Path, switch: str) -> None:
    controller, win, box = typing_._setup(tmp_path)
    try:
        for tab_name in ("visualTab_format", "formatTabGeneral"):
            tab = next(i for i in ux85._items(win.window.contentItem()) if i.objectName() == tab_name and i.isVisible())
            QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(tab, 0.5, 0.5))
            win.settle(0.4)
        typing_._type_in_box(win, box, typing_.TYPED)
        item = next((i for i in ux85._items(win.window.contentItem()) if i.objectName() == switch and i.isVisible()), None)
        assert item is not None, f"no visible {switch}"
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(item, 0.5, 0.5))
        win.settle(0.6)
        assert typing_._notes(controller).get("text") == typing_.TYPED
        live = typing_._live_box(win)
        assert live is not None and live.property("text") == typing_.TYPED
        _shot(win, f"oi314_{switch.rsplit('_', 1)[-1]}")
    finally:
        win.close()


def test_oi314_a_switch_to_data_view_writes_the_text(tmp_path: Path) -> None:
    controller, win, box = typing_._setup(tmp_path)
    try:
        typing_._type_in_box(win, box, typing_.TYPED)
        controller.setCurrentView("Data")
        win.settle(0.4)
        assert typing_._notes(controller).get("text") == typing_.TYPED
    finally:
        win.close()


def test_oi318_changing_the_to_table_drops_the_old_to_column(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    import test_ux13_data_model as dm
    from analytics_studio.relationship_dialog import RelationshipDialog

    controller = dm.controller_for(
        tmp_path,
        sales="Region,Amount\nN,1\nS,2\n",
        targets="Region,Goal\nN,5\nS,6\n",
        products="Sku,Name\na,x\nb,y\n",
    )
    dialog = RelationshipDialog(controller._table_catalog, [], lambda candidate: controller._validate_relationship_candidate(candidate))
    dialog.show()
    try:
        by_name = {str(t.get("displayName") or t.get("name")): str(t["id"]) for t in controller._table_catalog}
        dm.QTest.mouseClick(dialog.new_button, Qt.MouseButton.LeftButton)
        dialog.from_table.setCurrentIndex(dialog.from_table.findData(by_name["sales"]))
        dialog.to_table.setCurrentIndex(dialog.to_table.findData(by_name["targets"]))
        dialog.from_column.setCurrentIndex(dialog.from_column.findData("Region"))
        dialog.to_column.setCurrentIndex(dialog.to_column.findData("Region"))
        assert dialog.to_column.currentData() == "Region"
        dialog.to_table.setCurrentIndex(dialog.to_table.findData(by_name["products"]))
        QApplication.processEvents()
        items = [dialog.to_column.itemText(i) for i in range(dialog.to_column.count())]
        assert items == ["Sku", "Name"], items
        assert "missing" not in dialog.to_column.currentText()
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(PNG_DIR / "oi318_to_table_changed.png"))
    finally:
        dialog.close()


def test_oi294_a_visual_pasted_from_the_bottom_right_corner_is_offset_inside_the_page(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    page_w, page_h = controller._canvas_size(controller._active_page())
    controller.add_visual("card", "corner", int(page_w - 200), int(page_h - 120), 200, 120)
    controller.add_visual("card", "inner", 40, 40, 200, 120)
    win = ux85._Win(controller)
    try:
        for source, (ex, ey) in (("corner", (page_w - 220, page_h - 140)), ("inner", (60, 60))):
            controller.selectVisual(source)
            controller.copy_selected_visual()
            controller.paste_visual()
            win.settle(0.6)
            pasted = next(v for v in controller._active_page()["visuals"] if v["title"] == f"{source} (2)")
            original = next(v for v in controller._active_page()["visuals"] if v["title"] == source)
            # expected: the app's own paste offset of 20, back from the edge where the page cannot take it
            assert (pasted["x"], pasted["y"]) == (ex, ey), (pasted["x"], pasted["y"], original["x"], original["y"])
            assert (pasted["x"], pasted["y"]) != (original["x"], original["y"])
            assert pasted["x"] + pasted["width"] <= page_w and pasted["y"] + pasted["height"] <= page_h
        _shot(win, "oi294_paste_from_corner")
    finally:
        win.close()


def _column_tools_case():
    import test_ux192_column_tools as tools

    case = tools.ColumnToolsRibbonTests("test_no_column_selected_has_no_column_tools_tab")
    case.setUpClass()
    case.setUp()
    return case


def _click_scene(case, item) -> None:
    from PySide6.QtCore import QPointF

    point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(case.window, Qt.MouseButton.LeftButton, NONE, point)
    case.process()


def test_oi298_at_1100_px_the_column_tools_ribbon_reaches_new_column_and_manage_relationships() -> None:
    case = _column_tools_case()
    try:
        case.select_column_header(2)
        case.window.resize(1100, 900)
        case.process()
        button = case.child("ribbonOverflowButton")
        assert button is not None and button.isVisible(), "no overflow button at 1100 px"
        _click_scene(case, button)
        entries = {name: case.child(name) for name in ("ribbonOverflow_model.manageRelationships", "ribbonOverflow_model.newCalculatedColumn")}
        assert all(item is not None and item.isVisible() for item in entries.values()), entries
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        assert case.window.grabWindow().save(str(PNG_DIR / "oi298_overflow_1100.png"))
        assert not case.controller.formulaBar.active
        _click_scene(case, entries["ribbonOverflow_model.newCalculatedColumn"])
        assert case.controller.formulaBar.active and case.controller.formulaBar.mode == "column"
        case.window.resize(1600, 900)  # wide enough: nothing is cut, no overflow button
        case.process()
        assert not case.child("ribbonOverflowButton").isVisible()
    finally:
        case.tearDown()


def test_oi304_at_1100_px_the_data_view_toolbar_ends_before_the_data_fields_pane() -> None:
    from PySide6.QtCore import QPointF

    case = _column_tools_case()
    try:
        case.window.resize(1100, 900)
        case.process()
        pane_left = case.child("fieldTable_Orders").mapToScene(QPointF(0, 0)).x()
        for name in ("activeTableComboBox", "dataRemoveTableButton", "dataRefreshButton", "dataRefreshAllButton", "dataGroupQueryButton"):
            item = case.child(name)
            assert item is not None and item.isVisible(), name
            right = item.mapToScene(QPointF(item.width(), 0)).x()
            assert right <= pane_left, (name, right, pane_left)
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        assert case.window.grabWindow().save(str(PNG_DIR / "oi304_data_toolbar_1100.png"))
    finally:
        case.tearDown()


# ---- OI-301: pictures of the large-table refusals that UX15.1 to UX15.4 lifted ----------------------------------
def _large_picture(tmp_path_factory, name, headers, rows, build, read, expected):
    import test_ux15_large as large
    import store_sweep as sweep

    both = large.pair(tmp_path_factory, headers, rows)
    store = both[2]
    sweep.reset(store)
    build(store)
    assert store._store_tables_loaded(), "the table is not on the large-table path"
    shown = sweep.settle(both[0], store, read)
    win = ux85._Win(store)
    try:
        win.settle(1.0)
        sweep.settle(both[0], store, read)
        win.settle(0.6)
        _shot(win, name)
        assert not store.visualErrorMessage("v"), store.visualErrorMessage("v")
    finally:
        win.close()
    assert sorted((p["label"], p["value"]) for p in shown) == sorted(expected.items())


def test_oi301_picture_a_number_on_the_x_axis_of_a_large_table(tmp_path_factory) -> None:
    import store_sweep as sweep

    rows = [[f"C{i % 3}", str(i + 1), str(i % 4 - 1)] for i in range(70)]
    want: dict[str, float] = {}
    for row in rows:
        want[row[2]] = want.get(row[2], 0.0) + float(row[1])
    _large_picture(tmp_path_factory, "oi301_number_on_x_axis", ["Region", "Amount", "Qty"], rows,
                   lambda c: sweep.add(c, "column", [("X-axis", "Qty"), ("Y-axis", "Amount")]), sweep.series(), want)


def test_oi301_picture_a_yes_no_axis_of_a_large_table(tmp_path_factory) -> None:
    import store_sweep as sweep
    import test_ux15_large as large

    rows = large._flag_rows()
    want: dict[str, float] = {}
    for row in rows:
        want[row[0].lower()] = want.get(row[0].lower(), 0.0) + float(row[2])
    _large_picture(tmp_path_factory, "oi301_yes_no_axis", ["Flag", "Region", "Amount", "Qty"], rows,
                   lambda c: sweep.add(c, "column", [("X-axis", "Flag"), ("Y-axis", "Amount")]), sweep.series(), want)


def test_oi301_picture_top_n_on_a_date_time_column_of_a_large_table(tmp_path_factory) -> None:
    import store_sweep as sweep
    import test_ux15_large as large

    rows = large._top_n_rows()
    totals: dict[str, float] = {}
    for row in rows:
        if row[3]:
            totals[row[0].strip() or "Unknown"] = totals.get(row[0].strip() or "Unknown", 0.0) + float(row[3])
    chosen = sorted(totals, key=lambda name: (-totals[name], name.casefold(), name))[:2]
    want: dict[str, float] = {}
    for row in rows:
        if (row[0].strip() or "Unknown") in chosen and row[3]:
            want[row[2]] = want.get(row[2], 0.0) + float(row[3])
    _large_picture(
        tmp_path_factory, "oi301_top_n_date_time", ["When", "Clock", "Region", "Amount", "Qty"], rows,
        lambda c: (sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")]),
                   c.addVisualTopNFilter("v", c._active_model_table_id(), "When", "top", 2, "Amount")),
        sweep.series(), want)


def test_oi302_the_more_options_button_of_a_visual_header_shows_its_dots(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    controller.add_visual("card", "k", 40, 40, 200, 120)
    controller.selectVisual("k")
    win = ux85._Win(controller)
    try:
        win.settle(0.6)
        button = win.find("visualHeader_more")
        assert button is not None, "the selected visual has no More options button"
        image = win.window.grabWindow()
        from PySide6.QtCore import QPointF

        top_left = button.mapToScene(QPointF(0, 0))
        ratio = image.devicePixelRatio()
        darkest = min(
            image.pixelColor(int((top_left.x() + x) * ratio), int((top_left.y() + y) * ratio)).lightness()
            for x in range(int(button.width())) for y in range(int(button.height())))
        assert darkest < 120, f"the button is blank: its darkest pixel has lightness {darkest}"
        _shot(win, "oi302_header_more")
    finally:
        win.close()


@pytest.mark.parametrize("vtype", ["ribbon", "waterfall", "funnel", "treemap"])
def test_oi293_a_chart_with_two_value_columns_exports_both(tmp_path: Path, vtype: str) -> None:
    import csv

    controller = ux85._controller(tmp_path)
    controller.add_visual(vtype, "v", 20, 20, 400, 300)
    for well, field in (("X-axis", "Region"), ("Y-axis", "Units"), ("Y-axis", "Sales")):
        controller.selectVisual("v")
        controller.add_field_to_well(well, field)
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    table = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert table[0] == ["Region", "Units", "Sales"], table[0]
    want: dict[str, list[float]] = {}
    for region, _product, units, sales in ux85.ROWS:
        got = want.setdefault(str(region), [0.0, 0.0])
        got[0] += float(units)
        got[1] += float(sales)
    assert sorted((r[0], float(r[1]), float(r[2])) for r in table[1:]) == sorted((k, v[0], v[1]) for k, v in want.items())
    # the rows keep the order the chart draws them in: plain Python, not the app (ribbon and waterfall by name; funnel and
    # treemap by the first value column, largest first, equal values by name)
    names = sorted(want)
    order = names if vtype in {"ribbon", "waterfall"} else sorted(names, key=lambda n: (-want[n][0], n))
    assert [r[0] for r in table[1:]] == order
    assert [v["title"] for v in controller._active_page()["visuals"]] == ["v"]  # the helper visual is gone


def test_oi293_a_combo_chart_exports_its_column_and_its_line_values(tmp_path: Path) -> None:
    import csv

    controller = ux85._controller(tmp_path)
    controller.add_visual("lineClusteredColumn", "v", 20, 20, 400, 300)
    for well, field in (("X-axis", "Region"), ("Column Y-axis", "Units"), ("Line Y-axis", "Sales")):
        controller.selectVisual("v")
        controller.add_field_to_well(well, field)
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    table = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert table[0] == ["Region", "Units", "Sales"], table[0]
    want: dict[str, list[float]] = {}
    for region, _product, units, sales in ux85.ROWS:
        got = want.setdefault(str(region), [0.0, 0.0])
        got[0] += float(units)
        got[1] += float(sales)
    assert [(r[0], float(r[1]), float(r[2])) for r in table[1:]] == [(k, want[k][0], want[k][1]) for k in sorted(want)]


def test_oi302_a_pie_legend_that_drops_slices_shows_the_more_marker(tmp_path: Path) -> None:
    """12 slices in a card too low for 12 legend rows: the legend ends with a "…" row that is drawn inside the card at every height
    (at some heights it fell below the card: 11 entries for 12 slices and no sign). Plain Python: 12 regions, one slice each."""
    from PySide6.QtCore import QPointF
    from tools.ui_charts import _items, _list_property

    from ux56_harness import open_studio

    names = [f"Region{i:02d}" for i in range(12)]
    csv_text = "Region,Sales\n" + "\n".join(f"{name},{10 + i * 7}" for i, name in enumerate(names)) + "\n"
    with open_studio(csv_text) as studio:
        studio.add("pie", "P", [("Legend", "Region"), ("Y-axis", "Sales")], size=(420, 300))
        for height in range(200, 262, 6):
            card = studio.resize("P", 420, height)
            drawn = len(_list_property(card, "lastPieLegendRects"))
            assert 0 < drawn < len(names), (height, drawn)  # the legend is cut: the marker must be there
            canvas = next(i for i in _items(card) if str(i.objectName()).startswith("chartCanvas_"))
            image = studio.window.grabWindow()
            ratio = image.devicePixelRatio()
            width, canvas_height = int(canvas.width()), int(canvas.height())
            first, last = 9 + drawn * 18, min(canvas_height, 9 + drawn * 18 + 14)
            def pixel(x: int, y: int):  # the page may be zoomed: map each canvas point to the window
                at = canvas.mapToScene(QPointF(x, y))
                return image.pixelColor(int(at.x() * ratio), int(at.y() * ratio))

            ink = [(x, y) for y in range(first, last) for x in range(int(width * 0.55), width - 20) if pixel(x, y).lightness() < 245]
            assert ink, f"card height {height}: {drawn} legend entries for {len(names)} slices and no '…' marker under them"


def test_oi304_the_data_view_source_line_is_whole_in_a_wide_window_and_the_buttons_still_end_before_the_pane() -> None:
    """NEW-UX16-4-1: at 1740 px "hunt_wide.csv · 2,000 rows · 10 columns" was cut to "10 colum…" (its box was a fraction of a pixel
    narrower than the text); at 1100 px the buttons still end before the Data fields pane."""
    from PySide6.QtCore import QPointF
    from tools.ui_charts import _items, _settle

    from ux56_harness import open_studio

    header = ",".join(f"C{k}" for k in range(10))
    rows = [",".join(str(i * (k + 1)) for k in range(10)) for i in range(2000)]
    with open_studio(header + "\n" + "\n".join(rows) + "\n", file_name="hunt_wide.csv") as studio:
        studio.controller.setCurrentView("Data")
        for width in (1740, 1100):
            studio.window.resize(width, 900)
            _settle(studio.app, 0.6)
            items = [i for i in _items(studio.window.contentItem()) if i.isVisible()]
            line = next(i for i in items if str(i.property("text") or "").endswith(" columns"))
            assert line.property("text") == "hunt_wide.csv · 2,000 rows · 10 columns"
            if width == 1740:
                assert not line.property("truncated"), (width, line.width(), line.property("implicitWidth"))
            pane = next(i for i in items if str(i.objectName()).startswith("fieldTable_"))
            pane_left = pane.mapToScene(QPointF(0, 0)).x()
            for name in ("dataRefreshAllButton", "dataGroupQueryButton"):
                button = next(i for i in items if i.objectName() == name)
                assert button.mapToScene(QPointF(button.width(), 0)).x() <= pane_left, (width, name)


def test_oi314_sorting_a_chart_from_its_header_while_typing_keeps_the_text(tmp_path: Path) -> None:
    """A user can reach this: the box has the keys, the mouse is over a chart, its header's Sort axis runs applyVisualSort (it selects
    the hovered chart, then set_visual_sort). The typed text must be in the model afterwards and in the live box."""
    from PySide6.QtCore import Q_ARG, QMetaObject

    controller, win, box = typing_._setup(tmp_path)
    try:
        typing_._type_in_box(win, box, typing_.TYPED)
        chart = next(v for v in controller.activeVisualObjects if v["title"] == "by region")
        win.window.setProperty("hoveredVisualId", str(chart["id"]))
        assert QMetaObject.invokeMethod(
            win.window, "applyVisualSort", Qt.ConnectionType.DirectConnection,
            Q_ARG("QVariant", "value"), Q_ARG("QVariant", "asc"), Q_ARG("QVariant", ""))
        win.settle(0.6)
        assert controller._selected_visual == "by region"  # the sort really ran on the chart
        assert next(v for v in controller.activeVisualObjects if v["title"] == "by region")["sort_order"] == "asc"
        assert typing_._notes(controller).get("text") == typing_.TYPED
        live = typing_._live_box(win)
        assert live is not None and live.property("text") == typing_.TYPED
    finally:
        win.close()


@pytest.mark.parametrize("vtype", ["ribbon", "waterfall", "funnel", "treemap"])
def test_oi293_export_keeps_the_values_of_a_blank_category(tmp_path: Path, vtype: str) -> None:
    import csv

    # an empty-text region beside a region literally named "(Blank)"
    rows = [("North", 2, 10), ("", 5, 20), ("(Blank)", 7, 30), ("", 1, 5), ("East", 3, 8)]
    source = tmp_path / "blank.csv"
    source.write_text("Region,Units,Sales\n" + "".join(f"{r},{u},{s}\n" for r, u, s in rows), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), ux85.QSettings(str(tmp_path / "u.ini"), ux85.QSettings.Format.IniFormat))
    assert controller._commit_import(source, ux85.parse_file(source))
    controller.add_visual(vtype, "v", 20, 20, 400, 300)
    for well, field in (("X-axis", "Region"), ("Y-axis", "Units"), ("Y-axis", "Sales")):
        controller.selectVisual("v")
        controller.add_field_to_well(well, field)
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    table = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    want: dict[str, list[float]] = {}
    for region, units, sales in rows:
        got = want.setdefault(region, [0.0, 0.0])
        got[0] += units
        got[1] += sales
    got_rows = sorted((r[0], float(r[1] or "nan"), float(r[2] or "nan")) for r in table[1:])
    assert got_rows == sorted((k, v[0], v[1]) for k, v in want.items()), table
