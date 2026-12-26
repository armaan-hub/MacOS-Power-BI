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
