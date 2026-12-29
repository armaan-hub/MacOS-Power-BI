"""UX16.2: wrong DAX values. Expected answers are cited from briefs/UX16_pbi_answers.md (section UX16.2, saved Power BI answers) or computed in plain Python."""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

from analytics_studio.measures import MeasureError, evaluate_measures  # noqa: E402

HEADERS = ["Group", "Score", "Flag", "Qty"]
# UX16_pbi_answers.md UX16.2: {1, 1.0, -0.0, 0, BLANK, 2} is 4 distinct values with DISTINCT, SUMMARIZE and GROUPBY (6 rows before distinct)
SCORES = ["1", "1.0", "-0.0", "0", "", "2"]
SCORE_DISTINCT = len({float(v) if v else None for v in SCORES})  # plain Python: 4
SCORE_NOBLANK = len({float(v) for v in SCORES if v})  # plain Python: 3


def run(rows, expression, types=("text", "decimal_number", "boolean", "whole_number")):
    cells = [dict(zip(HEADERS, [r[0], r[1] if r[1] != "" else None, r[2], r[3]])) for r in rows]
    table = {"id": "s", "name": "sales", "headers": HEADERS, "rows": cells, "column_types": dict(zip(HEADERS, types))}
    return evaluate_measures([{"name": "P", "expression": expression}], cells, HEADERS, "sales", measure_names=["P"],
                             table_context=[table], active_table_id="s")["P"]


SCORE_ROWS = [["g", v, "x", 1] for v in SCORES]


@pytest.mark.parametrize("expression,want", [
    ("COUNTROWS(VALUES(sales[Score]))", SCORE_DISTINCT),
    ("COUNTROWS(DISTINCT(sales[Score]))", SCORE_DISTINCT),
    ("DISTINCTCOUNT(sales[Score])", SCORE_DISTINCT),
    ("COUNTROWS(SUMMARIZE(sales,sales[Score]))", SCORE_DISTINCT),
    ("COUNTROWS(GROUPBY(sales,sales[Score]))", SCORE_DISTINCT),
    ("DISTINCTCOUNTNOBLANK(sales[Score])", SCORE_NOBLANK),
])
def test_one_and_one_point_zero_are_one_value(expression, want):  # OI-296, OI-297
    assert run(SCORE_ROWS, expression) == Decimal(want)


def run_raw(values, expression):
    cells = [{"Group": "g", "Score": v, "Flag": "x", "Qty": 1} for v in values]
    table = {"id": "s", "name": "sales", "headers": HEADERS, "rows": cells,
             "column_types": dict(zip(HEADERS, ("text", "decimal_number", "boolean", "whole_number")))}
    return evaluate_measures([{"name": "P", "expression": expression}], cells, HEADERS, "sales", measure_names=["P"],
                             table_context=[table], active_table_id="s")["P"]


@pytest.mark.parametrize("expression,want", [
    ("DISTINCTCOUNTNOBLANK(sales[Score])", SCORE_NOBLANK),
    ("DISTINCTCOUNT(sales[Score])", SCORE_DISTINCT),
    ("COUNTROWS(VALUES(sales[Score]))", SCORE_DISTINCT),
])
def test_empty_cell_of_a_number_column_is_the_blank(expression, want):  # OI-297: UX16_pbi_answers.md DISTINCTCOUNT counts the blank, DISTINCTCOUNTNOBLANK does not
    assert run_raw(SCORES, expression) == Decimal(want)  # the cells come as text, the blank as ""


FLAGS = ["true", "false", "", "", "false"]  # UX16_pbi_answers.md GROUPBY: T=1, F=2, blank=2 (3 groups) for TRUE, FALSE, BLANK, BLANK, FALSE


def run_flags(values, expression):
    cells = [{"Group": "g", "Score": "1", "Flag": v, "Qty": 1} for v in values]
    table = {"id": "s", "name": "sales", "headers": HEADERS, "rows": cells,
             "column_types": dict(zip(HEADERS, ("text", "decimal_number", "boolean", "whole_number")))}
    return evaluate_measures([{"name": "P", "expression": expression}], cells, HEADERS, "sales", measure_names=["P"],
                             table_context=[table], active_table_id="s")["P"]


@pytest.mark.parametrize("expression", [
    "COUNTROWS(SUMMARIZE(sales,sales[Flag]))",
    "COUNTROWS(DISTINCT(sales[Flag]))",
    "COUNTROWS(GROUPBY(sales,sales[Flag]))",
    "COUNTROWS(SUMMARIZECOLUMNS(sales[Flag]))",
])
def test_blank_of_a_true_false_column_is_its_own_group(expression):  # OI-264
    assert run_flags(FLAGS, expression) == Decimal(3)


def test_blank_group_counts_are_one_two_two():  # OI-264: GROUPBY with COUNTX(CURRENTGROUP(), 1)
    text = run_flags(FLAGS, 'CONCATENATEX(GROUPBY(sales,sales[Flag],"n",COUNTX(CURRENTGROUP(),1)),IF(ISBLANK(sales[Flag]),"b",IF(sales[Flag],"T","F"))&"="&[n],"|",[n],ASC,IF(ISBLANK(sales[Flag]),"b",IF(sales[Flag],"T","F")),DESC)')
    assert text == "T=1|F=2|b=2"


# ---- OI-192: beside a large table a DAX measure that names a small table's column is accepted and answers as in memory --------
def _beside_pair(tmp_path_factory):
    import csv
    from unittest.mock import patch

    from PySide6.QtWidgets import QMessageBox

    from analytics_studio import file_import

    rows = [[f"C{i % 3}", str(i % 7 + 1), "1"] for i in range(800)]
    work = tmp_path_factory.mktemp("ux16_192")
    saved = sweep.HEADERS
    sweep.HEADERS = ["Region", "Amount", "Qty"]
    try:
        app, memory, store = sweep.build_controllers(work, rows)
    finally:
        sweep.HEADERS = saved
    small = work / "cust.csv"
    with small.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Cust", "Score"])
        writer.writerows([[f"K{i}", i * 2] for i in range(10)])
    for controller in (memory, store):
        with patch.object(QMessageBox, "critical", lambda *args: None):
            assert controller._commit_import(small, file_import.parse_file(small))
    return app, memory, store, rows


@pytest.mark.parametrize("expression,want", [
    ("SUM(cust[Score])", str(sum(i * 2 for i in range(10)))),  # plain Python: 90
    ("COUNTROWS(cust)", "10"),
    ("MAX(cust[Score])", "18"),
])
def test_a_measure_on_a_small_table_beside_a_large_one_answers_as_in_memory(tmp_path_factory, expression, want):
    app, memory, store, _rows = _beside_pair(tmp_path_factory)
    cards = []
    for controller in (memory, store):
        assert controller.create_measure("S", expression), controller.statusMessage
        assert controller.statusMessage.startswith("Created measure S"), controller.statusMessage
        sweep.reset(controller)
        sweep.add(controller, "card", [("Fields", "__dax_measure__:S")])
        cards.append(sweep.settle(app, controller, sweep.getter("card")))
    assert cards[0]["value"] == want, cards[0]
    assert cards[1]["value"] == cards[0]["value"], cards


def test_editing_a_measure_on_a_small_table_beside_a_large_one_is_accepted(tmp_path_factory):
    app, memory, store, _rows = _beside_pair(tmp_path_factory)
    cards = []
    for controller in (memory, store):
        assert controller.create_measure("S", "SUM(cust[Score])"), controller.statusMessage
        assert controller.update_measure("S", "S", "SUM(cust[Score]) + 1"), controller.statusMessage
        sweep.reset(controller)
        sweep.add(controller, "card", [("Fields", "__dax_measure__:S")])
        cards.append(sweep.settle(app, controller, sweep.getter("card")))
    assert cards[0]["value"] == "91", cards[0]
    assert cards[1]["value"] == cards[0]["value"], cards
    assert not store.update_measure("S", "S", "SUM(cust[Score]) + SUMX(sales, sales[Amount])")
    assert "beside the large table" in store.statusMessage, store.statusMessage
    assert store.update_measure("S", "S", "SUM(cust[Score]) + SUM(sales[Amount])"), store.statusMessage  # UX29.A3 OI-192
    want = 90 + sum(int(row[1]) for row in _rows)
    assert sweep.settle(app, store, sweep.getter("card"))["value"] == f"{want:,}"


def test_a_measure_naming_the_small_and_the_large_table_is_still_refused_in_words(tmp_path_factory):
    _app, memory, store, _rows = _beside_pair(tmp_path_factory)  # UX29.A3 OI-192: a shape that cannot be split
    assert memory.create_measure("Mixed", "SUM(cust[Score]) + SUMX(sales, sales[Amount])"), memory.statusMessage
    assert not store.create_measure("Mixed", "SUM(cust[Score]) + SUMX(sales, sales[Amount])")
    assert "cust" in store.statusMessage and "beside the large table" in store.statusMessage, store.statusMessage


# ---- OI-290: a large table draws more than 10,000 groups as memory does (scatter Details, number X-axis) ------------------
def _groups_pair(tmp_path_factory, count, with_memory=True):
    rows = [[f"D{i}", str(i), str(i % 9 + 1), "1"] for i in range(count)]  # Id, X, Amount, Qty: every row its own group
    saved = sweep.HEADERS
    sweep.HEADERS = ["Id", "X", "Amount", "Qty"]
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux16_290"), rows, with_memory=with_memory), rows
    finally:
        sweep.HEADERS = saved


@pytest.mark.parametrize("wells", [
    [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Id")],
    [("X-axis", "X"), ("Y-axis", "Amount"), ("Details", "Id")],
])
def test_a_scatter_with_30000_details_draws_the_same_points_as_memory(tmp_path_factory, wells):
    (app, memory, store), _rows = _groups_pair(tmp_path_factory, 30_000)
    drawn = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "scatter", wells)
        drawn.append(sweep.settle(app, controller, sweep.getter("scatter")))
    assert drawn[1], store.statusMessage
    assert not sweep.first_difference(drawn[0], drawn[1]), (sweep.first_difference(drawn[0], drawn[1]), store.statusMessage)
    assert len(drawn[1]) == 30_000  # plain Python: one point per Id


def test_a_scatter_with_120000_details_draws_every_point(tmp_path_factory):  # past the 100,000-row memory import limit: plain Python is the reference
    (app, _memory, store), rows = _groups_pair(tmp_path_factory, 120_000, with_memory=False)
    sweep.reset(store)
    sweep.add(store, "scatter", [("X-axis", "X"), ("Y-axis", "Amount"), ("Details", "Id")])
    points = sweep.settle(app, store, sweep.getter("scatter"))
    assert len(points) == len(rows), store.statusMessage
    want = {r[0]: (float(r[1]), float(r[2])) for r in rows}
    assert {p["label"]: (p["x"], p["y"]) for p in points} == want


@pytest.mark.parametrize("count", [15_000, 30_000])
@pytest.mark.parametrize("vtype", ["line", "column", "area"])
def test_a_number_x_axis_with_more_than_10000_values_draws_as_memory(tmp_path_factory, count, vtype):
    (app, memory, store), rows = _groups_pair(tmp_path_factory, count)
    drawn = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "X"), ("Y-axis", "Amount")])
        drawn.append(sweep.settle(app, controller, sweep.series()))
    assert drawn[1], store.statusMessage
    assert not sweep.first_difference(drawn[0], drawn[1]), (sweep.first_difference(drawn[0], drawn[1]), store.statusMessage)
    assert len(drawn[1]) == count and sum(p["value"] for p in drawn[1]) == pytest.approx(sum(float(r[2]) for r in rows))


def test_a_number_x_axis_with_120000_values_draws_every_point(tmp_path_factory):  # past the 100,000-row memory import limit: plain Python is the reference
    (app, _memory, store), rows = _groups_pair(tmp_path_factory, 120_000, with_memory=False)
    sweep.reset(store)
    sweep.add(store, "line", [("X-axis", "X"), ("Y-axis", "Amount")])
    points = sweep.settle(app, store, sweep.series())
    assert len(points) == len(rows), store.statusMessage
    assert sum(p["value"] for p in points) == pytest.approx(sum(float(r[2]) for r in rows))


# ---- OI-031: ALLSELECTED as a CALCULATE modifier inside the added column of SUMMARIZE ---------------------------------------
# UX16_pbi_answers.md, last table (reviewer's 5 expressions, Facts = facts_tables['5'] of dax_battery_hunt_review246.json)
@pytest.mark.parametrize("expression,want", [
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],"s",CALCULATE(COUNTROWS(ALLSELECTED(Facts[Note])),REMOVEFILTERS(Facts[Region]))),[s]),ALL(Facts[Sales]))', "5"),
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(SUM(Facts[Quantity]),ALLSELECTED(Facts[Note]))),[s]),Facts[Quantity]>1)', "42"),
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Region],"s",SUMX(VALUES(Facts[Note]),CALCULATE(MAX(Facts[Sales]),ALLSELECTED(Facts[Region])))),[s]),Facts[Quantity]>0)', "53.5"),
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],"s",CALCULATE(DISTINCTCOUNT(Facts[Quantity]),ALLSELECTED(Facts[Region]))),[s]),Facts[Sales]>0)', "4"),
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Quantity],"s",CALCULATE(MIN(Facts[Sales]),ALLSELECTED(Facts))),[s]),Facts[Region]<>"North")', "-7.5"),
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Note]),SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Note]))))),[s]),Facts[Region]<>"North",Facts[Note]<>"Late")', '5'),  # ux16_data/ux16_2_probe16_answered.json item 1: two nested iterators
    ('SUMX(SUMMARIZE(Facts,Facts[Region],"s",SUMX(VALUES(Facts[Region]),SUMX(VALUES(Facts[Note]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts[Region]))))),[s])', '6'),  # ux16_data/ux16_2_probe16_answered.json item 2: two nested iterators
    ('CALCULATE(SUMX(SUMMARIZE(Facts,Facts[Note],"s",SUMX(VALUES(Facts[Note]),SUMX(VALUES(Facts[Region]),CALCULATE(COUNTROWS(Facts),ALLSELECTED(Facts))))),[s]),Facts[Quantity]>1)', '6'),  # ux16_data/ux16_2_probe16_answered.json item 3: two nested iterators
])
def test_allselected_inside_a_summarize_column(expression, want):
    import parity_check

    battery = json.loads((parity_check.PARITY / "dax_battery_hunt_review246.json").read_text())
    assert parity_check.dax.local(expression, battery["facts_tables"]["5"]) == want
