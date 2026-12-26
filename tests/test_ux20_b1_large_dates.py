"""UX20.B1 OI-400: Data Type on a large table. Expected: the en-US month/day reading of slash dates in
tests/pq_change_type_answers.json."""

import pytest

from tests.test_pq_plan_convert_types import convert, engine_cells, make_store, run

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
