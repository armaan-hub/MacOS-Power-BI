"""UX16.2: wrong DAX values. Expected answers are cited from /Users/armaan/pbi_scratch/briefs/UX16_pbi_answers.md (section UX16.2, saved Power BI answers) or computed in plain Python."""

from __future__ import annotations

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


def test_a_measure_naming_the_small_and_the_large_table_is_still_refused_in_words(tmp_path_factory):
    _app, memory, store, _rows = _beside_pair(tmp_path_factory)
    assert memory.create_measure("Mixed", "SUM(cust[Score]) + SUM(sales[Amount])"), memory.statusMessage
    assert not store.create_measure("Mixed", "SUM(cust[Score]) + SUM(sales[Amount])")
    assert "cust" in store.statusMessage and "beside the large table" in store.statusMessage, store.statusMessage
