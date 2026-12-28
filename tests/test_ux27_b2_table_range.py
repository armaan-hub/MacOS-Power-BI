"""UX27.B2 OI-690: Table.Range with no row count (or ``null``) keeps every row after the offset, however long the
query result is. Expected rows are plain Python slicing of the synthetic rows."""
from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_script
from analytics_studio.transformations import apply_transformations

SIZE = 160_000


def _query() -> ImportCandidate:
    return ImportCandidate(
        kind="query", headers=["v"], rows=[{"v": i} for i in range(SIZE)], options={}, notices=[],
        source_id="q", column_types={"v": "whole_number"},
    )


@pytest.mark.parametrize("call,offset", [("0", 0), ("0, null", 0), ("10", 10), ("99999", 99999)])
def test_no_count_keeps_all_the_rest(call, offset) -> None:
    steps = parse_m_script(f'let\n    Source = #"q",\n    R = Table.Range(Source, {call})\nin\n    R', "q")
    rows = apply_transformations(_query(), steps).rows
    assert [row["v"] for row in rows] == list(range(SIZE))[offset:]


def test_saved_step_with_a_count_of_100000_keeps_that_meaning() -> None:
    rows = apply_transformations(_query(), [{"op": "keep_range_rows", "first_row": 1, "count": 100_000}]).rows
    assert [row["v"] for row in rows] == list(range(SIZE))[:100_000]
