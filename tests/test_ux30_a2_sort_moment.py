"""UX30.A2 OI-769: a large table sorts a date/time column by its moment. The order is plain `datetime.fromisoformat`."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ux28_b4_large_pair import column, pair, settle  # noqa: E402

CELLS = ["2026-01-05T08:30:00.025", "2026-01-05 09:00:00", "2026-01-05 08:30:00.5", "2026-01-05 08:30:00",
         "2026-01-05 08:30:00.25", "2026-01-05T08:30:00", "2026-01-05T08:30"]


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_space_and_t_sort_by_the_moment(direction):
    app, _small, large = pair("c,q\n" + "".join(f"{v},{i}\n" for i, v in enumerate(CELLS)))
    assert large._active_column_type_map()["c"] == "datetime"
    assert large.sortStoreRows(large._active_source_id, "c", direction), large.statusMessage
    settle(app, large)
    want = sorted(range(len(CELLS)), key=lambda i: datetime.fromisoformat(CELLS[i]), reverse=direction == "desc")
    assert [int(v) for v in column(app, large, "q")] == want


@pytest.mark.parametrize("zone", ["", "+04:00"])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_a_space_written_cell_with_seven_digits_sorts_by_its_hour(direction, zone):
    cells = [f"2026-01-05 10:00:00.1234567{zone}", "2026-01-05 09:00:00", "2026-01-05 08:00:00"]
    app, _small, large = pair("c,q\n" + "".join(f"{v},{i}\n" for i, v in enumerate(cells)))
    assert large.sortStoreRows(large._active_source_id, "c", direction), large.statusMessage
    settle(app, large)
    assert [int(v) for v in column(app, large, "q")] == ([2, 1, 0] if direction == "asc" else [0, 1, 2])
