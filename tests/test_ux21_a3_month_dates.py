"""UX21.A3 OI-447: a large table reads month-name text as Date, as the small table does ('Jan 5, 2024' is c0295)."""
from __future__ import annotations

import pytest

from test_ux20_b1_large_dates import convert, engine_cells, make_store, run


@pytest.mark.parametrize("cells, expected", [
    (["Jan 5, 2024", "Feb 29, 2024", ""], ["2024-01-05", "2024-02-29", None]),  # tests/pq_change_type_answers.json c0295
    (["Jan 5 2026", "Dec 31 2026", "2026-01-05"], ["2026-01-05", "2026-12-31", "2026-01-05"]),  # the small table's reading
    (["Jan 5 2026", "Feb 30 2026", "Foo 5 2026"], ["2026-01-05", None, None]),
])
def test_month_name_text_to_date_on_a_large_table(tmp_path, cells, expected):
    store, headers = make_store(tmp_path, cells)
    try:
        got = run(store, headers, convert("v", "date"))
    finally:
        store.close()
    assert isinstance(got, list), got.reason
    assert got == expected == engine_cells(headers, cells, convert("v", "date"))
