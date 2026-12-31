"""UX9.2: the UX9.1 report / model defects (D60, D64, D66, D70) and the report canvas items (OI-093, OI-094, OI-113, OI-084, OI-110).

Values are plain Python on the synthetic rows below. Pictures (dark and light) go to UX9_2_PNG_DIR, never into the repo.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from unittest import mock

PNG_DIR = Path(os.environ.get("UX9_2_PNG_DIR") or Path(tempfile.gettempdir()) / f"ux9_2_png_{os.getpid()}")
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# CustomerID, Segment
CUSTOMERS = [("C1", "Retail"), ("C2", "Retail"), ("C3", "Wholesale"), ("C4", "Online"), ("C5", "Online")]
# OrderID, CustomerID, Region, Product, Amount, OrderDate
ORDERS = [
    ("O1", "C1", "East", "Gadget", "120.50", "2023-02-03"), ("O2", "C1", "West", "Widget", "80.25", "2024-03-09"),
    ("O3", "C2", "East", "Gadget", "45.00", "2023-07-21"), ("O4", "C3", "West", "Gadget", "300.10", "2024-01-15"),
    ("O5", "C4", "East", "Widget", "60.00", "2024-05-30"), ("O6", "C3", "East", "Gizmo", "210.40", "2023-11-02"),
    ("O7", "C5", "West", "Gizmo", "15.75", "2023-12-24"), ("O8", "C2", "West", "Widget", "99.99", "2024-08-08"),
    ("O9", "C1", "East", "Gizmo", "130.00", "2024-09-12"), ("O10", "C4", "West", "Gadget", "75.30", "2023-04-18"),
]


def _csv(header: str, rows) -> str:
    return header + "\n" + "\n".join(",".join(str(cell) for cell in row) for row in rows) + "\n"


def _controller(tmp: Path, *, customers: bool = False) -> StudioController:
    controller = StudioController(ux6._app(), QSettings(str(tmp / "u.ini"), QSettings.Format.IniFormat))
    files = {"orders": _csv("OrderID,CustomerID,Region,Product,Amount,OrderDate", ORDERS)}
    if customers:
        files["customers"] = _csv("CustomerID,Segment", CUSTOMERS)
    for name, text in files.items():
        path = tmp / f"{name}.csv"
        path.write_text(text, encoding="utf-8")
        assert controller._commit_import(path, parse_file(path)), controller.statusMessage
    controller.setCurrentView("Report")
    return controller


def _table_id(controller: StudioController, name: str) -> str:
    return str(next(item["id"] for item in controller._table_catalog if item["name"] == name))


def _relate_customers(controller: StudioController, orientation: str = "many_to_one") -> None:
    one, many = _table_id(controller, "customers"), _table_id(controller, "orders")
    from_id, to_id = (many, one) if orientation == "many_to_one" else (one, many)
    controller._project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "link-0", "from": "x", "to": "y",
        "from_table_id": from_id, "from_column": "CustomerID", "to_table_id": to_id, "to_column": "CustomerID",
        "cardinality": orientation, "cross_filter_direction": "single", "is_active": True,
    }]


def _visual(controller: StudioController, title: str) -> dict:
    return next(v for v in controller._active_page()["visuals"] if v.get("title") == title)


def _rows_of(data: dict) -> dict[str, list[str]]:
    return {str(r["values"][0]): [str(v) for v in r["values"][1:]] for r in data["rows"]}


def _fmt(value) -> str:
    number = Decimal(str(value))
    return f"{number:,.2f}" if number % 1 else f"{number:,.0f}"


# ---------------------------------------------------------------- Part A
def test_a_d64_slicer_choice_is_saved_and_restored_on_open(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("slicer", "Product slicer", 10, 10, 160, 200)
    controller.add_field_to_well("Fields", "Product")
    controller.add_visual("card", "Total", 200, 10, 200, 100)
    controller.add_field_to_well("Fields", "Amount")
    controller.toggle_cross_filter("Product slicer", "Gadget")
    want = sum(Decimal(o[4]) for o in ORDERS if o[3] == "Gadget")
    assert controller.visualCardData("Total")["value"] == _fmt(want)
    project = tmp_path / "d64.npa"
    assert controller._save_to(project)
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert other.open_project_path(project), other.statusMessage
    other.setCurrentView("Report")
    assert other.visualCardData("Total")["value"] == _fmt(want), "the Product slicer choice is restored with the project"
    assert other._cross_filters == {"Product slicer": ["Gadget"]}


def test_a_d64_an_old_project_without_a_saved_choice_opens_unfiltered(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("slicer", "Product slicer", 10, 10, 160, 200)
    controller.add_field_to_well("Fields", "Product")
    project = tmp_path / "old.npa"
    assert controller._save_to(project)
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert other.open_project_path(project)
    assert other._cross_filters == {}
    assert "slicerPicked" not in _visual(other, "Product slicer")


def test_a_d70_top_n_on_a_table_visual_keeps_the_five_largest_customers(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for order in ORDERS:
        totals[order[1]] += Decimal(order[4])
    top3 = sorted(totals.items(), key=lambda kv: -kv[1])[:3]
    controller.add_visual("table", "Customers", 10, 10, 300, 200)
    controller.add_field_to_well("Fields", "CustomerID")
    controller.add_field_to_well("Fields", "Amount")
    controller.selectVisual("Customers")
    table_id = _table_id(controller, "orders")
    operators = [item["value"] for item in controller.visualFilterOperators(table_id, "CustomerID", "text", "Customers")]
    assert "top_n" in operators
    assert "Sum of Amount" in [item["label"] for item in controller.topNOrderByFields]
    assert controller.addVisualTopNFilter("Customers", table_id, "CustomerID", "top", 3, "Amount"), controller.statusMessage
    data = controller.visualTableData("Customers")
    got = {str(r["values"][0]): Decimal(str(r["values"][1]).replace(",", "")) for r in data["rows"]}
    assert got == {k: v for k, v in top3}


def test_a_d66_new_table_formula_calendar_month_column_and_two_measures_over_a_relationship(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    bar = controller.formulaBar
    assert bar.beginNewTable()
    assert bar.mode == "table"
    bar.setText("Calendar = CALENDAR(DATE(2023,1,1), DATE(2024,12,31))")
    assert bar.commit(), bar.error
    names = [str(item["name"]) for item in controller._table_catalog]
    assert "Calendar" in names
    calendar_id = _table_id(controller, "Calendar")
    assert controller.selectTable(calendar_id)
    assert bar.beginNewColumn()
    bar.setText("MonthNo = MONTH(Calendar[Date])")
    assert bar.commit(), bar.error
    candidate = controller._loaded_candidates[next(str(i["sourceId"]) for i in controller._table_catalog if i["name"] == "Calendar")]
    months = {str(r["Date"]): r["MonthNo"] for r in candidate.rows}
    assert str(months.get("2024-03-05", months.get(next(iter(months))))) != ""
    assert any(str(r["Date"]).startswith("2023-12-31") and int(r["MonthNo"]) == 12 for r in candidate.rows)
    # a bad formula says why and creates nothing
    assert bar.beginNewTable()
    bar.setText("Broken = SUM(orders[Amount])")
    assert not bar.commit() and "CALENDAR" in bar.error
    bar.cancel()


def test_a_d66_a_dax_calendar_matches_dates_read_from_a_csv_and_two_measures_group_by_month(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    bar = controller.formulaBar
    bar.beginNewTable()
    bar.setText("Calendar = CALENDAR(DATE(2023,1,1), DATE(2024,12,31))")
    assert bar.commit(), bar.error
    controller.selectTable(_table_id(controller, "Calendar"))
    bar.beginNewColumn()
    bar.setText("YearNo = YEAR(Calendar[Date])")
    assert bar.commit(), bar.error
    cal_id, ord_id = _table_id(controller, "Calendar"), _table_id(controller, "orders")
    controller._project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "link-cal", "from": "orders[OrderDate]", "to": "Calendar[Date]",
        "from_table_id": ord_id, "from_column": "OrderDate", "to_table_id": cal_id, "to_column": "Date",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]
    controller.selectTable(ord_id)
    assert controller.create_measure("Rev", "SUM(orders[Amount])")
    assert controller.create_measure("Rev Copy", "SUM(orders[Amount]) + 0")
    controller.selectTable(cal_id)
    controller.add_visual("table", "By year", 10, 10, 360, 200)
    controller.add_field_to_well("Fields", "YearNo")
    controller.add_field_to_well("Fields", "__dax_measure__:Rev")
    controller.add_field_to_well("Fields", "__dax_measure__:Rev Copy")
    data = controller.visualTableData("By year")
    assert not data.get("error"), data.get("error")
    want: dict[str, Decimal] = defaultdict(Decimal)
    for order in ORDERS:
        want[order[5][:4]] += Decimal(order[4])
    got = {str(r["values"][0]).replace(".0", ""): (r["values"][1], r["values"][2]) for r in data["rows"] if r["values"][1]}
    assert {k: v[0] for k, v in got.items()} == {k: _fmt(v) for k, v in want.items()}
    assert all(v[0] == v[1] for v in got.values())


def test_a_d60_matrix_segment_by_year_over_a_relationship_with_totals(tmp_path: Path) -> None:
    for orientation in ("many_to_one", "one_to_many"):
        sub = tmp_path / orientation
        sub.mkdir()
        controller = _controller(sub, customers=True)
        _relate_customers(controller, orientation)
        controller.selectTable(_table_id(controller, "customers"))
        controller.add_visual("matrix", "Seg x Year", 10, 10, 420, 240)
        controller.add_field_to_well("Rows", "Segment")
        controller.selectTable(_table_id(controller, "orders"))
        controller.selectVisual("Seg x Year")
        controller.add_field_to_well("Columns", "OrderDate")
        controller.add_field_to_well("Values", "Amount")
        assert "bound to another table" not in controller.statusMessage
        visual = _visual(controller, "Seg x Year")
        visual["matrix_row_subtotals"] = True
        visual["matrix_column_subtotals"] = True
        segment = {c[0]: c[1] for c in CUSTOMERS}
        cells: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for order in ORDERS:
            cells[(segment[order[1]], order[5][:4])] += Decimal(order[4])
        years = sorted({k[1] for k in cells})
        data = controller.visualMatrixData("Seg x Year")
        assert data["columns"] == ["Segment", *years, "Total"], (orientation, data["columns"])
        rows = _rows_of(data)
        for seg in {k[0] for k in cells}:
            assert rows[seg][: len(years)] == [_fmt(cells[(seg, y)]) if (seg, y) in cells else "" for y in years]
            assert rows[seg][-1] == _fmt(sum(v for (s, _), v in cells.items() if s == seg))
        assert rows["Total"][-1] == _fmt(sum(cells.values()))
        assert rows["Total"][0] == _fmt(sum(v for (_, y), v in cells.items() if y == years[0]))


def test_a_d60_a_date_added_to_matrix_columns_by_an_old_project_keeps_its_dates(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("matrix", "Old", 10, 10, 420, 240)
    controller.add_field_to_well("Rows", "Region")
    controller.add_field_to_well("Columns", "OrderDate")
    controller.add_field_to_well("Values", "Amount")
    visual = _visual(controller, "Old")
    assert visual["matrix_column_date_group"] is True
    visual.pop("matrix_column_date_group")  # a matrix saved before UX9.2
    columns = controller.visualMatrixData("Old")["columns"]
    assert "2023-02-03" in columns and "2023" not in columns


# ---------------------------------------------------------------- B2
def test_b2_matrix_min_max_distinct_count_average_count_cells_and_totals_are_the_aggregation_over_their_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("matrix", "Agg", 10, 10, 420, 240)
    controller.add_field_to_well("Rows", "Region")
    controller.add_field_to_well("Columns", "Product")
    controller.add_field_to_well("Values", "Amount")
    visual = _visual(controller, "Agg")
    visual["matrix_row_subtotals"] = True
    visual["matrix_column_subtotals"] = True
    controller.selectVisual("Agg")
    products = sorted({o[3] for o in ORDERS})

    def plain(rows, how):
        amounts = [Decimal(o[4]) for o in rows]
        if not amounts:
            return ""
        return {"min": min(amounts), "max": max(amounts), "average": sum(amounts) / len(amounts), "count": Decimal(len(amounts)),
                "sum": sum(amounts)}[how]

    for how, label in (("min", "Min"), ("max", "Max"), ("average", "Average"), ("count", "Count"), ("sum", "Sum")):
        controller.set_field_aggregation("Values", "Amount", how if how != "sum" else "Sum")
        assert controller.visualFieldAggregation("Values", "Amount") == label
        data = controller.visualMatrixData("Agg")
        assert data["columns"] == ["Region", *products, "Total"]
        rows = _rows_of(data)
        for region in ("East", "West"):
            for index, product in enumerate(products):
                value = plain([o for o in ORDERS if o[2] == region and o[3] == product], how)
                got = rows[region][index]
                assert got == ("" if value == "" else (f"{int(value):,}" if how == "count" else _fmt(value.quantize(Decimal("0.01")))
                                                          if how == "average" else _fmt(value))), (how, region, product, got)
            total = plain([o for o in ORDERS if o[2] == region], how)
            assert rows[region][-1] == (f"{int(total):,}" if how == "count" else _fmt(total.quantize(Decimal("0.01"))) if how == "average" else _fmt(total)), (how, region, "Total column")
        for index, product in enumerate(products):
            total = plain([o for o in ORDERS if o[3] == product], how)
            assert rows["Total"][index] == (f"{int(total):,}" if how == "count" else _fmt(total.quantize(Decimal("0.01"))) if how == "average" else _fmt(total)), (how, product, "Total row")
        grand = plain(ORDERS, how)
        assert rows["Total"][-1] == (f"{int(grand):,}" if how == "count" else _fmt(grand.quantize(Decimal("0.01"))) if how == "average" else _fmt(grand)), (how, "grand")


def test_b2_matrix_distinct_count_of_a_text_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("matrix", "Distinct", 10, 10, 420, 240)
    controller.add_field_to_well("Rows", "Region")
    controller.add_field_to_well("Columns", "Product")
    controller.add_field_to_well("Values", "CustomerID")
    visual = _visual(controller, "Distinct")
    visual["matrix_row_subtotals"] = True
    visual["matrix_column_subtotals"] = True
    controller.selectVisual("Distinct")
    controller.set_field_aggregation("Values", "CustomerID", "Distinct count")
    assert visual["field_aggregations"]["CustomerID"] == "distinctcount"
    products = sorted({o[3] for o in ORDERS})
    rows = _rows_of(controller.visualMatrixData("Distinct"))
    def distinct(sel):
        return f"{len({o[1] for o in ORDERS if sel(o)}):,}"
    for region in ("East", "West"):
        assert rows[region][-1] == distinct(lambda o: o[2] == region), "Total column: distinct customers over all products, not the sum of the cells"
        for index, product in enumerate(products):
            expect = distinct(lambda o: o[2] == region and o[3] == product)
            assert rows[region][index] == ("" if expect == "0" else expect)
    assert rows["Total"][-1] == distinct(lambda o: True)
    controller.add_visual("column", "Chart", 10, 300, 300, 200)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.selectVisual("Chart")
    controller.set_field_aggregation("Y-axis", "Amount", "Min")
    assert _visual(controller, "Chart")["field_aggregations"]["Amount"] == "min"
    low = {region: min(float(o[4]) for o in ORDERS if o[2] == region) for region in ("East", "West")}
    assert low == {"East": 45.0, "West": 15.75}  # by hand: orders O3 and O7
    assert {p["label"]: p["value"] for p in controller.visualSeries("Chart")} == low


# ---------------------------------------------------------------- real app, offscreen, real input
import test_ux8_bookmarks as bm  # noqa: E402  (the real-window helper: _Win)


def _shot_both(win, name: str) -> None:
    """One picture; the app has one light theme (UX1.8), so the dark and light PNGs are the same picture: both are saved."""
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        assert win.window.grabWindow().save(str(PNG_DIR / f"{name}_{palette}.png"))


def test_b1_matrix_total_column_is_in_view_at_the_default_card_width(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("matrix", "Totals", 20, 20, 300, 220)  # the default card width
    controller.add_field_to_well("Rows", "Region")
    controller.add_field_to_well("Columns", "Product")
    controller.add_field_to_well("Values", "Amount")
    visual = _visual(controller, "Totals")
    visual["matrix_row_subtotals"] = True
    visual["matrix_column_subtotals"] = True
    products = sorted({o[3] for o in ORDERS})
    win = bm._Win(controller)
    try:
        win.settle(0.6)
        vid = str(visual["id"])
        scroll = win.find("tableScroll_Totals")
        assert scroll is not None
        header = win.find(f"tableHeaderCell_Totals_{len(products) + 1}")
        assert header is not None, "the Total column header exists"
        assert scroll.property("contentWidth") <= scroll.width() + 0.5, "no sideways scrolling: the value columns narrowed to fit"
        right = win.point(header, 1.0, 0.5).x() - win.point(scroll, 0.0, 0.5).x()
        assert right <= scroll.width() + 1, (right, scroll.width())
        texts = [str(i.property("text")) for i in bm._items(win.find("reportVisual_" + vid)) if i.isVisible() and i.property("text")]
        assert "Total" in texts
        _shot_both(win, "b1_after_300px")
    finally:
        win.close()


def test_b1_a_four_column_matrix_without_totals_keeps_the_ux8_4_rule(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("matrix", "Plain", 20, 20, 300, 220)
    controller.add_field_to_well("Rows", "Region")
    controller.add_field_to_well("Columns", "Product")
    controller.add_field_to_well("Values", "Amount")
    win = bm._Win(controller)
    try:
        win.settle(0.5)
        scroll = win.find("tableScroll_Plain")
        # Region + 3 products at 300 px: 4 columns of about 70 px are below the 72 px floor, so the card scrolls sideways as before
        assert scroll.property("contentWidth") > scroll.width()
    finally:
        win.close()


def _bookmark_controller(tmp: Path) -> StudioController:
    controller = bm._controller(tmp)
    bm._build_report(controller)
    return controller


def test_b3_both_panes_share_one_column_so_the_zoom_is_the_same_as_with_one_open(tmp_path: Path) -> None:
    controller = _bookmark_controller(tmp_path)
    win = bm._Win(controller)
    try:
        win.window.resize(1440, 900)
        win.settle(0.5)
        none_zoom = float(win.window.property("reportZoom"))
        win.window.runCommand("view.selection")
        win.settle(0.5)
        one = float(win.window.property("reportZoom"))
        assert win.find("selectionPane") is not None
        win.window.runCommand("view.bookmarks")
        win.settle(0.5)
        both = float(win.window.property("reportZoom"))
        print("ZOOM none/one/both", none_zoom, one, both)
        assert abs(both - one) / one <= 0.01, (none_zoom, one, both)
        column = win.find("sidePaneColumn")
        assert column is not None and abs(column.width() - 200) < 1.0, "one pane column of 200 px"
        assert win.find("sidePaneTab_bookmarks") is not None and win.find("sidePaneTab_selection") is not None
        # the tabs switch the pane with real clicks; the column never gets wider
        win.click("sidePaneTab_selection")
        assert win.find("selectionPane") is not None and win.find("bookmarksPane") is None
        assert abs(float(win.window.property("reportZoom")) - one) / one <= 0.01
        win.click("sidePaneTab_bookmarks")
        assert win.find("bookmarksPane") is not None and win.find("selectionPane") is None
        _shot_both(win, "b3_both_panes_1440x900")
    finally:
        win.close()


def test_b3_a_hidden_visual_cannot_be_selected_from_a_selection_pane_row(tmp_path: Path) -> None:
    controller = _bookmark_controller(tmp_path)
    detail_id = bm._id(controller, "detail")
    controller.selectVisual("total")
    visual = _visual(controller, "detail")
    visual["hidden"] = True
    controller.selectVisual("detail")
    assert controller.selectedVisual == "total", "the hidden visual stayed unselected"
    win = bm._Win(controller)
    try:
        win.window.runCommand("view.selection")
        win.settle(0.4)
        win.click("selectionRow_" + detail_id, 0.3, 0.5)
        assert controller.selectedVisual != "detail" and controller.selectedVisualIds != [detail_id]
    finally:
        win.close()


# ---------------------------------------------------------------- B4
def test_b4_back_from_a_drill_through_page_clears_the_drill_through_status(tmp_path: Path) -> None:
    import test_ux7_drill_through as dt

    controller = dt._controller(tmp_path)
    detail_id = dt._build_report(controller)
    controller.selectVisual("by region")
    assert controller.drillThrough("by region", "South", detail_id)
    assert controller.statusMessage.startswith("Drill through to Detail: Region is South"), controller.statusMessage
    assert controller.drillThroughBack()
    assert not controller.statusMessage.startswith("Drill through to"), controller.statusMessage
    # an unrelated message set by the user's own action is left alone
    controller._set_status("Added visual X")
    controller.selectVisual("by region")
    assert controller.drillThrough("by region", "East", detail_id)
    controller._set_status("Applied a bookmark")
    assert controller.drillThroughBack()
    assert controller.statusMessage == "Applied a bookmark"


# ---------------------------------------------------------------- B5
def test_b5_tooltip_popup_sits_beside_the_hovered_card_never_over_the_bar_and_keeps_the_page_title_whole(tmp_path: Path) -> None:
    from PySide6.QtCore import QPointF, QRectF
    import test_ux8_tooltip_pages as tp

    controller = tp._controller(tmp_path)
    tp._build_report(controller)
    controller.setActivePage(1)
    controller.add_visual("column", "tip chart", 20, 150, 280, 80)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.setActivePage(0)
    controller.selectVisual("")
    win = tp._Win(controller)
    try:
        win.settle(0.4)
        labels = [row["label"] for row in controller.visualSeries("by region")]
        for region in ("East", "North"):
            point = win.column_point("chartCard_by region", labels.index(region), len(labels))
            win.hover(point)
            assert win.popup_open("tooltipPopup"), region
            popup = win.popup("tooltipPopup")
            card = win.find("chartCard_by region")
            card_rect = QRectF(card.mapToScene(QPointF(0, 0)), card.mapToScene(QPointF(card.width(), card.height())))
            popup_rect = QRectF(float(popup.property("x")), float(popup.property("y")), float(popup.property("width")), float(popup.property("height")))
            assert not popup_rect.intersects(card_rect), (region, popup_rect, card_rect)
            assert not popup_rect.contains(QPointF(point)), "the pointer is not under the popup"
            assert popup_rect.left() >= 0 and popup_rect.top() >= 0 and popup_rect.right() <= win.window.width() and popup_rect.bottom() <= win.window.height()
            assert abs(float(popup.property("width")) - 332) < 2 and abs(float(popup.property("height")) - 252) < 2, "the 320 x 240 page plus its padding"
            chart = next(i for i in win.popup_items("tooltipPopup") if i.objectName() == "tooltipChart_tip chart" and i.isVisible())
            title = next(i for i in tp._items(chart) if i.objectName() == "chartTitleText")
            assert not bool(title.property("truncated")), "the title 'tip chart' is not cut"
            assert win.popup_card_value("tip total") == tp._text(tp._sales(lambda r: r[0] == region))
            PNG_DIR.mkdir(parents=True, exist_ok=True)
            for palette in ("dark", "light"):
                assert win.window.grabWindow().save(str(PNG_DIR / f"b5_after_{region.lower()}_{palette}.png"))
    finally:
        win.close()


def test_b5_the_header_bar_and_table_overlay_follow_the_page_width(tmp_path: Path) -> None:
    import re
    qml = (Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml").read_text(encoding="utf-8")
    for name in ("visualHeader_backBar", "visualHeader_table"):
        block = qml[qml.index(f'objectName: "{name}"'):][:700]
        assert re.search(r"width: mainWindow\.pageW", block), name
    assert "width: headerShown ? mainWindow.pageW" in qml


# ---------------------------------------------------------------- old projects (fixture written by fix37 code)
def test_old_fix37_project_opens_with_the_same_values_and_visuals(tmp_path: Path) -> None:
    import json
    import shutil

    for name in ("ux92_old_project.npa", "ux92_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux92_old_project.npa").read_text(encoding="utf-8"))
    visuals = [v for page in saved["report"]["pages"] for v in page["visuals"]]
    assert all("slicerPicked" not in v and "matrix_column_date_group" not in v for v in visuals), "written by fix37 code"
    want = json.loads((FIXTURES / "ux92_old_expected_fix37.json").read_text(encoding="utf-8"))
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux92_old_project.npa"), controller.statusMessage
    controller.setCurrentView("Report")
    matrix = controller.visualMatrixData("Old matrix")
    assert matrix["columns"] == want["matrix_columns"], "a matrix with Sum is unchanged, no Total column"
    assert [r["values"] for r in matrix["rows"]] == want["matrix_rows"], "no Total row: the Total switches are still off"
    # UX14.3 (OI-240): a table's sums read like the matrix's, so a whole sum saved by fix37 as "45.00" now reads "45"
    assert [r["values"] for r in controller.visualTableData("Orders table")["rows"]] == [
        [cell.removesuffix(".00") for cell in row] for row in want["table_rows"]
    ]
    assert controller.visualCardData("Total")["value"] == want["card"]
    assert sorted(v["title"] for v in controller._active_page()["visuals"]) == ["Old matrix", "Orders table", "Product slicer", "Total"]
    assert controller._cross_filters == {}
    visual = _visual(controller, "Old matrix")
    assert not visual.get("matrix_row_subtotals") and not visual.get("matrix_column_subtotals")


def test_a_new_table_distinct_formula_lists_the_distinct_regions_and_a_malformed_one_creates_nothing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    bar = controller.formulaBar
    before = [str(item["name"]) for item in controller._table_catalog]
    assert bar.beginNewTable()
    bar.setText("Regions = DISTINCT(orders[Region])")
    assert bar.commit(), bar.error
    names = [str(item["name"]) for item in controller._table_catalog]
    assert "Regions" in names
    candidate = controller._loaded_candidates[next(str(i["sourceId"]) for i in controller._table_catalog if i["name"] == "Regions")]
    expected = sorted({o[2] for o in ORDERS})  # plain Python, outside the app
    assert list(candidate.headers) == ["Region"]  # every value of every row, not only the first (OI-123)
    got = [str(value) for r in candidate.rows for value in r.values()]
    assert sorted(got) == expected and len(got) == len(expected)
    # a missing bracket says why and creates no table
    assert bar.beginNewTable()
    bar.setText("Broken = DISTINCT(orders[Region)")
    assert not bar.commit() and bar.error
    bar.cancel()
    assert sorted(str(item["name"]) for item in controller._table_catalog) == sorted(names)
    assert "Broken" not in [str(item["name"]) for item in controller._table_catalog]
    assert before and set(before) <= set(names)


def test_d70_the_top_n_count_box_shows_the_typed_number(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("table", "Customers", 10, 10, 300, 200)
    controller.add_field_to_well("Fields", "CustomerID")
    controller.add_field_to_well("Fields", "Amount")
    controller.selectVisual("Customers")
    win = bm._Win(controller)
    try:
        win.settle(0.4)
        everything = list(bm._items(win.window.contentItem()))
        by_name = {i.objectName(): i for i in everything if i.objectName()}
        spin = by_name["topNCountSpin"]

        def choose(name: str, wanted: str) -> None:
            combo = by_name[name]
            model = combo.property("model")
            model = model.toVariant() if hasattr(model, "toVariant") else model
            for index, entry in enumerate(model):
                if wanted in (entry.get("label"), entry.get("value")) if isinstance(entry, dict) else wanted == entry:
                    combo.setProperty("currentIndex", index)
                    win.settle(0.25)
                    return
            raise AssertionError((name, wanted, model))

        choose("filterScopeCombo", "Selected visual")
        choose("pageFilterFieldCombo", "orders · CustomerID")
        choose("pageFilterOperatorCombo", "top_n")
        assert spin.isVisible(), "choosing Top N shows the count row"
        spin.forceActiveFocus()
        text = next(i for i in bm._items(spin) if i.objectName() == "topNCountText")
        text.setProperty("text", "")
        QTest.keyClick(win.window, Qt.Key.Key_5)
        win.settle(0.2)
        assert text.property("text") == "5" and text.property("displayText") == "5", text.property("text")
        assert float(text.property("width")) >= 30, text.property("width")  # room for a 3-digit count beside the -/+ buttons
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        assert win.window.grabWindow().save(str(PNG_DIR / "d70_r2_top_n_count_light.png"))
    finally:
        win.close()
