"""UX29.A3 OI-192: a measure over the large table and a small table beside it. Expected values are plain Python over the rows."""
from __future__ import annotations

from decimal import Decimal

import pytest

import test_ux11_store_relationship as star
from analytics_studio import file_import
from test_ux11_store_relationship import app  # noqa: F401
from test_ux19_a3_large import drawn, pair, sweep

CREDIT = {row[0].casefold(): Decimal(row[4]) for row in star.CUSTOMERS[1:]}


def amount(keep=lambda row: True) -> Decimal:
    return sum(Decimal(row[2]) for row in star.SALES if keep(row))


def credit(keep=lambda row: True) -> Decimal:
    return sum(Decimal(row[4]) for row in star.CUSTOMERS[1:] if keep(row))


def retail(row) -> bool:
    return star.by_segment(row) == "Retail"


def make(app, folder, size: str, related: bool):
    if size == "large":
        controller = star.build(app, folder)
    else:
        controller = star.StudioController()
        controller._effective_app_data_dir = lambda: str(folder)
        for name, rows in (("customers", star.CUSTOMERS), ("sales", [["CustomerID", "Channel", "Amount"], *star.SALES])):
            path = star._write(folder / f"{name}.csv", rows)
            assert controller._commit_import(path, file_import.parse_file(path))
        controller.selectTable(star.table_source(controller, "sales"))
    if related:
        star.relate(controller)
    return controller


@pytest.fixture(params=["memory-related", "large-related", "memory-beside", "large-beside"])
def model(request, app, tmp_path):  # noqa: F811
    size, link = request.param.split("-")
    controller = make(app, tmp_path, size, link == "related")
    yield link == "related", controller, tmp_path
    controller._close_project_store()


def card(app, controller, expression: str, name: str = "Mixed") -> str:  # noqa: F811
    assert controller.create_measure(name, expression, home_table_id=star.ids(controller)[0]), controller.statusMessage
    star.add(controller, "card", name, [("Fields", "sales", f"__dax_measure__:{name}")])
    return value(app, controller, name)


def value(app, controller, title: str) -> str:  # noqa: F811
    data = star.pump(app, controller, lambda c: c.visualCardData(title))
    assert data.get("kind") != "message", data
    return data["value"]


def number(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


@pytest.mark.parametrize("expression,want", [
    ("SUM(customers[Credit]) + SUM(sales[Amount])", lambda: credit() + amount()),
    ("DIVIDE(SUM(sales[Amount]), COUNTROWS(customers))", lambda: amount() / 6),
    ("SUM(sales[Amount]) - SUM(customers[Credit]) * 2", lambda: amount() - credit() * 2),
    ("-MAX(customers[Credit]) + SUM(sales[Amount])", lambda: amount() - 60),
])
def test_a_card_of_a_measure_over_both_tables(app, model, expression, want):  # noqa: F811
    _related, controller, _folder = model
    assert number(card(app, controller, expression)) == want().quantize(Decimal("0.01"))


def test_a_measure_over_two_measures_and_its_edit(app, model):  # noqa: F811
    _related, controller, _folder = model
    home, customers = star.ids(controller)
    assert controller.create_measure("Big", "SUM(sales[Amount])", home_table_id=home), controller.statusMessage
    assert controller.create_measure("Little", "SUM(customers[Credit])", home_table_id=customers), controller.statusMessage
    assert number(card(app, controller, "[Big] + [Little]")) == amount() + 210
    assert controller.update_measure("Mixed", "Mixed", "[Big] - [Little]"), controller.statusMessage
    assert number(value(app, controller, "Mixed")) == amount() - 210
    assert controller.update_measure("Big", "Big", "SUM(sales[Amount]) * 2"), controller.statusMessage
    assert number(value(app, controller, "Mixed")) == amount() * 2 - 210


@pytest.mark.parametrize("table", ["customers", "sales"])
def test_a_pick_and_a_page_filter_go_from_the_small_table_to_the_large_one_only(app, model, table):  # noqa: F811
    related, controller, _folder = model
    text = "SUM(sales[Amount]) * 1000 + SUM(customers[Credit])"
    card(app, controller, text)
    column, picked = ("Segment", "Retail") if table == "customers" else ("Channel", "Web")

    def right() -> Decimal:
        if table == "sales":
            return amount(lambda row: row[1] == "Web") * 1000 + 210
        return (amount(retail) if related else amount()) * 1000 + credit(lambda row: row[1] == "Retail")

    star.add(controller, "slicer", "s", [("Fields", table, column)])
    star.pump(app, controller, lambda c: c.slicerItems("s", ""))
    controller.selectVisual("")
    table_id = next(t["id"] for t in controller._project["model"]["tables"] if t["name"] == table)
    large = controller._store_tables_loaded()
    controller.toggle_cross_filter("s", picked)
    if large and table == "customers" and not related:  # the app refuses a pick on a table beside the large one
        assert "cannot be used on a large table" in controller.statusMessage, controller.statusMessage
        assert number(value(app, controller, "Mixed")) == amount() * 1000 + 210
        return
    assert number(value(app, controller, "Mixed")) == right(), "pick"
    controller.toggle_cross_filter("s", picked)
    if large and table == "customers":  # and a page filter on any small table
        assert not controller.addPageFilter(table_id, column, picked)
        assert "cannot be used on a large table" in controller.statusMessage, controller.statusMessage
        return
    assert controller.addPageFilter(table_id, column, picked), controller.statusMessage
    assert number(value(app, controller, "Mixed")) == right(), "page filter"


def test_a_refresh_of_the_small_table_changes_the_card(app, model):  # noqa: F811
    _related, controller, folder = model
    assert number(card(app, controller, "SUM(sales[Amount]) + SUM(customers[Credit])")) == amount() + 210
    star._write(folder / "customers.csv", [*star.CUSTOMERS[:-1], ["C6", "Public", "FR", "f", "1060"]])
    controller.selectTable(star.table_source(controller, "customers"))
    controller.refresh_source()
    assert number(value(app, controller, "Mixed")) == amount() + 1210, controller.statusMessage


@pytest.mark.parametrize("expression", [
    "SUMX(sales, sales[Amount]) + SUM(customers[Credit])",
    "CALCULATE(SUM(sales[Amount]), sales[Channel] = \"Web\") + SUM(customers[Credit])",
    "IF(SUM(sales[Amount]) > 0, SUM(customers[Credit]))",
    "SUM(sales[Amount]) + SUMX(customers, customers[Credit])",
])
def test_a_shape_that_cannot_be_split_keeps_the_refusal_in_words(app, tmp_path, expression):  # noqa: F811
    controller = make(app, tmp_path, "large", False)
    try:
        assert not controller.create_measure("Mixed", expression, home_table_id=star.ids(controller)[0])
        assert "cannot be computed on a large table" in controller.statusMessage, controller.statusMessage
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("related", [False, True], ids=["beside", "related"])
def test_other_visuals_of_such_a_measure_say_so_in_words(app, tmp_path, related):  # noqa: F811
    controller = make(app, tmp_path, "large", related)
    try:
        card(app, controller, "SUM(sales[Amount]) + SUM(customers[Credit])")
        field = "__dax_measure__:Mixed"
        channel = {"table_id": star.ids(controller)[0], "column": "Channel"}
        saved = {  # a saved visual that holds the measure (the field well refuses to take it)
            "column": {"X-axis": [channel], "Y-axis": [field]}, "table": {"Fields": [channel, field]},
            "matrix": {"Rows": [channel], "Values": [field]},
            "kpi": {"Indicator": [field]}, "multiRowCard": {"Fields": [channel, field]},
        }
        for kind, fields in saved.items():
            star.add(controller, kind, kind, [])
            visual = next(v for v in controller._active_page()["visuals"] if v["title"] == kind)
            visual["fields"] = {**visual.get("fields", {}), **fields}
            visual["table_id"] = star.ids(controller)[0]
            read = {"column": lambda c: c.visualSeries(kind), "table": lambda c: c.visualTableData(kind),
                    "matrix": lambda c: c.visualMatrixData(kind),
                    "kpi": lambda c: c.visualKpiData(kind), "multiRowCard": lambda c: c.visualCardData(kind)}[kind]
            data = star.pump(app, controller, read)
            words = f"{data} {controller.visualErrorMessage(kind)}"
            assert "beside the large table" in words, (kind, words)
            assert "was not found" not in f"{words} {controller.statusMessage}", (kind, controller.statusMessage)
            written = tmp_path / f"{kind}.csv"
            assert not controller.export_visual_data_path(kind, written), (kind, controller.statusMessage)
            assert "beside the large table" in controller.statusMessage and not written.exists(), (kind, controller.statusMessage)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("picked_from", ["Segment", "Channel"])
def test_a_bar_picked_on_a_chart_filters_each_part_by_the_tables_it_reaches(app, model, picked_from):  # noqa: F811
    related, controller, _folder = model
    if not related:
        pytest.skip("a chart over a table beside the large one and its values is refused")
    card(app, controller, "SUM(sales[Amount]) * 1000 + SUM(customers[Credit])")
    table = "customers" if picked_from == "Segment" else "sales"
    star.add(controller, "column", "bars", [("X-axis", table, picked_from), ("Y-axis", "sales", "Amount")])
    star.series(app, controller, "bars")
    controller.selectVisual("")
    controller.toggle_cross_filter("bars", "Retail" if picked_from == "Segment" else "Web")
    want = (amount(retail) * 1000 + 30) if picked_from == "Segment" else (amount(lambda row: row[1] == "Web") * 1000 + 210)
    data = star.pump(app, controller, lambda c: c.visualCardData("Mixed"))
    shown = data["highlight_value"] if data["has_highlights"] else data["value"]
    assert number(shown) == want, data


@pytest.mark.parametrize("operator,want", [("+", "210"), ("*", "—")])
def test_a_large_part_without_rows_is_blank_as_in_memory(app, model, operator, want):  # noqa: F811
    _related, controller, _folder = model
    card(app, controller, f"SUM(sales[Amount]) {operator} SUM(customers[Credit])")
    sales = star.ids(controller)[0]
    assert controller.addPageFilterRule(sales, "Amount", "greater_than", "100000", "", "", "and"), controller.statusMessage
    assert value(app, controller, "Mixed") == want


def test_a_measure_of_one_table_is_never_split(app, tmp_path, monkeypatch):  # noqa: F811
    from analytics_studio.store import dax_route

    asked = []
    monkeypatch.setattr(dax_route, "split_by_table", lambda *args: asked.append(args))
    controller = make(app, tmp_path, "large", True)
    try:
        assert number(card(app, controller, "SUM(sales[Amount]) * 2", "Large")) == amount() * 2
        assert controller.create_measure("Small", "SUM(customers[Credit])", home_table_id=star.ids(controller)[1])
        assert asked == []
    finally:
        controller._close_project_store()


def test_a_saved_project_opens_with_the_same_card(app, tmp_path):  # noqa: F811
    controller = make(app, tmp_path, "large", True)
    try:
        shown = card(app, controller, "SUM(sales[Amount]) + SUM(customers[Credit])")
        path = tmp_path / "both.npa"
        assert controller._save_to(path), controller.statusMessage
        assert controller.open_project_path(path), controller.statusMessage
        assert value(app, controller, "Mixed") == shown
    finally:
        controller._close_project_store()


def test_a_pick_by_a_small_and_a_large_field_at_once_is_refused_in_words(app, tmp_path):  # noqa: F811
    controller = make(app, tmp_path, "large", True)
    try:
        card(app, controller, "SUM(sales[Amount]) + SUM(customers[Credit])")
        star.add(controller, "column", "bars", [
            ("X-axis", "customers", "Segment"), ("Legend", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
        star.pump(app, controller, lambda c: c.visualSeries("bars"))
        controller.selectVisual("")
        controller.toggle_cross_filter("bars", "Retail")
        assert controller._cross_filters.get("bars"), controller.statusMessage
        data = star.pump(app, controller, lambda c: c.visualCardData("Mixed"))
        assert data.get("kind") == "message" and "several fields" in data["message"], data
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("pick", [None, "Segment", "Channel"])
def test_a_gauge_of_measures_over_both_tables(app, model, pick):  # noqa: F811
    related, controller, _folder = model
    if pick == "Segment" and not related and controller._store_tables_loaded():
        pytest.skip("the app refuses a pick on a table beside the large one")
    home = star.ids(controller)[0]
    assert controller.create_measure("Sum", "SUM(sales[Amount]) + SUM(customers[Credit])", home_table_id=home)
    assert controller.create_measure("Top", "DIVIDE(SUM(sales[Amount]), SUM(customers[Credit])) * 10000", home_table_id=home)
    assert controller.create_measure("Plain", "SUM(sales[Amount]) * 2", home_table_id=home)
    star.add(controller, "gauge", "g", [("Value", "sales", "__dax_measure__:Sum"),
                                        ("Maximum", "sales", "__dax_measure__:Top"),
                                        ("Target", "sales", "__dax_measure__:Plain")])
    total, small = amount(), Decimal(210)
    if pick:
        table = "customers" if pick == "Segment" else "sales"
        star.add(controller, "slicer", "s", [("Fields", table, pick)])
        star.pump(app, controller, lambda c: c.slicerItems("s", ""))
        controller.selectVisual("")
        controller.toggle_cross_filter("s", "Retail" if pick == "Segment" else "Web")
        if pick == "Segment":
            total, small = amount(retail) if related else amount(), Decimal(30)
        else:
            total = amount(lambda row: row[1] == "Web")
    data = star.pump(app, controller, lambda c: c.visualGaugeData("g"))
    assert data["has_value"], (data, controller.statusMessage)
    assert data["value"] == pytest.approx(float(total + small))
    assert data["maximum"] == pytest.approx(float(total / small * 10000))
    assert data["target"] == pytest.approx(float(total * 2))


@pytest.mark.parametrize("expression", ["SUM(sales[Amount]) + SUM(customers[Credit])", "DIVIDE(SUM(sales[Amount]), COUNTROWS(customers))"])
def test_the_preview_of_such_a_measure_reads_as_in_memory(app, model, expression):  # noqa: F811
    _related, controller, _folder = model
    shown = []
    controller._preview_measure_expression_async("Draft", expression, shown.append, home_table_id=star.ids(controller)[0])
    deadline = star.time.monotonic() + 30
    while not shown and star.time.monotonic() < deadline:
        app.processEvents()
        star.time.sleep(0.01)
    want = amount() + 210 if "+" in expression else (amount() / 6).quantize(Decimal("0.01"))
    assert shown and number(shown[0]) == want, shown


@pytest.mark.parametrize("expression", [
    "SUM(customers[Credit]) * SUM(sales[Amount]) * 100000000000000",  # past 2^63: whole numbers wrap, as in memory
    "-SUM(customers[Credit]) * 100000000000000 * SUM(sales[Amount])",
    "SUM(customers[Credit]) * SUM(sales[Amount]) * 100000000000000.0",  # a decimal constant does not wrap
    "AVERAGE(customers[Credit]) * 100000000000000000 * SUM(sales[Amount])",
    "COUNTROWS(customers) * SUM(sales[Amount]) * 9000000000000000",
    "SUM(sales[Amount]) * -0 / COUNTROWS(customers)",  # a bare zero has no sign
    "DIVIDE(SUM(sales[Amount]), SUM(customers[Credit])) * 100000000000000000000",  # DIVIDE is exact, the product a double
    "(SUM(sales[Amount]) + SUM(customers[Credit]) * 0.1 - SUM(sales[Amount])) * 1000000000000000000",  # what a double leaves
    "SUM(sales[Amount]) / -(SUM(customers[Credit])*0) + SUM(customers[Credit])",  # minus a whole zero has no sign
    "1 / -0 + SUM(sales[Amount]) + SUM(customers[Credit])",
])
def test_large_products_read_as_the_in_memory_engine_reads_them(app, model, tmp_path_factory, expression):  # noqa: F811
    related, controller, _folder = model
    memory = make(app, tmp_path_factory.mktemp("wrap"), "memory", related)
    try:
        assert card(app, controller, expression) == card(app, memory, expression)
    finally:
        memory._close_project_store()


@pytest.mark.parametrize("related", [False, True], ids=["beside", "related"])
def test_counts_of_a_column_with_blanks_read_as_in_memory(app, tmp_path_factory, monkeypatch, related):  # noqa: F811
    rows = [[key or "C7", "" if i % 7 == 0 else channel,  # a key in every row: an all-empty row is not imported
             "" if i % 5 == 0 else value] for i, (key, channel, value) in enumerate(star.SALES)]
    monkeypatch.setattr(star, "SALES", rows)
    cells = {name: [row[at] for row in rows] for name, at in (("Channel", 1), ("Amount", 2))}
    wanted = {}
    for column, found in cells.items():
        wanted[f"DISTINCTCOUNT(sales[{column}])"] = len(set(found))  # a blank is one of the values
        # empty text is a value to COUNTA, a blank number is not
        wanted[f"COUNTA(sales[{column}])"] = len(found) if column == "Channel" else sum(cell != "" for cell in found)
    measures = {f"M{at}": f"{text} + 0*SUM(customers[Credit])" for at, text in enumerate(wanted)}
    shown = {}
    for size in ("large", "memory"):
        controller = make(app, tmp_path_factory.mktemp(size), size, related)
        try:
            cards = [number(card(app, controller, text, name)) for name, text in measures.items()]
            star.add(controller, "gauge", "g", [("Value", "sales", "__dax_measure__:M0"),
                                                ("Maximum", "sales", "__dax_measure__:M1"),
                                                ("Target", "sales", "__dax_measure__:M2")])
            data = star.pump(app, controller, lambda c: c.visualGaugeData("g"))
            assert data["has_value"], (data, controller.statusMessage)
            shown[size] = cards, [data["value"], data["maximum"], data["target"]]
        finally:
            controller._close_project_store()
    want = list(wanted.values())
    assert shown["memory"] == (want, want[:3])
    assert shown["large"] == shown["memory"]


def test_a_column_named_like_a_split_key_counts_as_in_memory(tmp_path_factory):
    # "spare_part_no" holds "_part_", the text in a split measure's key: a column's count still skips empty text
    rows = [[f"R{i % 3}", "" if i % 7 == 0 else f"N{i % 5}", str(i % 4), "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "spare_part_no", "Amount", "Qty"], rows)
    cells = {region: [row[1] for row in rows if row[1] and row[0] == region] for region in ("R0", "R1", "R2")}
    every = [cell for found in cells.values() for cell in found]
    shown, want = {}, {}
    # a card has no Distinct count; a matrix has both
    for vtype, well, how, count in (("card", "Fields", "Count", len), ("matrix", "Values", "Count", len),
                                    ("matrix", "Values", "Distinct count", lambda found: len(set(found)))):
        wells = ([("Rows", "Region")] if vtype == "matrix" else []) + [(well, "spare_part_no")]
        for size, data in zip(("memory", "large"), drawn(
                both, lambda c: sweep.add(c, vtype, wells, agg={(well, "spare_part_no"): how}), sweep.getter(vtype))):
            shown[size, vtype, how] = (
                number(data["value"]) if vtype == "card" else
                {r["values"][0]: number(r["values"][-1]) for r in data["rows"] if r["values"][0] in cells})
            want[size, vtype, how] = (
                count(every) if vtype == "card" else {region: count(found) for region, found in cells.items()})
    assert shown == want
