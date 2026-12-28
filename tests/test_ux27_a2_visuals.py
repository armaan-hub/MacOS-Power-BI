"""UX27.A2: visuals. Expected values are plain Python on the rows below.

OI-707 (NEEDS-PBI-CHECK): a Table with a measure sums its number columns and groups by the others, as without a measure."""
from __future__ import annotations

from pathlib import Path

import pytest

from test_ux10_model import _app_controller, _load, _relate, _use
from test_ux19_a3_large import pair, sweep
from test_ux24_a2_options import _reopen

ROWS = [("Oslo", "10"), ("Oslo", "10"), ("Oslo", "5"), ("Rome", "7"), ("Rome", ""), ("Rome", "-2"),
        ("Bern", ""), ("Bern", ""), ("Paris", "4")]
M = "__dax_measure__:M"
FIELDS = [("Fields", "City"), ("Fields", "Amount"), ("Fields", M)]


def plain(rows=ROWS) -> dict[str, list[str]]:
    """{city: [sum of Amount (blank when all blank), count of rows]}."""
    out: dict[str, list] = {}
    for city, amount in rows:
        group = out.setdefault(city, [None, 0])
        group[1] += 1
        if amount:
            group[0] = (group[0] or 0) + int(amount)
    return {city: ["" if s is None else str(s), str(n)] for city, (s, n) in out.items()}


def total(rows=ROWS) -> list[str]:
    numbers = [int(a) for _c, a in rows if a]
    return ["Total", str(sum(numbers)) if numbers else "", str(len(rows))]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    both = pair(tmp_path_factory, ["City", "Amount", "Qty"], [[*r, "1"] for r in ROWS], convert=[("Amount", "whole_number")])
    assert both[2]._store_tables_loaded()
    for c in both[1:]:
        assert c.create_measure("M", f"COUNTROWS('{c._active_model_table_name()}')"), c.statusMessage
    return both


def table(built, size, fields=FIELDS, props=None):
    app, c = built[0], built[1 if size == "memory" else 2]
    sweep.reset(c)
    sweep.add(c, "table", fields, title="v", props=props)
    return app, c


def read(app, c):
    data = sweep.settle(app, c, lambda x: x.visualTableData("v"))
    assert not data.get("error"), data
    return data


def cells(app, c) -> dict[str, list[str]]:
    data = read(app, c)
    assert data["total_rows"] == len(data["rows"]), data
    return {row["values"][0]: row["values"][1:] for row in data["rows"]}


def totals(app, c):
    return sweep.settle(app, c, lambda x: x.visualTableTotals("v")).get("cells")


SIZES = pytest.mark.parametrize("size", ["memory", "large"])


@SIZES
def test_one_row_per_city_with_the_sum(built, size):
    app, c = table(built, size)
    assert cells(app, c) == plain()
    assert totals(app, c) == total()


@SIZES
def test_the_number_column_may_come_first(built, size):
    app, c = table(built, size, [("Fields", "Amount"), ("Fields", "City"), ("Fields", M)])
    data = read(app, c)
    assert {r["values"][1]: [r["values"][0], r["values"][2]] for r in data["rows"]} == plain()
    assert [r["category"] for r in data["rows"]] == [r["values"][1] for r in data["rows"]]
    assert totals(app, c) == [total()[1], "Total", total()[2]]


@SIZES
def test_only_a_number_column_and_a_measure_is_one_row(built, size):
    app, c = table(built, size, [("Fields", "Amount"), ("Fields", M)])
    assert [r["values"] for r in read(app, c)["rows"]] == [total()[1:]]
    assert totals(app, c) is None


@SIZES
def test_the_totals_switch(built, size):
    app, c = table(built, size, props={"table_totals": False})
    assert totals(app, c) is None and cells(app, c) == plain()
    c.set_visual_property("table_totals", True)
    assert totals(app, c) == total()


@SIZES
def test_a_top_n_on_the_city(built, size):
    app, c = table(built, size)
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "City", "top", 1, "Amount"), c.statusMessage
    rows = [r for r in ROWS if r[0] == "Oslo"]  # sums: Oslo 25, Rome 5, Paris 4
    assert cells(app, c) == plain(rows)
    assert totals(app, c) == total(rows)


@SIZES
def test_a_top_n_on_the_summed_column(built, size):
    """Amount ranked by Qty (1 a row): the member with the most rows is Blank (3 rows), then 10 (2 rows)."""
    app, c = table(built, size)
    assert c.addVisualTopNFilter("v", c._active_model_table_id(), "Amount", "top", 2, "Qty"), c.statusMessage
    rows = [r for r in ROWS if r[1] in ("", "10")]
    assert cells(app, c) == plain(rows), c.statusMessage
    assert totals(app, c) == total(rows)


@SIZES
def test_a_filter_on_the_number_column(built, size):
    app, c = table(built, size)
    assert c.addVisualFilterRule("v", c._active_model_table_id(), "Amount", "less_than", "6", "", "", "and"), c.statusMessage
    rows = [r for r in ROWS if r[1] and int(r[1]) < 6]
    got = cells(app, c)
    assert {k: v for k, v in got.items()} == plain(rows), got
    assert totals(app, c) == total(rows)


@SIZES
def test_a_slicer_and_a_cross_filter(built, size):
    app, c = table(built, size)
    sweep.add(c, "slicer", [("Fields", "City")], title="s")
    c.toggle_cross_filter("s", "Rome")
    rows = [r for r in ROWS if r[0] == "Rome"]
    assert cells(app, c) == plain(rows)
    assert totals(app, c) == total(rows)


@SIZES
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_a_header_sort_on_the_summed_column(built, size, direction):
    app, c = table(built, size)
    c.toggleVisualTableSort("v", "Amount")
    c.setVisualTableSort("v", direction)
    want = sorted(((int(s), city) for city, (s, _n) in plain().items() if s), reverse=direction == "desc")
    assert [r["values"][0] for r in read(app, c)["rows"]] == [city for _s, city in want] + ["Bern"]


@SIZES
def test_a_conditional_format_reads_the_sum(built, size):
    app, c = table(built, size)
    c._active_page()["visuals"][0]["conditional_formats"] = {
        "Amount": {"background": {"style": "rules", "rules": [
            {"op": ">", "value": 20, "color": "#ff0000"}]}}}
    c._report_filter_context_cache.clear()
    data = read(app, c)
    painted = [r["values"][0] for r in data["rows"] if r["formats"][1]]
    assert painted == [city for city, (s, _n) in plain().items() if s and int(s) > 20], data


@SIZES
def test_the_table_has_no_show_as_table_of_its_own(built, size):
    """Show as table and Export data are not offered on a Table (Main.qml visualSupportsTableView); the calls stay harmless."""
    app, c = table(built, size)
    assert sweep.settle(app, c, lambda x: x.visualTableSeries("v")) == []
    qml = (Path(__file__).resolve().parents[1] / "analytics_studio/qml/Main.qml").read_text(encoding="utf-8")
    body = qml.split("function visualSupportsTableView(visual)")[1].split("}")[0]
    assert '"table"' not in body


@SIZES
def test_a_saved_project_keeps_the_cells(built, tmp_path, size):
    app, c = table(built, size)
    before = cells(app, c)
    _reopen(app, c, size, tmp_path / "t.npa")
    c.setActivePage(0)
    assert cells(app, c) == before == plain()


def test_a_click_on_a_row_of_a_measure_table_filters_the_grouped_column(built):
    app, c = table(built, "memory", [("Fields", "Amount"), ("Fields", "City"), ("Fields", M)])
    sweep.add(c, "table", [("Fields", "City"), ("Fields", M)], title="w")
    c.toggle_cross_filter("v", "Rome")
    data = sweep.settle(app, c, lambda x: x.visualTableData("w"))
    assert [r["values"][0] for r in data["rows"] if r["highlighted"]] == ["Rome"] or [r["values"][0] for r in data["rows"]] == ["Rome"], data
    assert c._visual_category_binding(c._active_page()["visuals"][0], {
        c._active_model_table_id(): {"headers": ["City", "Amount"]}})[1] == "City"


def test_the_store_sweep_agrees(built):
    app, memory, store = built
    out = []
    for c in (memory, store):
        sweep.reset(c)
        sweep.add(c, "table", FIELDS)
        out.append(sweep.settle(app, c, sweep.getter("table")))
    assert not sweep.first_difference(*out), sweep.first_difference(*out)


DIM = [("O", "Oslo", 100), ("R", "Rome", 200), ("B", "Bern", 300)]
FACT = [("O", 10), ("O", 10), ("O", 5), ("R", 7), ("R", -2), ("B", 0)]


def test_a_related_table_sums_the_dimension_number_beside_a_measure(tmp_path: Path):
    """A number column of the fact table cannot join a related Table with a measure: the Fields well refuses it (unchanged)."""
    c = _app_controller(tmp_path)
    ids = {"cities": _load(c, tmp_path, "cities", "Key,City,Pop", DIM), "sales": _load(c, tmp_path, "sales", "Key,Amount", FACT)}
    _relate(c, ids["cities"], "Key", ids["sales"], "Key")
    _use(c, ids["sales"])
    assert c.create_measure("N", "COUNTROWS(sales)", home_table_id=ids["sales"]), c.statusMessage
    c.setCurrentView("Report")
    c.add_visual("table", "t", 20, 20, 600, 400)
    c.selectVisual("t")
    for source, field in (("cities", "City"), ("sales", "__dax_measure__:N"), ("cities", "Pop")):
        _use(c, ids[source])
        c.add_field_to_well("Fields", field)
    c.set_visual_property("table_totals", True)
    data = c.visualTableData("t")
    assert not data.get("error"), data
    want = {name: [str(sum(1 for k, _a in FACT if k == key)), str(pop)] for key, name, pop in DIM}
    assert {r["values"][0]: r["values"][1:] for r in data["rows"]} == want, data
    assert [v.replace(",", "") for v in c.visualTableTotals("t")["cells"]] == [
        "Total", str(len(FACT)), str(sum(p for *_x, p in DIM))]
