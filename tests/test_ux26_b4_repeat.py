"""UX26.B4 OI-646: Table.Repeat goes up to the row limit of a query result; other table functions had no 100,000 stop."""

import pytest

from analytics_studio.file_import import MAX_QUERY_ROWS, ImportCandidate
from analytics_studio.transformations import TransformationError, apply_transformations


def run(rows: int, expression: str):
    source = ImportCandidate(kind="query", headers=["n"], rows=[{"n": n} for n in range(rows)], options={}, notices=[],
                             source_id="q")
    script = f"let\n    Source = Source,\n    Out = {expression}\nin\n    Out"
    return apply_transformations(source, [{"op": "m_script", "script": script, "source_binding": "Source"}]).rows


def test_repeat_of_an_append_above_the_import_limit() -> None:
    rows = run(75_000, "Table.Repeat(Source, 2)")
    assert len(rows) == 150_000 and rows[75_000]["n"] == 0 and rows[-1]["n"] == 74_999


def test_repeat_above_the_query_limit_is_refused() -> None:
    with pytest.raises(TransformationError, match="repeat of this size"):
        run(MAX_QUERY_ROWS // 2 + 1, "Table.Repeat(Source, 2)")
