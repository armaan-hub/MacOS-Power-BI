"""UX13.3: visuals whose values were missing, cut off or not marked.

The real app, offscreen. Expected values are plain Python over the same rows. PNGs go to UX13_3_PNG_DIR."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import store_sweep as sweep  # noqa: E402
import test_ux8_tooltip_pages as ux85  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, qInstallMessageHandler  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

PNG_DIR = Path(os.environ.get("UX13_3_PNG_DIR") or ROOT.parent / "ux13_shots" / "ux13_3_png")
FIXTURES = ROOT / "tests" / "fixtures"
ROWS = ux85.ROWS  # (Region, Product, Units, Sales)
MEASURES = ["Total Sales", "Total Units"]
ONE_NOTICE = "Only the first measure is drawn in this visual."


def by_region(index):
    out = defaultdict(float)
    for row in ROWS:
        out[row[0]] += row[index]
    return dict(out)


def two(series):
    return {p["label"]: {s["label"]: s["value"] for s in p["segments"]} for p in series}


WANT_TWO = {region: {"Total Sales": by_region(3)[region], "Total Units": by_region(2)[region]} for region in by_region(3)}


def old_project(tmp_path):
    """Written by the fix37 code: a column chart with two measures (fix37 drew the first only)."""
    for name in ("ux133_two_measures_project.npa", "ux133_two_measures_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    # The fixture stores the absolute temp path it was written with: link the copy to the CSV beside it, nothing else.
    project = tmp_path / "ux133_two_measures_project.npa"
    document = json.loads(project.read_text(encoding="utf-8"))
    document["data_sources"][0]["path"] = str(tmp_path / "ux133_two_measures_source.csv")
    project.write_text(json.dumps(document), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux133_two_measures_project.npa"), controller.statusMessage
    return controller


def png(win, name):
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


def card_of(win, title):
    item = win.find("chartCanvas_" + title)
    assert item is not None, title
    while item.property("legendEntries") is None:
        item = item.parentItem()
    return item


def prop(item, name):
    value = item.property(name)
    return value.toVariant() if hasattr(value, "toVariant") else value


# OI-211 + OI-178: two measures are two series, or the visual says so
@pytest.mark.parametrize("vtype", ["column", "bar", "line", "area", "stackedColumn", "column100"])
def test_two_measures_are_two_series(tmp_path, vtype):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    for well, field in [("X-axis", "Region")] + [("Y-axis", f"__dax_measure__:{m}") for m in MEASURES]:
        controller.add_field_to_well(well, field)
    assert two(controller.visualSeries("v")) == WANT_TWO, controller.statusMessage
    assert controller.visualNotice("v") == ""


@pytest.mark.parametrize("vtype", ["pie", "funnel", "column"])
def test_two_measures_and_no_axis(tmp_path, vtype):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    for name in MEASURES:
        controller.add_field_to_well("Y-axis", f"__dax_measure__:{name}")
    got = {p["label"]: p["value"] for p in controller.visualSeries("v")}
    assert got == {"Total Sales": sum(r[3] for r in ROWS), "Total Units": sum(r[2] for r in ROWS)}


@pytest.mark.parametrize("vtype,well", [("lineClusteredColumn", "Column Y-axis"), ("waterfall", "Y-axis")])
def test_a_type_that_cannot_draw_two_refuses_the_second(tmp_path, vtype, well):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    controller.add_field_to_well("X-axis", "Region")
    for name in MEASURES:
        controller.add_field_to_well(well, f"__dax_measure__:{name}")
    assert controller.statusMessage == "This value well uses one DAX measure at a time."


def test_old_project_draws_both_measures_with_a_legend(tmp_path):
    controller = old_project(tmp_path)
    win = ux85._Win(controller)
    try:
        win.settle(1.0)
        card = card_of(win, "two")
        assert two(controller.visualSeries("two")) == WANT_TWO
        entries = prop(card, "legendEntries")
        assert [e["text"] for e in entries] == MEASURES
        png(win, "two_measures_column")
        controller._active_page()["visuals"][0]["type"] = "waterfall"  # a switch to a type that draws one
        assert controller.visualNotice("two") == ONE_NOTICE
    finally:
        win.close()


def test_two_measures_on_a_large_table(tmp_path):
    app, memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    try:
        results = []
        for controller in (memory, store):
            sweep.reset(controller)
            if not any(m["name"] == "Units" for m in controller._project["model"]["measures"]):
                assert controller.create_measure("Units", "SUM(sales[Qty])"), controller.statusMessage
            sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", sweep.MEASURE),
                                             ("Y-axis", "__dax_measure__:Units")])
            series = sweep.settle(app, controller, lambda c: c.visualSeries("v"))
            results.append(two(series))
            assert controller.visualNotice("v") == ""
        want = {name: defaultdict(float) for name in ("Total", "Units")}
        for row in sweep.rows():
            region = row[sweep.HEADERS.index("Region")]
            for name, column in (("Total", "Amount"), ("Units", "Qty")):
                want[name][region] += float(row[sweep.HEADERS.index(column)] or 0)
        for got in results:
            for name in want:
                assert {k: v[name] for k, v in got.items()} == pytest.approx(dict(want[name]))
    finally:
        store._close_project_store()


# OI-211: a blank measure is an empty cell in Export data and Show as table, not 0
@pytest.mark.parametrize("split", [False, True])
def test_a_blank_measure_is_an_empty_cell(tmp_path, split):
    controller = old_project(tmp_path)
    expression = controller._project["model"]["measures"][0]["expression"]
    table = expression[expression.index("(") + 1:expression.index("[")]
    assert controller.create_measure("Gap", f'IF(MAX({table}[Region]) = "East", BLANK(), SUM({table}[Units]))'), controller.statusMessage
    controller.add_visual("column", "v", 600, 40, 500, 340)
    for well, field in [("X-axis", "Region")] + [("Y-axis", f"__dax_measure__:{m}") for m in ("Total Sales", "Gap")]:
        controller.add_field_to_well(well, field)
    if split:
        controller.add_field_to_well("Small multiples", "Product")
    assert controller.export_visual_data_path("v", tmp_path / "out.csv"), controller.statusMessage
    lines = [line.split(",") for line in (tmp_path / "out.csv").read_text(encoding="utf-8-sig").splitlines()]
    east = [line for line in lines if "East" in line]
    assert east and all(line[-1] == "" and line[-2] != "" for line in east), lines
    assert all(line[-1] not in ("", "0") for line in lines[1:] if "East" not in line), lines
    if split:
        return
    win = ux85._Win(controller)
    try:
        win.settle(1.0)
        controller.selectVisual("v")
        win.settle(0.5)
        win.click("visualHeader_more")
        item = next(i for i in win.popup_items("visualHeader_menu") if i.objectName() == "visualHeader_showAsTable")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, win.point(item))
        win.settle(1.0)
        rows = win.find("visualHeader_tableRows")
        cells = [[str(i.property("text")) for i in ux85._items(row) if i.isVisible() and i.property("truncated") is not None]
                 for row in ux85._items(rows) if row.property("rowData") is not None]
        assert [c[-1] for c in cells if c[0] == "East"] == [""], cells
        png(win, "blank_measure_table")
    finally:
        win.close()


# OI-213: a large total is read whole, or in full on hover
BIG = [("North", "A", 2, 124540954), ("North", "B", 3, 124540955), ("South", "A", 1, 93318100), ("South", "B", 4, 93318101)]


def big_controller(tmp_path):
    source = tmp_path / "big.csv"
    source.write_text("Region,Product,Units,Sales\n" + "".join(",".join(str(v) for v in r) + "\n" for r in BIG), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "b.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, ux85.parse_file(source))
    return controller


def texts(win):
    return [i for i in ux85._items(win.window.contentItem()) if i.isVisible() and i.property("truncated") is not None]


def card_value_text(win, title):
    """The big value of a single card: the number text inside cardVisual_<title>."""
    found = [i for i in ux85._items(win.find("cardVisual_" + title)) if i.isVisible() and i.property("truncated") is not None
             and str(i.property("text")).replace(",", "").isdigit()]
    assert len(found) == 1, [i.property("text") for i in found]
    return found[0]


def test_large_numbers_are_whole_in_card_table_and_matrix(tmp_path):
    controller = big_controller(tmp_path)
    controller.add_visual("card", "k", 20, 20, 130, 110)
    controller.add_field_to_well("Fields", "Sales")
    controller.add_visual("table", "t", 300, 20, 300, 220)
    for field in ("Region", "Product", "Units", "Sales"):
        controller.add_field_to_well("Fields", field)
    controller.add_visual("matrix", "m", 650, 20, 300, 220)
    for well, field in (("Rows", "Region"), ("Columns", "Product"), ("Values", "Sales")):
        controller.add_field_to_well(well, field)
    win = ux85._Win(controller)
    try:
        win.settle(1.5)
        total = f"{sum(r[3] for r in BIG):,}"
        shown = texts(win)
        card = card_value_text(win, "k")
        assert card.property("text").replace(",", "") == str(sum(r[3] for r in BIG)) and not card.property("truncated")
        numbers = [i for i in shown if str(i.property("text")).replace(",", "").isdigit() and len(str(i.property("text"))) > 6]
        assert any(str(i.property("text")) == total for i in numbers), [i.property("text") for i in numbers]
        assert len(numbers) >= 6 and not [i.property("text") for i in numbers if i.property("truncated")]
        png(win, "large_numbers")
        controller._active_page()["visuals"][0].update(width=60)  # too narrow even at 12 px: the full text is the tooltip
        controller._refresh_report()
        controller.stateChanged.emit()
        win.settle(1.0)
        card = card_value_text(win, "k")
        assert card.property("truncated") and card.property("fontInfo") is not None
        win.hover(win.point(card), 1.0)
        png(win, "large_number_tooltip")
    finally:
        win.close()


# OI-215: a combo without a line value draws its columns
@pytest.mark.parametrize("vtype", ["lineStackedColumn", "lineClusteredColumn"])
def test_a_combo_without_a_line_value_draws_its_columns(tmp_path, vtype):
    controller = ux85._controller(tmp_path)
    controller.add_visual(vtype, "v", 40, 40, 500, 340)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Column Y-axis", "Sales")
    win = ux85._Win(controller)
    try:
        win.settle(1.5)
        card = win.find("chartCanvas_v")
        image = win.window.grabWindow()
        k = image.width() / win.window.width()
        corner = card.mapToScene(QPointF(0, 0))
        blue = sum(1 for x in range(int(card.width())) for y in range(0, int(card.height()), 4)
                   if image.pixelColor(int((corner.x() + x) * k), int((corner.y() + y) * k)).name() == "#0078d4")
        png(win, f"combo_no_line_{vtype}")
        assert blue > 500, blue
    finally:
        win.close()


# OI-152: Export data and Show as table of a combo hold the line values
@pytest.mark.parametrize("vtype,split", [("lineStackedColumn", False), ("lineClusteredColumn", False), ("lineClusteredColumn", True)])
def test_export_of_a_combo_holds_the_line_values(tmp_path, vtype, split):
    controller = ux85._controller(tmp_path)
    controller.add_visual(vtype, "v", 40, 40, 500, 340)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Column Y-axis", "Sales")
    controller.add_field_to_well("Line Y-axis", "Units")
    if split:
        controller.add_field_to_well("Small multiples", "Product")
    assert controller.export_visual_data_path("v", tmp_path / "out.csv"), controller.statusMessage
    lines = [line.split(",") for line in (tmp_path / "out.csv").read_text(encoding="utf-8-sig").splitlines()]
    want = defaultdict(lambda: [0, 0])
    for region, product, units, sales in ROWS:
        key = (product, region) if split else (region,)
        want[key][0] += sales
        want[key][1] += units
    assert lines[0] == (["Product"] if split else []) + ["Region", "Sales", "Units"]
    got = {tuple(line[:-2]): [int(line[-2]), int(line[-1])] for line in lines[1:]}
    assert got == {key: value for key, value in want.items()}
    assert controller.visualTableColumns("v")["headers"] == lines[0]


# OI-151: the picked item is outlined on every type that filters by a click
MARKED = ["funnel", "treemap", "waterfall", "ribbon", "area", "stackedArea", "area100", "lineStackedColumn",
          "lineClusteredColumn", "column+multiples", "funnel+legend", "area+legend", "treemap+legend", "waterfall+breakdown",
          "lineClusteredColumn+legend"]


@pytest.mark.parametrize("case", MARKED)
def test_the_picked_item_is_marked(tmp_path, case):
    vtype, _, extra = case.partition("+")
    controller = ux85._controller(tmp_path)
    controller.add_visual(vtype, "v", 40, 40, 600, 420)
    combo = vtype.startswith("line") and vtype.endswith("Column")
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Column Y-axis" if combo else "Y-axis", "Sales")
    if combo:
        controller.add_field_to_well("Line Y-axis", "Units")
    well = {"multiples": "Small multiples", "legend": "Column legend" if combo else "Legend", "breakdown": "Breakdown"}.get(extra)
    if well:
        controller.add_field_to_well(well, "Product")
    said: list[str] = []
    before = qInstallMessageHandler(lambda _kind, _context, message: said.append(message))
    win = ux85._Win(controller)
    try:
        win.settle(1.0)

        def marks():
            found = []
            for item in ux85._items(win.window.contentItem()):
                if item.isVisible() and item.property("lastPickMarks") is not None:
                    found += prop(item, "lastPickMarks")
            return found

        assert not marks()
        controller.toggle_cross_filter("v", "North")
        win.settle(1.0)
        assert controller.selectedCrossFiltersForVisual("v") == ["North"]
        assert marks() and set(marks()) == {"North"}, marks()
        png(win, f"picked_{case.replace('+', '_')}")
        controller.toggle_cross_filter("v", "North")
        win.settle(1.0)
        assert not marks(), marks()
        assert not [m for m in said if "Error" in m], said  # a paint that stops half way leaves a QML error
    finally:
        win.close()
        qInstallMessageHandler(before)


# OI-169: the hover popup on a large table
def test_a_large_table_chart_shows_the_hover_popup(tmp_path):
    app, memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    for controller in (memory, store):  # value labels by default: the same on a small and a large table (off)
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", sweep.MEASURE)])
        assert not controller._active_page()["visuals"][-1].get("show_data_labels")
    want = defaultdict(float)
    for row in sweep.rows():
        want[row[sweep.HEADERS.index("Region")]] += float(row[sweep.HEADERS.index("Amount")] or 0)
    win = ux85._Win(store)
    try:
        for vtype in ("bar", "line", "pie", "donut", "column"):
            sweep.reset(store)
            sweep.add(store, vtype, [("Legend" if vtype in ("pie", "donut") else "X-axis", "Region"), ("Y-axis", sweep.MEASURE)])
            series = sweep.settle(app, store, lambda c: c.visualSeries("v"))
            win.settle(1.0)
            card = win.find("chartCanvas_v")
            shown = None
            for fx, fy in [(x / 10, y / 10) for y in (5, 7, 3) for x in range(1, 10)]:
                win.hover(win.point(card, fx, fy), 0.6)
                popup = win.popup("defaultTooltipPopup")
                if popup is not None and popup.property("visible"):
                    shown = str(popup.property("plainText"))
                    break
            assert shown, f"{vtype}: no popup, {store.statusMessage}"
            assert any(f"Region: {label}\n" in shown and f"{value:,.2f}".rstrip("0").rstrip(".") in shown
                       for label, value in want.items()), (vtype, shown)
            png(win, f"large_popup_{vtype}")
            QTest.mouseMove(win.window, QPoint(win.window.width() - 5, win.window.height() - 5), delay=30)
            win.settle(0.5)
    finally:
        win.close()
        store._close_project_store()


# OI-183: the map adds Size exactly
def test_the_map_size_is_the_exact_sum(tmp_path):
    source = tmp_path / "places.csv"
    source.write_text("City,Lat,Long,Size\n" + "".join(f"Dubai,25.2,55.3,{v}\n" for v in ("0.1", "0.2", "0.3")), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "m.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, ux85.parse_file(source))
    controller.add_visual("map", "v", 40, 40, 500, 340)
    for well, field in (("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Size")):
        controller.add_field_to_well(well, field)
    assert [p["size"] for p in controller.visualMapData("v")] == [0.6]  # a float sum gives 0.6000000000000001


# OI-018: scatter panel ticks do not overlap; the panels' legend stands above them and their plots are equal
def test_small_multiples_legend_and_ticks(tmp_path):
    source = tmp_path / "s.csv"
    source.write_text("Panel,Group,Name,X,Y\n" + "".join(
        f"P{p},G{i % 2},n{i},{i * 190 + p},{i * 7}\n" for p in range(4) for i in range(6)), encoding="utf-8")
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, ux85.parse_file(source))
    controller.add_visual("scatter", "v", 40, 40, 420, 420)
    for well, field in (("X-axis", "X"), ("Y-axis", "Y"), ("Legend", "Group"), ("Details", "Name"), ("Small multiples", "Panel")):
        controller.add_field_to_well(well, field)
    controller.add_visual("column", "c", 520, 40, 420, 320)
    for well, field in (("X-axis", "Name"), ("Y-axis", "Y"), ("Legend", "Group"), ("Small multiples", "Panel")):
        controller.add_field_to_well(well, field)
    for title in ("v", "c"):
        controller.selectVisual(title)
        controller.set_visual_property("show_legend", True)
    win = ux85._Win(controller)
    try:
        win.settle(1.5)
        items = [i for i in ux85._items(win.window.contentItem()) if i.isVisible()]
        for title in ("v", "c"):
            panels = [i for i in items if i.objectName().startswith(f"chartCanvas_{title}::")]
            assert len(panels) == 4 and len({round(p.height()) for p in panels}) == 1, [p.height() for p in panels]
            legend = win.find(f"panelLegend_{title}")
            assert legend is not None and legend.mapToScene(QPointF(0, 0)).y() < min(p.mapToScene(QPointF(0, 0)).y() for p in panels)
        cards = [i for i in items if str(i.property("visualName") or "").startswith("v::")
                 and i.property("lastDrawnTickCentres") is not None]
        assert len(cards) == 4
        for card in cards:
            drawn, centres = prop(card, "lastDrawnTickLabels"), prop(card, "lastDrawnTickCentres")
            ends = [(c - 2.5 * len(t), c + 2.5 * len(t)) for t, c in zip(drawn, centres)]
            assert drawn and all(a[1] <= b[0] for a, b in zip(ends, ends[1:])), list(zip(drawn, centres))
        png(win, "small_multiples")
    finally:
        win.close()


# OI-068: a sort by header click orders ALL rows, not the 50 shown
def test_a_table_header_sort_orders_every_row(tmp_path):
    app, memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    try:
        want = defaultdict(float)
        for row in sweep.rows():
            want[row[sweep.HEADERS.index("Date")]] += float(row[sweep.HEADERS.index("Qty")] or 0)
        assert len(want) > 50
        for controller in (memory, store):
            sweep.reset(controller)
            sweep.add(controller, "table", [("Fields", "Date"), ("Fields", "Qty")])
            read = lambda c: c.visualTableData("v")
            assert len(sweep.settle(app, controller, read)["rows"]) == 50
            controller.toggleVisualTableSort("v", "Qty")
            controller.toggleVisualTableSort("v", "Qty")  # descending
            data = sweep.settle(app, controller, read)
            got = [float(r["values"][1].replace(",", "")) for r in data["rows"]]
            assert got == sorted(want.values(), reverse=True)[:50], (controller.statusMessage, got[:5])
            assert data["total_rows"] == len(want)
    finally:
        store._close_project_store()
