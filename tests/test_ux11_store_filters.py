"""UX11.5: report filters as row conditions on a large table. Expected values: the in-memory report filter rule."""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import store_sweep as sweep  # noqa: E402

from analytics_studio import controller as memory_rules  # noqa: E402
from analytics_studio.store import dax_route  # noqa: E402

CELLS = {
    "text": ["North", "north", "NORTH east", "South", None, "", "a'b;c", "x"],
    "whole_number": ["1", "-5", "0", "10", None, "", "7", "-5"],
    "decimal_number": ["1.5", "-2.25", "0", "500.01", None, "", "500", "1.50"],
    "date": ["2024-01-05", "2024-07-01", "2023-12-31", None, "", "2025-02-28", "2024-07-02", "2024-01-05"],
    "boolean": ["True", "false", "TRUE", None, "", "False", "true", "False"],
}
VALUES = {
    "text": ["North", "a'b;c", "th", "x'; DROP TABLE t; --"], "whole_number": ["-5", "0", "7"],
    "decimal_number": ["1.5", "500", "-2.25"], "date": ["2024-07-01", "2024-01-05"], "boolean": ["True", "False"],
}
ORDERED = ["equals", "not_equals", "greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal",
           "is_blank", "is_not_blank", "is_any_of", "is_none_of"]
OPERATORS = {
    "text": ["equals", "not_equals", "contains", "does_not_contain", "begins_with", "does_not_begin_with",
             "ends_with", "does_not_end_with", "is_blank", "is_not_blank", "is_any_of", "is_none_of"],
    "whole_number": ORDERED, "decimal_number": ORDERED, "date": ORDERED,
    "boolean": ["equals", "not_equals", "is_blank", "is_not_blank", "is_any_of", "is_none_of"],
}


@pytest.mark.parametrize("column_type", list(CELLS))
def test_row_condition_keeps_the_rows_the_memory_filter_keeps(column_type):
    con = duckdb.connect()
    con.execute("create table t(v varchar, i int)")
    for index, cell in enumerate(CELLS[column_type]):
        con.execute("insert into t values (?, ?)", [cell, index])
    for operator in OPERATORS[column_type]:
        for value in VALUES[column_type]:
            clause = {"operator": operator, "value": value}
            if operator in ("is_any_of", "is_none_of"):
                clause = {"operator": operator, "values": [value, VALUES[column_type][0]]}
            sql = dax_route._row_clause("v", column_type, clause)
            if sql is None:
                continue
            compiled = memory_rules._compile_report_filter(
                {"clauses": [clause], "logic": "and"}, column_type, None, None)
            want = [i for i, cell in enumerate(CELLS[column_type])
                    if memory_rules._report_filter_matches(cell, compiled, column_type)]
            got = [i for i, in con.execute(f"select i from t where {sql} order by i").fetchall()]
            assert got == want, (operator, value, sql)


@pytest.fixture(scope="module")
def pair(tmp_path_factory: pytest.TempPathFactory):
    data = sweep.rows()
    return (data, *sweep.build_controllers(tmp_path_factory.mktemp("ux115"), data))


def chart(pair, rule, x="Product"):
    """(memory, store) rows of a column chart of Amount after `rule(controller)`."""
    _data, app, memory, store = pair
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", x), ("Y-axis", "Amount")])
        rule(controller)
        out.append(sweep.settle(app, controller, lambda c: c.visualSeries("v")))
    return out


def page_rule(column, *clauses, logic="and"):
    def apply(controller):
        controller._active_page()["filters"] = [{
            "table_id": controller._active_model_table_id(), "column": column, "logic": logic,
            "clauses": [{"operator": op, "value": value} for op, value in clauses],
        }]
        controller._report_filter_context_cache.clear()
        controller._refresh_report()
    return apply


@pytest.mark.parametrize("rule", [
    page_rule("Region", ("not_equals", "East")),
    page_rule("Region", ("contains", "th")),
    page_rule("Region", ("is_blank", "")),
    page_rule("Region", ("equals", "East"), ("equals", "West"), logic="or"),
    page_rule("Qty", ("is_blank", "")),
    page_rule("Amount", ("greater_than", "500")),
    page_rule("Date", ("greater_than_or_equal", "2023-07-01"), ("less_than", "2024-07-01")),
    page_rule("Region", ("equals", "x'; DROP TABLE sales; --"), ("contains", "th"), logic="or"),
], ids=["is_not", "contains", "blank_text", "or", "blank_number", "decimal", "date", "quote"])
def test_page_filter_matches_memory(pair, rule):
    want, got = chart(pair, rule)
    assert want and got == want


def test_slicer_on_the_field_the_chart_is_grouped_by(pair):
    def own(controller):
        sweep.add(controller, "slicer", [("Fields", "Region")], title="s")
        controller.toggle_cross_filter("s", "East")

    want, got = chart(pair, own, x="Region")
    assert got == want and [row["label"] for row in got] == ["East"]


def test_a_formula_that_clears_another_column_keeps_the_filter_s_groups(pair):  # OI-706
    _data, app, memory, store = pair
    got = []
    for controller in (memory, store):
        sweep.reset(controller)
        controller.create_measure("All regions", "CALCULATE(SUM(sales[Amount]), ALL(sales[Region]))")
        sweep.add(controller, "column", [("X-axis", "Product"), ("Y-axis", "__dax_measure__:All regions")])
        page_rule("Region", ("contains", "th"))(controller)
        got.append(sweep.settle(app, controller, lambda c: c.visualSeries("v")))
    assert got[1] == got[0] and got[0], store.statusMessage


def drilled(pair, steps, wells=(("X-axis", "Date"), ("Y-axis", "Amount"))):
    """(memory, store) series of a column chart after the drill actions `steps`."""
    _data, app, memory, store = pair
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", list(wells))
        for step in steps:
            sweep.settle(app, controller, lambda c: c.visualSeries("v"))
            if step.startswith("click:"):
                controller.setDrillMode(True)
                controller.toggle_cross_filter("v", step[6:])
            else:
                getattr(controller, step)()
        out.append((sweep.settle(app, controller, lambda c: c.visualSeries("v")),
                    controller.drill_state("v")["levelName"]))
    return out


@pytest.mark.parametrize("steps", [
    ["drillUp"], ["drillUp", "drillUp"], ["drillToNextLevel"], ["drillExpandAll"], ["click:2024"],
    ["click:2024", "click:Qtr 1"], ["click:2024", "drillUp"], ["drillUp", "drillToNextLevel"],
    ["drillUp", "drillExpandAll"],
])
def test_drill_on_a_date_matches_memory(pair, steps):
    want, got = drilled(pair, steps)
    assert want[0] and got == want


@pytest.mark.parametrize("steps", [["drillToNextLevel"], ["drillExpandAll"], ["click:East"], ["click:East", "drillUp"]])
def test_drill_on_two_fields_matches_memory(pair, steps):
    want, got = drilled(pair, steps, (("X-axis", "Region"), ("X-axis", "Product"), ("Y-axis", "Amount")))
    assert want[0] and got == want


@pytest.mark.parametrize("steps", [["drillToNextLevel"], ["drillExpandAll"], ["click:East"]])
def test_drill_on_a_field_then_a_date_matches_memory(pair, steps):
    """The date of a field hierarchy is grouped day by day, never by the automatic year grain."""
    want, got = drilled(pair, steps, (("X-axis", "Region"), ("X-axis", "Date"), ("Y-axis", "Amount")))
    assert want[0] and got == want


def test_drill_year_quarter_then_next_level_matches_memory(pair):
    """Year, quarter, day parts: the second quarter must not be built as April 31."""
    want, got = drilled(pair, ["drillUp", "drillToNextLevel", "drillToNextLevel", "drillToNextLevel"])
    assert got == want
    want, got = drilled(pair, ["click:2024", "click:Qtr 2", "drillToNextLevel"])
    assert got == want
