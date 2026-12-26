"""UX11.3: tables, matrices and cards on a large table. Expected values are the in-memory path and plain Python."""

from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import store_sweep as sweep  # noqa: E402
from tests.hide_windows import hide_new_windows  # noqa: F401  (autouse)

COL = {name: i for i, name in enumerate(sweep.HEADERS)}
SUBTOTALS = {"matrix_row_subtotals": True, "matrix_column_subtotals": True}
MATRIX = [("Rows", "Region"), ("Columns", "Channel"), ("Values", "Amount")]


@pytest.fixture(scope="module")
def pair(tmp_path_factory: pytest.TempPathFactory):
    data = sweep.rows()
    return (data, *sweep.build_controllers(tmp_path_factory.mktemp("ux113"), data))


def both(pair, vtype, wells, read, **more):
    _data, app, memory, store = pair
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, wells, **more)
    return sweep.settle(app, memory, read), sweep.settle(app, store, read)


def number(text: str) -> float:
    return float(text.replace(",", ""))


@pytest.mark.parametrize("how", ["sum", "average", "count", "min", "max"])
def test_matrix_totals_are_their_own_grain(pair, how):
    want, got = both(pair, "matrix", MATRIX, lambda c: c.visualMatrixData("v"),
                     agg={("Values", "Amount"): how}, props=SUBTOTALS)
    assert got == want
    data = pair[0]
    amounts = [Decimal(r[COL["Amount"]]) for r in data]
    plain = {
        "sum": sum(amounts), "average": sum(amounts) / len(amounts), "count": len(amounts),
        "min": min(amounts), "max": max(amounts),
    }[how]
    corner = got["rows"][-1]["values"][-1]
    assert number(corner) == pytest.approx(float(plain), abs=0.01)


def test_average_row_total_is_not_a_sum_of_cells(pair):
    _want, got = both(pair, "matrix", MATRIX, lambda c: c.visualMatrixData("v"),
                      agg={("Values", "Amount"): "average"}, props=SUBTOTALS)
    data = pair[0]
    cells = defaultdict(list)
    for row in data:
        cells[row[COL["Region"]] or "(Blank)"].append(Decimal(row[COL["Amount"]]))
    for row in got["rows"][:-1]:
        values = cells[row["values"][0] or "(Blank)"]
        assert number(row["values"][-1]) == pytest.approx(float(sum(values) / len(values)), abs=0.01)


def test_matrix_with_a_non_additive_measure(pair):
    _data, _app, memory, store = pair
    for controller in (memory, store):
        controller.create_measure("Per unit", "DIVIDE(SUM(sales[Amount]), SUM(sales[Qty]))")
    wells = [("Rows", "Region"), ("Columns", "Channel"), ("Values", "__dax_measure__:Per unit")]
    want, got = both(pair, "matrix", wells, lambda c: c.visualMatrixData("v"), props=SUBTOTALS)
    assert got == want and got["rows"]
    rows = pair[0]
    amount = sum(Decimal(r[COL["Amount"]]) for r in rows)
    qty = sum(Decimal(r[COL["Qty"]]) for r in rows if r[COL["Qty"]])
    assert number(got["rows"][-1]["values"][-1]) == pytest.approx(float(amount / qty), abs=0.01)


def test_matrix_with_a_date_in_rows(pair):
    wells = [("Rows", "Date"), ("Values", "Amount")]
    want, got = both(pair, "matrix", wells, lambda c: c.visualMatrixData("v"), props=SUBTOTALS)
    assert got == want
    assert [r["values"][0] for r in got["rows"]] == ["2023", "2024", "Total"]


@pytest.mark.parametrize("wells", [
    [("Fields", "Region"), ("Fields", "Product"), ("Fields", "Amount")],
    [("Fields", "Region"), ("Fields", "Amount"), ("Fields", "Qty")],
    [("Fields", "Region"), ("Fields", sweep.MEASURE)],
    [("Fields", "Amount"), ("Fields", "Qty")],
])
def test_table_and_its_totals(pair, wells):
    def read(c):
        return (c.visualTableData("v"), c.visualTableTotals("v"))

    want, got = both(pair, "table", wells, read, props={"table_totals": True})
    assert got == want and got[0]["rows"]


def test_table_header_click_sorts_the_shown_rows(pair):
    _data, app, memory, store = pair
    got = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "table", [("Fields", "Product"), ("Fields", "Amount")])
        sweep.settle(app, controller, lambda c: c.visualTableData("v"))
        controller.toggleVisualTableSort("v", "Amount")
        controller.toggleVisualTableSort("v", "Amount")
        got.append(sweep.settle(app, controller, lambda c: c.visualTableData("v")))
    assert got[0] == got[1]
    numbers = [number(r["values"][1]) for r in got[1]["rows"]]
    assert numbers == sorted(numbers, reverse=True) and numbers


@pytest.mark.parametrize("vtype,wells", [
    ("card", [("Fields", "Amount"), ("Fields", "Qty")]),
    ("card", [("Fields", "Amount"), ("Fields", sweep.MEASURE)]),
    ("multiRowCard", [("Fields", "Region"), ("Fields", "Amount"), ("Fields", "Qty")]),
    ("multiRowCard", [("Fields", "Amount"), ("Fields", "Qty")]),
])
def test_cards_with_several_values(pair, vtype, wells):
    want, got = both(pair, vtype, wells, lambda c: c.visualCardData("v"))
    assert got == want


@pytest.mark.parametrize("how", ["average", "count"])
def test_card_tiles_take_an_aggregated_value_once(pair, how):
    want, got = both(pair, "card", [("Fields", "Amount"), ("Fields", "Qty")], lambda c: c.visualCardData("v"),
                     agg={("Fields", "Amount"): how})
    assert got == want


def test_a_table_of_20000_groups_shows_50_and_counts_all(tmp_path: Path):
    data = [["2024-01-01", f"R{i:05d}", "p", "c", "x", "1", "1", "1", "1.00", f"{i}.00", "TRUE"] for i in range(20_000)]
    app, _memory, store = sweep.build_controllers(tmp_path, data)
    sweep.add(store, "table", [("Fields", "Region"), ("Fields", "Amount")], props={"table_totals": True})
    got = sweep.settle(app, store, lambda c: (c.visualTableData("v"), c.visualTableTotals("v")))
    table, totals = got
    assert table["total_rows"] == 20_000
    assert [r["values"] for r in table["rows"]] == [[f"R{i:05d}", f"{i}"] for i in range(50)]
    assert number(totals["cells"][1]) == pytest.approx(sum(range(20_000)))


XY = [("X-axis", "Region"), ("Y-axis", "Amount")]


@pytest.mark.parametrize("vtype,wells", [
    ("waterfall", XY), ("treemap", XY),
    ("waterfall", XY + [("Breakdown", "Channel")]), ("treemap", XY + [("Legend", "Channel")]),
    ("treemap", [("Legend", "Region"), ("Y-axis", "Amount")]),
    ("waterfall", [("X-axis", "Region"), ("Y-axis", sweep.MEASURE), ("Breakdown", "Channel")]),
    ("pie", [("Legend", "Region"), ("Details", "Channel"), ("Y-axis", "Amount")]),
])
def test_waterfall_treemap_and_pie(pair, vtype, wells):
    want, got = both(pair, vtype, wells, lambda c: c.visualSeries("v"))
    assert got == want and got


@pytest.mark.parametrize("vtype,how", [("column", "sum"), ("line", "average"), ("column", "count")])
def test_small_multiples_panels(pair, vtype, how):
    want, got = both(pair, vtype, XY + [("Small multiples", "Channel")], lambda c: c.visualPanels("v"),
                     agg={("Y-axis", "Amount"): how})
    assert got == want
    amounts = defaultdict(list)
    for row in pair[0]:
        amounts[(row[COL["Channel"]], row[COL["Region"]])].append(Decimal(row[COL["Amount"]]))
    for panel in got["panels"]:
        for point in panel["series"]:
            values = amounts[(panel["label"], "" if point["label"] == "(Blank)" else point["label"])]
            plain = {"sum": sum(values), "count": len(values), "average": sum(values) / len(values)}[how]
            assert point["value"] == pytest.approx(float(plain))
    assert len(got["panels"]) == 3


def test_small_multiples_over_nine_and_a_combo(pair):
    want, got = both(pair, "column", [("X-axis", "Channel"), ("Y-axis", "Amount"), ("Small multiples", "Product")],
                     lambda c: c.visualPanels("v"))
    assert got == want and len(got["panels"]) == 9 and got["more"] == 3
    combo = [("X-axis", "Region"), ("Column Y-axis", "Amount"), ("Line Y-axis", "Qty"), ("Small multiples", "Channel")]
    want, got = both(pair, "lineClusteredColumn", combo, lambda c: c.visualPanels("v"))
    assert got == want


@pytest.mark.parametrize("wells", [
    [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")],
    [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Size", "Price"), ("Details", "Product"), ("Legend", "Channel")],
    [("X-axis", "Qty"), ("Y-axis", "Amount")],
])
def test_scatter(pair, wells):
    want, got = both(pair, "scatter", wells, lambda c: c.visualScatterData("v", False))
    assert got == want and got
    if len(wells) == 3 and wells[-1][0] == "Details":
        sums = defaultdict(Decimal)
        for row in pair[0]:
            sums[row[COL["Product"]]] += Decimal(row[COL["Amount"]])
        assert {p["label"]: p["y"] for p in got} == pytest.approx({k: float(v) for k, v in sums.items()})


@pytest.mark.parametrize("extra", [[], [("Size", "Amount")], [("Size", "Amount"), ("Legend", "Channel")]])
def test_map(pair, extra):
    wells = [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long")] + extra
    want, got = both(pair, "map", wells, lambda c: c.visualMapData("v", False))
    # the in-memory map adds Size as floats (drift in the 7th decimal); the store's exact sum is checked against Python
    assert got and [{**p, "size": round(p["size"], 4)} for p in got] == [{**p, "size": round(p["size"], 4)} for p in want]
    if extra == [("Size", "Amount")]:
        sums = defaultdict(Decimal)
        for row in pair[0]:
            sums[row[COL["City"]]] += Decimal(row[COL["Amount"]])
        assert {p["label"]: p["size"] for p in got} == {k: float(v) for k, v in sums.items()}


def test_scatter_panels(pair):
    wells = [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product"), ("Small multiples", "Channel")]
    want, got = both(pair, "scatter", wells, lambda c: c.visualPanels("v"))
    assert got == want and len(got["panels"]) == 3


def test_report_page_popup_calculates_then_shows_the_hovered_values(pair):
    data, app, memory, store = pair

    def setup(c):
        sweep.reset(c)
        sweep.add(c, "column", XY)
        c.add_page()
        sweep.add(c, "card", [("Fields", "Amount")], title="tip card")
        sweep.add(c, "column", [("X-axis", "Channel"), ("Y-axis", "Amount")], title="tip bars")
        c.setPageTooltip(True)
        name = c._active_page()["name"]
        c.setActivePage(0)
        c.selectVisual("v")
        c.set_visual_property("tooltip_type", "Report page")
        c.set_visual_property("tooltip_page", name)

    for controller in (memory, store):
        setup(controller)
    first = store.tooltipPageContent("v", "East")
    assert not first["ok"] and first["message"] == "Calculating..." and first["calculating"]
    got = sweep.settle(app, store, lambda c: c.tooltipPageContent("v", "East"))
    want = memory.tooltipPageContent("v", "East")
    assert got["ok"]
    assert [v.get("series") for v in got["visuals"]] == [v.get("series") for v in want["visuals"]]
    assert got["visuals"][0]["cardData"]["value"] == want["visuals"][0]["cardData"]["value"]
    total = sum(Decimal(r[COL["Amount"]]) for r in data if r[COL["Region"]] == "East")
    assert sum(p["value"] for p in got["visuals"][1]["series"]) == pytest.approx(float(total))
    other = sweep.settle(app, store, lambda c: c.tooltipPageContent("v", "West"))
    assert other["visuals"][0]["cardData"]["value"] != got["visuals"][0]["cardData"]["value"]


@pytest.mark.parametrize("wells,how", [
    ([("Value", "Amount")], {}),
    ([("Value", "Amount"), ("Maximum", "Qty"), ("Target", "Price")], {("Value", "Amount"): "average"}),
    ([("Value", sweep.MEASURE)], {}),
])
def test_gauge(pair, wells, how):
    want, got = both(pair, "gauge", wells, lambda c: c.visualGaugeData("v", False), agg=how)
    assert got["has_value"] and got == want


@pytest.mark.parametrize("wells", [
    [("Indicator", "Amount"), ("Trend axis", "Date")],
    [("Indicator", "Amount"), ("Trend axis", "Region"), ("Target goals", "Qty")],
    [("Indicator", sweep.MEASURE), ("Trend axis", "Date")],
])
def test_kpi(pair, wells):
    want, got = both(pair, "kpi", wells, lambda c: c.visualKpiData("v", False))
    assert got["has_value"] and got == want


def test_export_data_of_a_large_table_chart(pair, tmp_path: Path):
    """UX11.3 (part of OI-153): Export data reads the same getter as the chart."""
    data, app, _memory, store = pair
    sweep.reset(store)
    sweep.add(store, "column", XY)
    sweep.settle(app, store, lambda c: c.visualSeries("v"))
    target = tmp_path / "chart.csv"
    assert store.export_visual_data_path("v", target)
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    want = defaultdict(Decimal)
    for row in data:
        want[row[COL["Region"]]] += Decimal(row[COL["Amount"]])  # the CSV writes a blank member as an empty cell
    got = {line.split(",")[0]: float(line.split(",")[1]) for line in lines[1:]}
    assert got == pytest.approx({key: float(value) for key, value in want.items()})


def test_the_real_window_draws_each_visual_and_the_popup(tmp_path: Path):
    """PNGs of the real app on a large table (outside the repository)."""
    import test_ux8_tooltip_pages as ux85
    from PySide6.QtCore import QObject

    shots = ROOT.parent / "ux11_shots" / "ux11_3_png"
    shots.mkdir(parents=True, exist_ok=True)
    app, _memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    win = ux85._Win(store)
    visuals = {
        "matrix": ("matrix", MATRIX, SUBTOTALS),
        "table": ("table", [("Fields", "Region"), ("Fields", "Product"), ("Fields", "Amount")], None),
        "multirowcard": ("multiRowCard", [("Fields", "Region"), ("Fields", "Amount"), ("Fields", "Qty")], None),
        "panels": ("column", XY + [("Small multiples", "Channel")], None),
        "waterfall": ("waterfall", XY + [("Breakdown", "Channel")], None),
        "treemap": ("treemap", XY + [("Legend", "Channel")], None),
        "scatter": ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")], None),
        "map": ("map", [("Location", "City"), ("Latitude", "Lat"), ("Longitude", "Long"), ("Size", "Amount")], None),
    }
    for name, (vtype, wells, props) in visuals.items():
        sweep.reset(store)
        sweep.add(store, vtype, wells, props=props)
        win.settle(2.0)
        image = win.window.grabWindow()
        assert not image.isNull() and image.save(str(shots / f"{name}.png"))
    sweep.reset(store)
    sweep.add(store, "column", XY)
    store.add_page()
    sweep.add(store, "card", [("Fields", "Amount")], title="tip card")
    store.setPageTooltip(True)
    page = store._active_page()["name"]
    store.setActivePage(0)
    store.selectVisual("v")
    store.set_visual_property("tooltip_type", "Report page")
    store.set_visual_property("tooltip_page", page)
    win.settle(1.5)
    popup = win.window.findChild(QObject, "tooltipPopup")
    win.window.setProperty("tooltipHoverVisual", "v")
    win.window.setProperty("tooltipHoverLabel", "East")
    win.window.findChild(QObject, "tooltipDelay").setProperty("running", True)
    win.settle(2.5)
    assert popup.property("visible")
    content = popup.property("content")
    content = content.toVariant() if hasattr(content, "toVariant") else content
    assert content["ok"], content["message"]
    assert win.window.grabWindow().save(str(shots / "popup.png"))


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Product")]),
    ("map", [("Latitude", "Lat"), ("Longitude", "Long")]),
    ("multiRowCard", [("Fields", "Region"), ("Fields", "Amount")]),
    ("matrix", MATRIX), ("table", [("Fields", "Region"), ("Fields", "Amount")]),
])
def test_the_other_getters_of_a_card_say_nothing(pair, vtype, wells):
    """The chart card also asks for a series and an error message: neither may run a query or report a refusal."""
    _data, app, _memory, store = pair
    sweep.reset(store)
    sweep.add(store, vtype, wells)
    store._set_status("")
    assert sweep.settle(app, store, lambda c: (c.visualSeries("v"), c.visualErrorMessage("v"))) == ([], "")
    assert "not available" not in store.statusMessage and "not found" not in store.statusMessage


BLANK_WELLS = [
    ("card", [("Fields", "Region")], {("Fields", "Region"): "count"}),
    ("card", [("Fields", "Region"), ("Fields", "Amount")], {("Fields", "Region"): "count"}),
    ("multiRowCard", [("Fields", "Product"), ("Fields", "Region")], {("Fields", "Region"): "count"}),
    ("matrix", [("Rows", "Product"), ("Values", "Region")], {("Values", "Region"): "count"}),
    ("matrix", [("Rows", "Product"), ("Columns", "Channel"), ("Values", "Region")], {("Values", "Region"): "count"}),
    ("matrix", [("Rows", "Product"), ("Columns", "Channel"), ("Values", "Region")], {("Values", "Region"): "distinctcount"}),
    ("matrix", [("Rows", "Region"), ("Columns", "Channel"), ("Values", "Qty")], {("Values", "Qty"): "distinctcount"}),
    ("matrix", [("Rows", "Region"), ("Values", "Price")], {("Values", "Price"): "distinctcount"}),
    ("table", [("Fields", "Product"), ("Fields", "Region")], None),
    ("column", [("X-axis", "Product"), ("Y-axis", "Region")], {("Y-axis", "Region"): "count"}),
]


@pytest.mark.parametrize("vtype, wells, how", BLANK_WELLS)
def test_count_and_distinct_count_skip_blank_cells(pair, vtype, wells, how):
    getter = {"matrix": "visualMatrixData", "table": "visualTableData", "column": "visualSeries"}.get(vtype, "visualCardData")
    want, got = both(pair, vtype, wells, lambda c: getattr(c, getter)("v"), agg=how,
                     props=SUBTOTALS if vtype == "matrix" else None)
    assert got == want


def test_count_and_distinct_count_against_plain_python(pair):
    data = pair[0]
    filled = [r for r in data if r[COL["Region"]]]
    assert len(filled) < len(data)
    _want, card = both(pair, "card", [("Fields", "Region")], lambda c: c.visualCardData("v"),
                       agg={("Fields", "Region"): "count"})
    assert number(card["value"]) == len(filled)
    _want, matrix = both(pair, "matrix", [("Rows", "Product"), ("Values", "Region")],
                         lambda c: c.visualMatrixData("v"), agg={("Values", "Region"): "distinctcount"},
                         props=SUBTOTALS)
    assert number(matrix["rows"][-1]["values"][-1]) == len({r[COL["Region"]] for r in filled})
    for row in matrix["rows"][:-1]:
        members = {r[COL["Region"]] for r in filled if r[COL["Product"]] == row["values"][0]}
        assert number(row["values"][-1]) == len(members)


def test_a_setup_refusal_shows_its_words_in_the_matrix(pair):
    _data, app, _memory, store = pair
    sweep.reset(store)
    sweep.add(store, "matrix", [("Rows", "Region"), ("Values", "Channel")], agg={("Values", "Channel"): "max"})
    got = sweep.settle(app, store, lambda c: c.visualMatrixData("v"))
    words = store.visualErrorMessage("v")
    assert "not available on a large table" in words and got["error"] == words and not got["columns"]


@pytest.fixture(scope="module")
def spaced(tmp_path_factory: pytest.TempPathFactory):
    """A large table where some Region cells hold only white space."""
    data = sweep.rows()
    for index, row in enumerate(data):
        if index % 40 == 0:
            row[COL["Region"]] = "   "
    return (data, *sweep.build_controllers(tmp_path_factory.mktemp("ux113s"), data))


@pytest.mark.parametrize("column", ["Date", "Flag"])
def test_distinct_count_of_a_date_or_true_false_column(pair, column):
    want, got = both(pair, "matrix", [("Rows", "Region"), ("Columns", "Channel"), ("Values", column)],
                     lambda c: c.visualMatrixData("v"), agg={("Values", column): "distinctcount"}, props=SUBTOTALS)
    assert got == want
    data = pair[0]
    assert number(got["rows"][-1]["values"][-1]) == len({r[COL[column]] for r in data})
    for row in got["rows"][:-1]:
        members = [r for r in data if (r[COL["Region"]] or "(Blank)") == (row["values"][0] or "(Blank)")]
        assert number(row["values"][-1]) == len({r[COL[column]] for r in members})


@pytest.mark.parametrize("vtype, wells", [
    ("card", [("Fields", "Region")]),
    ("gauge", [("Value", "Region")]),
    ("column", [("X-axis", "Product"), ("Y-axis", "Region")]),
    ("matrix", [("Rows", "Product"), ("Values", "Region")]),
])
def test_count_skips_cells_of_only_white_space(spaced, vtype, wells):
    getter = {"matrix": "visualMatrixData", "column": "visualSeries", "gauge": "visualSeries"}.get(vtype, "visualCardData")
    how = {wells[-1]: "count"}
    want, got = both(spaced, vtype, wells, lambda c: getattr(c, getter)("v"), agg=how,
                     props=SUBTOTALS if vtype == "matrix" else None)
    assert got == want
    filled = sum(bool(r[COL["Region"]].strip()) for r in spaced[0])
    if vtype == "card":
        assert number(got["value"]) == filled
    if vtype == "matrix":
        assert number(got["rows"][-1]["values"][-1]) == filled
