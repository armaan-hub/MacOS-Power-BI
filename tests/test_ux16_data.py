"""UX16.3: the data-side rows of the UX16.1 hunt (OI-305 .. OI-309).

Expected values come from briefs/UX16_pbi_answers.md (Power BI answer check, UX16.1 rows 1-8) and from plain Python on
synthetic rows of the same shape as the hunt file; never from the app under test.
"""

from __future__ import annotations

from datetime import date

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_query_script
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.transformations import apply_transformations


def _change_type_date(values: list):
    script = 'let Source = #"S", T = Table.TransformColumnTypes(Source,{{"a", type date}}) in T'
    _, steps = parse_m_query_script(script, "S", initial_column_types={"a": "text"})
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=["a"], rows=[{"a": v} for v in values], options={}, notices=[]),
        steps,
        initial_types={"a": "text"},
    )
    return [row["a"] for row in result.rows]


# OI-305: Power BI answers, UX16_pbi_answers.md rows 1-4 (en-US default culture; guess for the guest model).
def test_oi305_text_dates_power_bi_converts():
    got = _change_type_date(["10/02/2026", "Jan 5 2026", "Dec 5 2026", "1/2/2024", "Mar 15 2026", "2026-03-04"])
    assert got == [
        date(2026, 10, 2), date(2026, 1, 5), date(2026, 12, 5), date(2024, 1, 2), date(2026, 3, 15), date(2026, 3, 4),
    ]


def test_oi305_day_over_twelve_stays_an_error():
    got = _change_type_date(["28/01/2026"])
    assert is_cell_error(got[0])


@pytest.mark.parametrize("text", [
    "2026/10/02", "10-02-2026", "10.02.2026", "13/13/2026", "02/30/2026", "Foo 5 2026", "Jan 32 2026", "Jan 5", "10/02/26",
    "5 Jan 2026", "Jan 5, 2026", "10/02/2026 10:00",
])
def test_oi305_other_shapes_not_converted(text):
    assert is_cell_error(_change_type_date([text])[0])


def test_oi305_blank_and_real_dates_unchanged():
    got = _change_type_date(["", None, date(2026, 5, 1)])
    assert got[0] is None and got[1] is None and got[2] == date(2026, 5, 1)


# OI-306: Trim after Remove top rows / Use first row as headers shows its M (Power BI answers rows 5-6: Text.Trim on text and
# on an any column is valid M).
def _rows_after(steps, headers, rows):
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=headers, rows=rows, options={}, notices=[]), steps,
        initial_types={h: "text" for h in headers},
    )
    return result.headers, [dict(r) for r in result.rows]


@pytest.mark.parametrize("reshape", [
    [{"op": "remove_top_rows", "count": 1}, {"op": "promote_headers"}],
    [{"op": "demote_headers"}],
    [{"op": "remove_top_rows", "count": 1}, {"op": "promote_headers"}, {"op": "demote_headers"}, {"op": "promote_headers"}],
])
def test_oi306_trim_after_reshaping_has_m_and_reads_back(reshape):
    from analytics_studio.power_query_m import steps_to_m_script

    headers = ["c1", "c2"]
    rows = [{"c1": "Title", "c2": "x"}, {"c1": "Region", "c2": "Item"}, {"c1": " East ", "c2": "a "}, {"c1": "West", "c2": " b"}]
    pre = _rows_after(reshape, headers, rows)
    col = pre[0][0]
    steps = list(reshape) + [{"op": "trim_text", "column": col}]
    m = steps_to_m_script(steps, "Sales", initial_column_types={h: "text" for h in headers})
    assert "Text.Trim" in m
    _, parsed = parse_m_query_script(m, "Sales", initial_column_types={h: "text" for h in headers})
    assert [s["op"] for s in parsed] == [s["op"] for s in steps]
    want = _rows_after(steps, headers, rows)
    got = _rows_after(parsed, headers, rows)
    assert got == want
    # plain Python on the same rows: the column holds no leading / trailing blanks
    assert all(r[col] == r[col].strip() for r in want[1] if isinstance(r[col], str))
