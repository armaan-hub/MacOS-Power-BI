"""FIX37b: list functions that read items before they call a function, PositionOfAny, Distinct and Skip reads, and
Table.FromList cells, against the measured Power BI answers in pq_lazy2_answers.json.

Every row must equal its Power BI text except the ids in ALLOWED, each with its reason.
"""

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).resolve().parent / "pq_lazy2_answers.json").read_text(encoding="utf-8"))

ALLOWED = {
    "l1_132": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l1_191": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l1_292": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_7": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_15": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_31": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_38": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_63": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_70": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_78": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_107": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_110": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_112": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_135": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_192": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_200": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_211": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_217": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_225": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_250": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_262": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_269": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_314": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_336": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_347": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_363": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_367": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_378": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_458": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_479": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_500": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_508": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_527": "Json.FromValue of a list with an error item: Power BI gives a binary (brief 4)",
    "l2_530": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_536": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_569": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
    "l2_578": "both raise, message wording differs by the first wrong item (BOTHERR, brief 4)",
    "l2_596": "List.Sort of a list with an error item: Power BI returns the count without reading (brief 4)",
}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_lazy2_answer_matches_power_bi(row):
    if row["id"] in ALLOWED:
        pytest.skip(ALLOWED[row["id"]])
    assert evaluate_to_text(row["expr"]) == row["pbi"], row["id"]
