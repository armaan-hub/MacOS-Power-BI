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
