"""UX19.B1: Power Query rows left open. Expected values come from saved Power BI answers. Synthetic data only."""

from datetime import date, datetime

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import apply_transformations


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
