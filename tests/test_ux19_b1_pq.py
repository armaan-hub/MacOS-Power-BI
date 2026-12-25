"""UX19.B1: Power Query rows left open. Expected values come from saved Power BI answers. Synthetic data only."""

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import apply_transformations, is_cell_error
from tests.test_ux18_pq import _large_table_matches_the_small_one


def _cells(values, step):
    source = ImportCandidate("inline", ["v"], [{"v": value} for value in values], {}, [])
    return [row["v"] for row in apply_transformations(source, [step]).rows]


# OI-398: tests/pq_change_type_answers.json c0599 / c0600, a date/time value gives its date
@pytest.mark.parametrize("culture", [None, "en-US", "de-DE"])
def test_oi398_a_date_time_value_gives_its_date(culture):
    step = {"op": "convert_type", "column": "v", "type": "date"}
    if culture:
        step = {"op": "convert_type_using_locale", "column": "v", "type": "date", "culture": culture}
    got = _cells([datetime(2026, 3, 21), datetime(2024, 1, 5, 13, 45, 30), date(2026, 3, 22), "2026-03-23"], step)
    assert got == [date(2026, 3, 21), date(2024, 1, 5), date(2026, 3, 22), date(2026, 3, 23)]


# OI-375: tests/pq_convert_answers.json, Change type to Date/Time without a culture
OI375 = ["2026-01-05 10:00:00.", "2026-01-05  10:00:00", "2026-01-05 10:00:00,5", "2026-01-05 10", "20260105",
         "2026-W02-1"]


@pytest.mark.parametrize("text", OI375)
def test_oi375_text_to_date_time_equals_the_saved_answer(text):
    entry = next(e for e in json.loads(Path(__file__).with_name("pq_convert_answers.json").read_text("utf-8"))
                 if (e["target"], e["text"]) == ("datetime", text))
    got = _cells([text], {"op": "convert_type", "column": "v", "type": "datetime"})[0]
    if entry["power_bi"] == "error":
        assert is_cell_error(got)
    else:
        assert got == datetime.fromisoformat(entry["value"])


def test_oi375_large_table_gives_the_same_cells(tmp_path):
    _large_table_matches_the_small_one(tmp_path, ["2026-01-05 09:00:00", *OI375], "datetime")
