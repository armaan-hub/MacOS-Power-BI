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

# d1 rows the brief names for FIX29b..d: FIX29b adds the three Parameter.Error rows, FIX29c adds d1_392, FIX29d d1_341
NAMED_B = ["d1_172", "d1_231", "d1_356"]
NAMED_LATER = ["d1_341"]

NAMED_C = ["d1_392"]

EQUAL_IDS = list(POSITIONAL_D2) + RECORD_D2 + NAMED_B + NAMED_C


@pytest.mark.parametrize("row_id", EQUAL_IDS)
def test_named_row_equals_power_bi(row_id):
    row = BY_ID[row_id]
    assert evaluate_to_text(row["expr"]) == row["pbi"], row_id


OTHER_D1 = [row["id"] for row in ROWS
            if row["id"].startswith("d1_") and row["id"] not in EQUAL_IDS and row["id"] not in NAMED_LATER]


@pytest.mark.parametrize("row_id", OTHER_D1)
def test_other_d1_row_is_equal_or_refused(row_id):
    row = BY_ID[row_id]
    got = evaluate_to_text(row["expr"])
    assert got == row["pbi"] or got.startswith("ERR:") or "E1:" in got, (row_id, got[:120])
