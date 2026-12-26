"""UX20.B1 OI-403 / OI-400: Data Type on a large table. Expected: tests/pq_change_type_answers.json c0599 (a date/time value
gives its date) and the same file's en-US month/day reading of slash dates."""

from datetime import datetime

import pytest

from analytics_studio.store import pq_plan
from analytics_studio.store.duck_store import DuckStore
from tests.test_pq_plan_convert_types import convert, engine_cells, make_store, run

STAMPS = [datetime(2026, 3, 21), datetime(2024, 1, 5, 13, 45, 30), datetime(2024, 1, 5, 13, 45, 30, 500000), None]


def _stamp_store(tmp_path):
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "datetime")])
    store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(STAMPS)])
    return store


def test_oi403_a_timestamp_column_to_date_gives_its_date(tmp_path):
    store = _stamp_store(tmp_path)
    try:
        got = run(store, ["id", "v"], convert("v", "date"))
    finally:
        store.close()
    assert got == ["2026-03-21", "2024-01-05", "2024-01-05", None]


def test_oi403_a_timestamp_column_to_date_time_keeps_its_value(tmp_path):
    store = _stamp_store(tmp_path)
    try:
        got = run(store, ["id", "v"], convert("v", "datetime"))
    finally:
        store.close()
    assert got == ["2026-03-21T00:00:00", "2024-01-05T13:45:30", "2024-01-05T13:45:30.500000", None]


# OI-400: slash text is month/day (en-US), as the small table reads it; what it cannot read stays a NULL
@pytest.mark.parametrize("cells, expected", [
    (["09/05/2026", "12/31/2026", "1/2/2026", ""], ["2026-09-05", "2026-12-31", "2026-01-02", None]),
    (["09/05/2026", "13/05/2026", "02/30/2026"], None),
    (["09/05/2026", "2026-01-05", "5 Jan 2026", "x", "  "], None),
])
def test_oi400_slash_text_to_date_on_a_large_table(tmp_path, cells, expected):
    store, headers = make_store(tmp_path, cells)
    try:
        got = run(store, headers, convert("v", "date"))
    finally:
        store.close()
    assert isinstance(got, list), got.reason
    assert got == engine_cells(headers, cells, convert("v", "date"))
    if expected:
        assert got == expected
    else:
        assert got[0] == "2026-09-05"
