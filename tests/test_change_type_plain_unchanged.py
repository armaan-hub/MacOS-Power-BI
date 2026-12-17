"""Plain Changed Type (no culture argument) keeps the results it had before the locale work (LOC1a).

The expected values were recorded by running the HEAD code (commit 0655dd5) through the same app path. The locale
converter must not change them: text is read the old way when no culture is given.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import parse_m_query_script
from analytics_studio.power_query_values import PowerQueryCellError, is_cell_error
from analytics_studio.transformations import apply_transformations

ERROR = "DataFormat.Error"

# (source text, Changed Type target, HEAD result)
HEAD_RESULTS = [
    ("1/1/50", "type date", ERROR),
    ("1/1/50", "type number", ERROR),
    ("1/1/50", "type datetime", ERROR),
    ("1/1/50", "Int64.Type", ERROR),
    ("1,234.5", "type date", ERROR),
    # UX3.2 (DT-004): Power BI reads "1,234.5" as 1234.5 (measured, tests/pq_audit1_answers.json key 275 and
    # tests/pq_convert_answers.json "1,000" / "1,000.50"); the old HEAD result was an error from our own code.
    ("1,234.5", "type number", Decimal("1234.5")),
    ("1,234.5", "type datetime", ERROR),
    ("1,234.5", "Int64.Type", 1234),  # 1234.5 rounds half to even, as the measured whole-number answers do
    ("2024-01-31T10:20:30Z", "type date", ERROR),
    ("2024-01-31T10:20:30Z", "type number", ERROR),
    ("2024-01-31T10:20:30Z", "type datetime", datetime(2024, 1, 31, 10, 20, 30, tzinfo=timezone.utc)),
    ("2024-01-31T10:20:30Z", "Int64.Type", ERROR),
    ("20240131", "type date", date(2024, 1, 31)),
    ("20240131", "type number", Decimal("20240131")),
    ("20240131", "type datetime", datetime(2024, 1, 31, 0, 0)),
    ("20240131", "Int64.Type", 20240131),
]


def _app_value(source: str, target: str):
    script = f'let Source = #"S", T = Table.TransformColumnTypes(Source,{{{{"a", {target}}}}}) in T'
    _, steps = parse_m_query_script(script, "S", initial_column_types={"a": "text"})
    result = apply_transformations(
        ImportCandidate(kind="csv", headers=["a"], rows=[{"a": source}], options={}, notices=[]),
        steps,
        initial_types={"a": "text"},
    )
    return result.rows[0]["a"]


@pytest.mark.parametrize("source, target, expected", HEAD_RESULTS)
def test_plain_change_type_matches_head(source, target, expected):
    value = _app_value(source, target)
    if expected == ERROR:
        assert isinstance(value, PowerQueryCellError), value
        assert value.reason == ERROR
        return
    assert not is_cell_error(value), value
    assert value == expected
    assert type(value) is type(expected)
