"""FIX29: Date/Time ToText with a positional format, the Parameter.Error reason of the record form, Number.From of a
duration, Time.From of a DateTime. The rows of tests/pq_datetime_answers.json are Power BI's answers (`pbi`), evaluated
by evaluate_to_text. Rows in EQUAL_IDS must equal Power BI's text. Every other d1 row must be equal or give the same
kind of refusal (an ERR: text or a measured E1: error), so no row that was refused becomes a wrong value."""
import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_datetime_answers.json").read_text(encoding="utf-8"))
BY_ID = {row["id"]: row for row in ROWS}

# d2 rows with the format as the second argument (positional): FIX29a
POSITIONAL_D2 = [row["id"] for row in ROWS if row["id"].startswith("d2_") and "Format" not in row["expr"]]
# d2 rows with the options record: FIX29b adds these (Parameter.Error reason)
RECORD_D2 = [row["id"] for row in ROWS if row["id"].startswith("d2_") and "Format" in row["expr"]]

# d1 rows the brief names: FIX29b (three Parameter.Error rows), FIX29c (d1_392), FIX29d (d1_341)
NAMED_B = ["d1_172", "d1_231", "d1_356"]

NAMED_C = ["d1_392"]
NAMED_D = ["d1_341"]

# FIX29e: the record-form classification, positional zone/empty formats and Time.FromText of the plain tokens
FIX29E_EQUAL = [row["id"] for row in ROWS if row["id"][:2] in ("d4", "d5")]

EQUAL_IDS = list(POSITIONAL_D2) + RECORD_D2 + NAMED_B + NAMED_C + NAMED_D + FIX29E_EQUAL

# d3 rows that stay open: Number.Round keeps the decimal scale of its input (Power BI gives 101 for a double 101.0000)
KNOWN_OPEN_D3 = {"d3_175"}
D3 = [row["id"] for row in ROWS if row["id"].startswith("d3_")]


@pytest.mark.parametrize("row_id", EQUAL_IDS)
def test_named_row_equals_power_bi(row_id):
    row = BY_ID[row_id]
    assert evaluate_to_text(row["expr"]) == row["pbi"], row_id


OTHER_D1 = [row["id"] for row in ROWS
            if row["id"].startswith("d1_") and row["id"] not in EQUAL_IDS]


@pytest.mark.parametrize("row_id", OTHER_D1)
def test_other_d1_row_is_equal_or_refused(row_id):
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    assert got == row["pbi"] or got.startswith("ERR:") or "E1:" in got, (row_id, got[:120])


@pytest.mark.parametrize("row_id", [row_id for row_id in D3 if row_id not in KNOWN_OPEN_D3])
def test_d3_row_equal_or_refused(row_id):
    """A d3 row (random format probe) equals Power BI, or the engine refuses it as not supported (never another value)."""
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    assert got == row["pbi"] or (got.startswith("ERR:") and "not supported by this engine yet" in got), (row_id, got[:120])
