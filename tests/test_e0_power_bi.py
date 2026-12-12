"""E0: #binary text forms and Culture.Current locked against Power BI Desktop (48 answers, zero refusals)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS_PATH = Path(__file__).parent / "pq_e0_answers.json"
ROWS = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))


def test_e0_answer_count() -> None:
    assert len(ROWS) == 48


@pytest.mark.parametrize("row", ROWS, ids=[str(row["key"]) for row in ROWS])
def test_e0_matches_power_bi(row: dict) -> None:
    before = V.engine_gap_count()
    actual = evaluate_to_text(row["script"])
    assert V.engine_gap_count() == before, f"key={row['key']} noted an engine gap: {row['script']}"
    assert actual == row["powerbi"], f"key={row['key']} ({row['script']})"
