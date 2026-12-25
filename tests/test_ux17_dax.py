"""UX17.3: DAX values and large-table engine rows. References are plain Python or saved Power BI answers (UX16_pbi_answers.md)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from test_ux16_dax import _groups_pair, run_flags, run_raw, sweep

# ---- OI-323: a large table draws more than 10,000 groups on a TEXT axis -----------------------------------------------
@pytest.mark.parametrize("vtype,count,with_memory", [("column", 30_000, True), ("line", 120_000, False), ("bar", 15_000, True)])
def test_a_text_axis_with_more_than_10000_groups_draws_every_group(tmp_path_factory, vtype, count, with_memory):
    (app, memory, store), rows = _groups_pair(tmp_path_factory, count, with_memory=with_memory)
    drawn = []
    for controller in ((memory, store) if with_memory else (store,)):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Id"), ("Y-axis", "Amount")])
        drawn.append(sweep.settle(app, controller, sweep.getter(vtype)))
    points = drawn[-1]
    assert {p["label"]: float(p["value"]) for p in points} == {r[0]: float(r[2]) for r in rows}, store.statusMessage  # plain Python
    if with_memory:
        assert not sweep.first_difference(drawn[0], points), sweep.first_difference(drawn[0], points)


# ---- OI-320: the Page filters value list of a date/time column of a large table ----------------------------------------
@pytest.mark.parametrize("distinct", [40, 2500])  # under and over the pane's 1,000-entry list
def test_the_value_list_of_a_date_time_column_of_a_large_table_is_the_memory_list(tmp_path_factory, distinct):
    stamps = ["", "2024-03-01 00:00:00"] + [f"2024-03-{2 + i % 27:02d} {i % 24:02d}:{i % 60:02d}:{i % 7:02d}" for i in range(distinct)]
    rows = [[stamps[i % len(stamps)], "North", "2", "1"] for i in range(3000)]
    saved = sweep.HEADERS
    sweep.HEADERS = ["When", "Region", "Amount", "Qty"]
    try:
        _app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux17_320"), rows)
    finally:
        sweep.HEADERS = saved
    lists = [c.pageFilterValues(c._active_model_table_id(), "When") for c in (memory, store)]
    assert len(lists[0]) == min(len({r[0] for r in rows}), 1000)  # plain Python
    assert lists[1] == lists[0], (store.statusMessage, lists[0][:3], lists[1][:3])
    found = [c.searchPageFilterValues(c._active_model_table_id(), "When", "2024-03-05") for c in (memory, store)]
    assert found[0] and found[1] == found[0], (store.statusMessage, found[0][:3], found[1][:3])


# ---- OI-316 / OI-264: blank cells group on their own --------------------------------------------------------------
BLANK_SCORES = ["1", "", "2", ""]  # CSV Group,Score with empty cells; Power BI counts the blank as its own group
NAMED = 'IF(ISBLANK(sales[Score]),"b",FORMAT(sales[Score],"0"))'


@pytest.mark.parametrize("expression,want", [  # OI-316
    ("COUNTROWS(SUMMARIZE(sales,sales[Score]))", Decimal(3)),
    ("COUNTROWS(GROUPBY(sales,sales[Score]))", Decimal(3)),
    ("COUNTROWS(SUMMARIZECOLUMNS(sales[Score]))", Decimal(3)),
    (f'CONCATENATEX(SUMMARIZE(sales,sales[Score]),{NAMED},"|")', "b|1|2"),
    ('SUMX(SUMMARIZE(sales,sales[Score],"n",CALCULATE(COUNTROWS(sales))),[n])', Decimal(4)),
    (f'CONCATENATEX(SUMMARIZE(sales,sales[Score],"n",CALCULATE(SUM(sales[Qty]))),{NAMED}&"="&[n],"|")', "b=2|1=1|2=1"),
    (f'CONCATENATEX(GROUPBY(sales,sales[Score],"n",COUNTX(CURRENTGROUP(),1)),{NAMED}&"="&[n],"|")', "b=2|1=1|2=1"),
])
def test_an_empty_number_cell_is_its_own_group(expression, want):
    assert run_raw(BLANK_SCORES, expression) == want


@pytest.mark.parametrize("expression,want", [  # OI-264: an empty true/false cell is the blank in memory too
    ("CALCULATE(COUNTROWS(sales),ISBLANK(sales[Flag]))", Decimal(1)),
    ("CALCULATE(COUNTROWS(sales),sales[Flag]=FALSE()&&NOT ISBLANK(sales[Flag]))", Decimal(2)),
    ("CALCULATE(COUNTROWS(sales),sales[Flag]=FALSE())", Decimal(3)),  # BLANK() = FALSE() stays true
])
def test_an_empty_true_false_cell_is_the_blank(expression, want):
    assert run_flags(["true", "false", "", "false"], expression) == want
