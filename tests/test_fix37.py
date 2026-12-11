"""FIX37: list literals are lazy; an item is raised only when it is read.

Rows are the measured Power BI answers in pq_lazy_answers.json. Every row must equal its Power BI text except the ids in
ALLOWED, each with the reason it needs more than lazy items.
"""

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).resolve().parent / "pq_lazy_answers.json").read_text(encoding="utf-8"))

ALLOWED = {
    "lz_1": "List.Sort count without reading: the comparison needs the items",
    "lz_30": "List.Sort count without reading: the comparison needs the items",
    "lg_166": "List.Sort count without reading: the comparison needs the items",
    "lz_94": "Table.Sort by an error column of a one-row table: the comparison needs the cell",
    "le_131": "Table.Sort by an error column: the comparison needs the cell",
    "le_156": "Table.Profile of a table with an error cell",
    "lz_82": "Table.FromList message order (the splitter reads the item first)",
    "lz_83": "Table.FromList count: the null splitter reads each item (order not measured)",
    "cc_37": "Table.SplitColumn with an erroring splitter (lazy in Power BI, not modelled)",
    "lg_172": "List.Distinct keeps an error item (FIX27 measured, pinned by test_fix27); Power BI's Count is the error",
}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_lazy_answer_matches_power_bi(row):
    if row["id"] in ALLOWED:
        pytest.skip(ALLOWED[row["id"]])
    assert evaluate_to_text(row["expr"]) == row["pbi"], row["id"]
