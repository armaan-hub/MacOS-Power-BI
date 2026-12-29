"""UX30.B2 OI-192: a KPI and a multi-row card of a measure over the large table and a small one.
Expected values are plain Python over the rows: a filter and a group go from the small table to the large one only."""
from __future__ import annotations

from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from test_ux11_store_relationship import app  # noqa: F401
from test_ux29_a3_two_tables import amount, make, number

TEXT = "SUM(sales[Amount]) * 1000 + SUM(customers[Credit])"
MEASURE = "__dax_measure__:Mixed"


def credit(keep=lambda row: True) -> Decimal | None:
    found = [Decimal(row[4]) for row in star.CUSTOMERS[1:] if keep(row)]
    return sum(found) if found else None


def mixed(sales=lambda row: True, customers=lambda row: True) -> Decimal:
    return amount(sales) * 1000 + (credit(customers) or 0)


def channel(name):
    return lambda row: row[1] == name


def segment(name):
    return lambda row: star.by_segment(row) == name


@pytest.fixture(params=["memory-related", "large-related", "large-beside", "memory-beside"])
def model(request, app, tmp_path):  # noqa: F811
    size, link = request.param.split("-")
    controller = make(app, tmp_path, size, link == "related")
    controller.selectTable(star.table_source(controller, "sales"))
    assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
    yield size, link == "related", controller
    controller._close_project_store()


def rows(app, controller, title) -> dict:  # noqa: F811
    data = star.pump(app, controller, lambda c: c.visualCardData(title))
    assert data.get("kind") == "multiRow", data
    return {row["title"]: [number(cell["value"]) for cell in row["cells"]] for row in data["rows"]}


def trend(app, controller, title) -> dict:  # noqa: F811
    data = star.pump(app, controller, lambda c: c.visualKpiData(title))
    return {point["label"]: Decimal(str(point["value"])) for point in data["trend"]}


def test_a_kpi_and_a_multi_row_card_by_a_large_column(app, model, tmp_path):  # noqa: F811
    _size, _related, controller = model
    star.add(controller, "kpi", "k", [("Indicator", "sales", MEASURE), ("Trend axis", "sales", "Channel")])
    star.add(controller, "multiRowCard", "m", [("Fields", "sales", "Channel"), ("Fields", "sales", MEASURE)])
    star.add(controller, "multiRowCard", "n", [("Fields", "sales", MEASURE), ("Fields", "sales", "Amount")])
    want = {name: mixed(channel(name)) for name in ("Shop", "Web")}
    assert trend(app, controller, "k") == want
    assert rows(app, controller, "m") == {name: [value] for name, value in want.items()}
    assert rows(app, controller, "n") == {"": [mixed(), amount()]}
    assert controller.export_visual_data_path("k", tmp_path / "k.csv"), controller.statusMessage  # both parts in it
    text = (tmp_path / "k.csv").read_text(encoding="utf-8-sig")
    assert all(f"{name},{value}" in text for name, value in want.items()), text
    tiles = [("Fields", "sales", MEASURE), ("Fields", "sales", "Amount")]
    star.add(controller, "card", "t", tiles)
    data = star.pump(app, controller, lambda c: c.visualCardData("t"))
    assert data.get("kind") != "message" and f"{mixed():,}" in str(data), data


@pytest.mark.parametrize("table,column,picked", [("sales", "Channel", "Web"), ("customers", "Segment", "Retail")])
def test_picks_and_page_filters_on_each_table(app, model, table, column, picked):  # noqa: F811
    size, related, controller = model
    star.add(controller, "multiRowCard", "m", [("Fields", "sales", "Channel"), ("Fields", "sales", MEASURE)])
    star.add(controller, "slicer", "s", [("Fields", table, column)])
    star.pump(app, controller, lambda c: c.slicerItems("s", ""))
    controller.selectVisual("")

    def want() -> dict:
        out = {}
        for name in ("Shop", "Web"):
            if table == "sales":
                if name == picked:
                    out[name] = [mixed(channel(name))]
            elif related:
                out[name] = [mixed(lambda r, n=name: r[1] == n and segment("Retail")(r), lambda r: r[1] == "Retail")]
            else:
                out[name] = [mixed(channel(name), lambda r: r[1] == "Retail")]
        return out

    table_id = next(t["id"] for t in controller._project["model"]["tables"] if t["name"] == table)
    if size == "large" and table == "customers" and not related:  # refused in words; nothing moves
        controller.toggle_cross_filter("s", picked)
        assert "cannot be used on a large table" in controller.statusMessage, controller.statusMessage
        assert rows(app, controller, "m") == {name: [mixed(channel(name))] for name in ("Shop", "Web")}
        return
    controller.toggle_cross_filter("s", picked)
    assert rows(app, controller, "m") == want(), "pick"
    controller.toggle_cross_filter("s", picked)
    if size == "large" and table == "customers":
        assert not controller.addPageFilter(table_id, column, picked)
        return
    assert controller.addPageFilter(table_id, column, picked), controller.statusMessage
    assert rows(app, controller, "m") == want(), "page filter"


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_multi_row_card_by_a_small_column_has_both_parts_per_group(app, tmp_path, monkeypatch, size):  # noqa: F811
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, ["C8", "", "DE", "g", "7"], ["C9", "Ghost", "DE", "h", "9"]])
    controller = make(app, tmp_path, size, True)
    try:
        sales, customers = star.ids(controller)
        assert controller.create_measure("Big", "SUM(sales[Amount]) * 1000", home_table_id=sales), controller.statusMessage
        assert controller.create_measure("Little", "SUM(customers[Credit])", home_table_id=customers), controller.statusMessage
        assert controller.create_measure("Mixed", "[Big] + [Little]", home_table_id=sales), controller.statusMessage
        wells = [("Fields", "customers", "Segment"), ("Fields", "sales", MEASURE)]
        star.add(controller, "multiRowCard", "m", wells)
        found = rows(app, controller, "m")
        for name in ("Public", "Retail", "Trade"):
            assert found[name] == [mixed(segment(name), lambda r, n=name: r[1] == n)], name
        if size == "large":  # as a one-table measure: the groups of the large rows; no sales = no Ghost group
            unmatched = amount(segment("")) * 1000 + 7  # the unmatched sales and the customer with a blank Segment
            assert found["(Blank)"] == [unmatched]
            assert set(found) == {"Public", "Retail", "Trade", "(Blank)"}
            star.add(controller, "kpi", "k", [("Indicator", "sales", MEASURE), ("Trend axis", "customers", "Segment")])
            star.pump(app, controller, lambda c: c.visualKpiData("k"))
            assert "cannot be computed on a large table yet" in controller.visualErrorMessage("k")
    finally:
        controller._close_project_store()


def test_a_measure_of_one_table_does_not_ask_the_split(app, tmp_path, monkeypatch):  # noqa: F811
    controller = make(app, tmp_path, "large", True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("One", "SUM(sales[Amount])", home_table_id=star.ids(controller)[0])
        monkeypatch.setattr(controller, "_small_group_values", lambda *a: pytest.fail("split asked"))
        star.add(controller, "multiRowCard", "m", [("Fields", "sales", "Channel"), ("Fields", "sales", "__dax_measure__:One")])
        assert rows(app, controller, "m") == {name: [amount(channel(name))] for name in ("Shop", "Web")}
    finally:
        controller._close_project_store()
