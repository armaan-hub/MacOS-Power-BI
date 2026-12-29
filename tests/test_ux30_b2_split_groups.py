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
        assert found["Ghost"] == [Decimal(9)]  # a group only the small table has: its large part is blank
        assert set(found) == {"Public", "Retail", "Trade", "Ghost", "(Blank)"}
        if size == "large":  # unmatched sales and the customer whose Segment is blank (memory leaves that 7 out)
            assert found["(Blank)"] == [amount(segment("")) * 1000 + 7]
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


CHARTS = ["column", "bar", "line", "area", "pie", "donut", "funnel", "treemap", "waterfall", "ribbon", "stackedBar",
          "stackedColumn", "stackedArea", "bar100", "column100", "area100"]


def well(kind) -> str:
    return "Legend" if kind in ("pie", "donut") else "X-axis"


def points(app, controller, title) -> dict:  # noqa: F811
    found = star.pump(app, controller, lambda c: c.visualSeries(title))
    return {p["label"] or "(Blank)": Decimal(str(p["value"])) for p in found}


def by_segment_of(sales=lambda row: True, names=("Public", "Retail", "Trade", "")) -> dict:
    return {
        name or "(Blank)": mixed(lambda r, n=name: sales(r) and segment(n)(r), lambda r, n=name: bool(n) and r[1] == n)
        for name in names
    }


@pytest.mark.parametrize("size", ["memory", "large"])
def test_charts_with_one_category(app, tmp_path, size):  # noqa: F811
    controller = make(app, tmp_path, size, True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        for kind in CHARTS:
            for table, column in (("sales", "Channel"), ("customers", "Segment")):
                title = f"{kind} {column}"
                star.add(controller, kind, title, [(well(kind), table, column), ("Y-axis", "sales", MEASURE)])
                want = by_segment_of() if column == "Segment" else {n: mixed(channel(n)) for n in ("Shop", "Web")}
                assert points(app, controller, title) == want, (title, controller.visualErrorMessage(title))
        assert controller.export_visual_data_path("column Segment", tmp_path / "c.csv"), controller.statusMessage
        text = (tmp_path / "c.csv").read_text(encoding="utf-8-sig")
        assert all(str(value) in text for value in by_segment_of().values()), text
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_pick_on_each_table_filters_a_chart(app, tmp_path, size):  # noqa: F811
    controller = make(app, tmp_path, size, True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        star.add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", MEASURE)])
        star.add(controller, "column", "g", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", MEASURE)])
        for title, table, column, picked in (("small", "customers", "Segment", "Retail"), ("large", "sales", "Channel", "Web")):
            star.add(controller, "slicer", title, [("Fields", table, column)])
            star.pump(app, controller, lambda c, t=title: c.slicerItems(t, ""))
            controller.selectVisual("")
            controller.toggle_cross_filter(title, picked)
            if table == "customers":
                assert points(app, controller, "c") == {
                    n: mixed(lambda r, n=n: r[1] == n and segment("Retail")(r), lambda r: r[1] == "Retail") for n in ("Shop", "Web")}
                assert points(app, controller, "g") == {"Retail": mixed(segment("Retail"), lambda r: r[1] == "Retail")}
            else:  # the large table never filters the small one
                assert points(app, controller, "c") == {"Web": mixed(channel("Web"))}
                assert points(app, controller, "g") == by_segment_of(channel("Web"))
            controller.toggle_cross_filter(title, picked)
    finally:
        controller._close_project_store()


def test_a_chart_with_a_legend_keeps_the_refusal_in_words(app, tmp_path):  # noqa: F811
    controller = make(app, tmp_path, "large", True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        star.add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Legend", "customers", "Segment")])
        controller.selectVisual("c")
        controller.add_field_to_well("Y-axis", MEASURE)
        assert "beside the large table" in controller.statusMessage, controller.statusMessage
    finally:
        controller._close_project_store()


def number_or_text(text):
    try:
        return number(text)
    except ArithmeticError:
        return text or "(Blank)"


def grid(app, controller, title, read="visualMatrixData") -> dict:  # noqa: F811
    data = star.pump(app, controller, lambda c: getattr(c, read)(title))
    assert not data.get("error"), data
    names = data["columns"]
    out = {}
    for row in data["rows"]:
        cells = [number_or_text(value) for value in row["values"]]
        labels = 2 if len(names) > 1 and names[1] == "Segment" else 1
        out[tuple("(Blank)" if c == "(null)" else c for c in cells[:labels])] = dict(zip(
            ("(Blank)" if n in ("", "(null)") else n for n in names[labels:]), cells[labels:]))
    return out


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_table_and_a_matrix_with_totals(app, tmp_path, size):  # noqa: F811
    controller = make(app, tmp_path, size, True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        totals = {"matrix_row_subtotals": True, "matrix_column_subtotals": True}
        by_segment = {**by_segment_of(), "Total": mixed()}
        channels = ("Shop", "Web")

        def cell(name, part):  # one Channel x Segment cell; "Total" leaves that side open
            sales = lambda r: (name == "Total" or r[1] == name) and (part == "Total" or segment("" if part == "(Blank)" else part)(r))
            small = (lambda r: True) if part == "Total" else (lambda r: r[1] == part)
            return mixed(sales, small)

        star.add(controller, "matrix", "m", [("Rows", "customers", "Segment"), ("Values", "sales", MEASURE)], **totals)
        assert grid(app, controller, "m") == {(name,): {"Mixed": value} for name, value in by_segment.items()
                                              if size == "large" or name != "(Blank)"}  # memory lists no Blank row here
        star.add(controller, "matrix", "x", [("Rows", "sales", "Channel"), ("Columns", "customers", "Segment"),
                                             ("Values", "sales", MEASURE)], **totals)
        parts = ("Public", "Retail", "Trade", "(Blank)", "Total")
        assert grid(app, controller, "x") == {
            (name,): {part: cell(name, part) for part in parts} for name in (*channels, "Total")}
        controller.selectTable(star.table_source(controller, "sales"))
        star.add(controller, "table", "t", [("Fields", "sales", "Channel"), ("Fields", "sales", MEASURE)])
        assert grid(app, controller, "t", "visualTableData") == {(name,): {"Mixed": cell(name, "Total")} for name in channels}
        assert f"{mixed():,}" in str(star.pump(app, controller, lambda c: c.visualTableTotals("t")))
        if size == "large":  # memory refuses a related column of this Table (the fact has blank keys): plain Python decides
            controller.selectTable(star.table_source(controller, "sales"))
            star.add(controller, "table", "two", [("Fields", "sales", "Channel"), ("Fields", "customers", "Segment"),
                                                  ("Fields", "sales", MEASURE)])
            assert grid(app, controller, "two", "visualTableData") == {
                (name, part): {"Mixed": cell(name, part)} for name in channels for part in parts[:-1]}
            assert f"{mixed():,}" in str(star.pump(app, controller, lambda c: c.visualTableTotals("two")))
            controller.toggleVisualTableSort("two", "Mixed")  # ascending, then descending
            controller.toggleVisualTableSort("two", "Mixed")
            found = grid(app, controller, "two", "visualTableData")
            assert [row["Mixed"] for row in found.values()] == sorted(
                (cell(name, part) for name in channels for part in parts[:-1]), reverse=True), controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("table", ["customers", "sales"])
def test_a_page_filter_and_a_grid_small_to_large_only(app, tmp_path, table):  # noqa: F811
    controller = make(app, tmp_path, "large", True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        star.add(controller, "matrix", "m", [("Rows", "sales", "Channel"), ("Values", "sales", MEASURE)],
                 matrix_row_subtotals=True)
        table_id = next(t["id"] for t in controller._project["model"]["tables"] if t["name"] == table)
        if table == "sales":
            assert controller.addPageFilter(table_id, "Channel", "Web"), controller.statusMessage
            assert grid(app, controller, "m") == {("Web",): {"Mixed": mixed(channel("Web"))},
                                                  ("Total",): {"Mixed": mixed(channel("Web"))}}
        else:
            assert not controller.addPageFilter(table_id, "Segment", "Retail")  # as before: refused in words
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
def test_a_group_only_the_small_table_has_is_not_dropped(app, tmp_path, monkeypatch, size):  # noqa: F811
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, ["C9", "Ghost", "DE", "h", "9"]])
    controller = make(app, tmp_path, size, True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        star.add(controller, "column", "g", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", MEASURE)])
        star.add(controller, "matrix", "x", [("Rows", "sales", "Channel"), ("Columns", "customers", "Segment"),
                                             ("Values", "sales", MEASURE)], matrix_column_subtotals=True)
        assert points(app, controller, "g")["Ghost"] == 9
        if size == "large":  # the in-memory Matrix on sales lists no column for a segment without sales (its own defect)
            found = grid(app, controller, "x")
            assert [found[(name,)]["Ghost"] for name in ("Shop", "Web")] == [9, 9]  # no sales: only the credit
            controller.selectTable(star.table_source(controller, "sales"))
            star.add(controller, "table", "t", [("Fields", "sales", "Channel"), ("Fields", "customers", "Segment"),
                                                ("Fields", "sales", MEASURE)])
            two = grid(app, controller, "t", "visualTableData")
            assert two[("Shop", "Ghost")] == two[("Web", "Ghost")] == {"Mixed": 9} and len(two) == 10
            # a ratio with a blank large part has no value there, so no group
            assert controller.update_measure("Mixed", "Mixed", "DIVIDE(SUM(sales[Amount]), SUM(customers[Credit]))")
            assert set(points(app, controller, "g")) == {"Public", "Retail", "Trade"}  # blank / blank too: no value
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("size", ["memory", "large"])
@pytest.mark.parametrize("picked", ["Trade", "Ghost"])
def test_a_small_pick_keeps_a_group_that_has_no_large_rows_left(app, tmp_path, monkeypatch, size, picked):  # noqa: F811
    """OI-192: Trade has no Web sales here and Ghost has no sales at all; the small part still has a value."""
    monkeypatch.setattr(star, "CUSTOMERS", [*star.CUSTOMERS, ["C9", "Ghost", "DE", "h", "9"]])
    monkeypatch.setattr(star, "SALES", [r for r in star.SALES if not (segment("Trade")(r) and r[1] == "Web")])
    controller = make(app, tmp_path, size, True)
    try:
        controller.selectTable(star.table_source(controller, "sales"))
        assert controller.create_measure("Mixed", TEXT, home_table_id=star.ids(controller)[0]), controller.statusMessage
        star.add(controller, "column", "g", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", MEASURE)])
        star.add(controller, "column", "c", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", MEASURE)])
        star.add(controller, "table", "t", [("Fields", "sales", "Channel"), ("Fields", "sales", MEASURE)])
        star.add(controller, "matrix", "x", [("Rows", "sales", "Channel"), ("Values", "sales", MEASURE)],
                 matrix_row_subtotals=True)
        star.add(controller, "multiRowCard", "m", [("Fields", "sales", "Channel"), ("Fields", "sales", MEASURE)])
        star.add(controller, "kpi", "k", [("Indicator", "sales", MEASURE), ("Trend axis", "sales", "Channel")])
        points(app, controller, "g")
        controller.selectVisual("")
        controller.toggle_cross_filter("g", picked)

        def small(row):
            return row[1] == picked

        want = {name: mixed(lambda r, n=name: r[1] == n and segment(picked)(r), small) for name in ("Shop", "Web")}
        total = mixed(segment(picked), small)
        assert want["Web"] == credit(small) != 0  # no sales: only the credit
        assert points(app, controller, "c") == want, controller.visualErrorMessage("c")
        assert grid(app, controller, "t", "visualTableData") == {(n,): {"Mixed": v} for n, v in want.items()}
        assert grid(app, controller, "x") == {(n,): {"Mixed": v} for n, v in {**want, "Total": total}.items()}
        assert rows(app, controller, "m") == {n: [v] for n, v in want.items()}
        assert trend(app, controller, "k") == want
        assert number(str(star.pump(app, controller, lambda c: c.visualKpiData("k"))["value"])) == want["Web"]  # the last trend point
        assert controller.export_visual_data_path("c", tmp_path / "c.csv"), controller.statusMessage
        text = (tmp_path / "c.csv").read_text(encoding="utf-8-sig")
        assert all(name in text for name in want), text
        sales = next(t["id"] for t in controller._project["model"]["tables"] if t["name"] == "sales")
        assert controller.addPageFilter(sales, "Channel", "Web"), controller.statusMessage  # a large filter still does
        assert points(app, controller, "c") == {"Web": want["Web"]}
        assert rows(app, controller, "m") == {"Web": [want["Web"]]}
    finally:
        controller._close_project_store()
