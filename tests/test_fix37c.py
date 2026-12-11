"""FIX37c: list equality, nested Distinct reads and speed, replayed against measured Power BI answers."""

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_lazy3_answers.json").read_text(encoding="utf-8"))

# id -> reason. Only the allowed kinds: List.Sort with an error item and Json.FromValue of a list with an error item.
ALLOWED = {
    "l3_153": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_17": "Json.FromValue of a list with an error item (not modelled)",
    "l3_189": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_190": "Json.FromValue of a list with an error item (not modelled)",
    "l3_210": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_226": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_256": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_275": "Json.FromValue of a list with an error item (not modelled)",
    "l3_295": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_313": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_336": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_350": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_384": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_398": "Json.FromValue of a list with an error item (not modelled)",
    "l3_408": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_418": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_433": "Json.FromValue of a list with an error item (not modelled)",
    "l3_443": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_447": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_481": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_85": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_91": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
    "l3_93": "List.Sort with an error item (Power BI's sort order of an error item is not modelled)",
}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_lazy3_answer_matches_power_bi(row):
    if row["id"] in ALLOWED:
        pytest.skip(ALLOWED[row["id"]])
    assert evaluate_to_text(row["expr"]) == row["pbi"], row["id"]
