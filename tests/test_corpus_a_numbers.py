"""Number conversions in the M engine against Power BI's saved answers (CORPA1: corpus A, ids a1_*, a2_*, a3_*).

The rows come from tests/pq_corpus_a_answers.json, _2.json and _3.json: each has "id", "m" (the M expression as Power BI saw it) and "answer"
(Power BI's answer text, including ERR lines). Each row is evaluated with evaluate_to_text and must equal the saved answer
text exactly. Pass 1 fixes the a1_* rows (number to datetime, date and time); pass 2 fixes a2_* (number to text) and a3_*
(Currency, Percentage, Int64 rounding). PENDING lists the ids a later pass still has to fix: they are expected to differ
for now (xfail) and the set must be empty when the last pass is done. KNOWN_DIFFERENT lists rows that differ, with a
reason; more than 12 rows is a stop.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_corpus_a_answers.json")
ANSWERS_2 = os.path.join(os.path.dirname(__file__), "pq_corpus_a_answers_2.json")  # b1_*: the review's Power BI answers
ANSWERS_3 = os.path.join(os.path.dirname(__file__), "pq_corpus_a_answers_3.json")  # r1_*: the second review's answers

# id -> reason. At most three rows, each differing from Power BI for the reason given.
KNOWN_DIFFERENT: dict = {
    "r1_198": "the .NET double-to-decimal model (Percentage.Type of a computed double, power 26 > 22: two-step multiply) "
              "gives ...808 where Power BI gives ...809; a half-tie in the tiny-number multiply that the model misses",
}

ROWS: list = []
for _path in (ANSWERS, ANSWERS_2, ANSWERS_3):
    with open(_path, encoding="utf-8") as handle:
        ROWS.extend(json.load(handle))

ROW_BY_ID = {row["id"]: row for row in ROWS}

# Prefixes of the ids that a later pass still has to fix. Pass 1 fixes a1_*; pass 2 fixes a2_* and a3_*. Empty once
# the last pass is done; PENDING is then empty too.
PENDING_PREFIXES: tuple = ()
PENDING: set = {row["id"] for row in ROWS if row["id"].startswith(PENDING_PREFIXES)}


def _pass_of(row_id: str) -> int:
    return 1 if row_id.startswith("a1_") else 2


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS])
def test_saved_power_bi_answer(row_id: str) -> None:
    row = ROW_BY_ID[row_id]
    got = evaluate_to_text(row["m"])
    if row_id in KNOWN_DIFFERENT:
        assert got != row["answer"], f"{row_id} is listed as different ({KNOWN_DIFFERENT[row_id]}) but now equals"
    elif row_id in PENDING:
        pytest.xfail(f"pass {_pass_of(row_id)} not done yet")
    else:
        assert got == row["answer"], f"{row_id}: Power BI {row['answer'][:300]} / ours {got[:300]}"


def test_rows_and_known_list() -> None:
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(KNOWN_DIFFERENT) <= set(ROW_BY_ID)
    assert set(PENDING) <= set(ROW_BY_ID)
    assert len(KNOWN_DIFFERENT) <= 3


def test_own_out_of_range_dates_are_clean_refusals() -> None:
    # own test (not a Power BI answer): a serial that rounds past 9999-12-31 is an engine gap, never an internal error
    # (Power BI itself fails there; the probe is not repeated on the guest)
    for source in ("Date.From(2958465.999999999)", "DateTime.From(2958465.999999999)"):
        out = evaluate_to_text(source)
        assert out.startswith("ERR:Expression.Error: The date value outside 0001-01-01 to 9999-12-31"), out
        assert "Internal" not in out


def test_own_non_finite_numbers_are_refused_not_internal() -> None:
    # own test: NaN and infinity as dates or times are an explicit engine gap
    for source in ("Date.From(0/0)", "DateTime.From(1/0)", "Time.From(0/0)"):
        out = evaluate_to_text(source)
        assert out.startswith("ERR:Expression.Error: The non-finite number as a date is not supported"), out
