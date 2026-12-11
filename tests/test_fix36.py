"""FIX36: List.Average of durations and times is the first item plus the truncated mean of the differences.

Rows are the measured Power BI answers in pq_avg_answers.json and pq_avg2_answers.json.
"""

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

HERE = Path(__file__).resolve().parent
ROWS = json.loads((HERE / "pq_avg_answers.json").read_text(encoding="utf-8")) + json.loads(
    (HERE / "pq_avg2_answers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_average_matches_power_bi(row):
    assert evaluate_to_text(row["expr"]) == row["pbi"], row["id"]
