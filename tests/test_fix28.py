"""FIX28: List.Union order, built-in comparers on mixed types, List.RemoveRange / InsertRange index errors, and lazy
List.Transform items. The rows of tests/pq_list_answers.json are Power BI's answers (`pbi`), evaluated by
evaluate_to_text. A row that is not listed in a skip set must be equal to its Power BI answer."""
import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = json.loads((Path(__file__).parent / "pq_list_answers.json").read_text(encoding="utf-8"))
ANSWER_ROWS = [(row["id"], row["expr"], row["pbi"]) for row in ANSWERS]

# Rows that stay unequal, with the reason (see the FIX28 brief).
SKIP_NOT_MEASURED = set()
SKIP_ITEM4_LAZY = set()


@pytest.mark.parametrize("row_id,expr,pbi", ANSWER_ROWS, ids=[row[0] for row in ANSWER_ROWS])
def test_pq_list_answer(row_id, expr, pbi):
    got = evaluate_to_text(expr)
    if row_id in SKIP_NOT_MEASURED:
        pytest.skip("not measured, see the FIX28 brief")
    if row_id in SKIP_ITEM4_LAZY:
        assert got.startswith("ERR:") or got.startswith('V:text:"TE:'), got
        return
    assert got == pbi, got
