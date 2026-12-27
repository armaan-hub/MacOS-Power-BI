"""UX25.B4 OI-488: Append and Merge give results above 100,000 rows (the limit of an imported file)."""
from __future__ import annotations

import pytest

from analytics_studio import local_table_dialogs, query_engine
from analytics_studio.file_import import MAX_DATA_ROWS, MAX_QUERY_ROWS, ImportCandidate, parse_file
from analytics_studio.query_engine import QueryError, append_candidates, merge_candidates
from analytics_studio.transformations import TransformationError, apply_transformations

from tests.test_ux25_b2_writers import app, studio  # noqa: F401
from tests.test_ux25_b3_combine import NEW, accept

ABOVE = f"{MAX_QUERY_ROWS:,}-row"


def table(rows, start=0, column="v", kind="csv"):
    return ImportCandidate(kind=kind, headers=["k", column],
                           rows=[{"k": str(i), column: "x"} for i in range(start, start + rows)], options={}, notices=[])


def test_exactly_the_limit_and_one_above():
    half = MAX_QUERY_ROWS // 2
    result = append_candidates([table(half), table(half)])
    assert len(apply_transformations(result, []).rows) == MAX_QUERY_ROWS
    with pytest.raises(QueryError, match=ABOVE):
        append_candidates([table(half), table(half + 1)])


def test_three_tables_with_different_columns_and_an_append_on_an_append():
    result = append_candidates([table(50_000), table(50_000, column="w"), table(20_000)])
    assert (len(result.rows), result.headers) == (120_000, ["k", "v", "w"])
    again = append_candidates([result, table(10_000)])
    kept = apply_transformations(again, [{"op": "sort_rows", "column": "k", "direction": "asc"},
                                         {"op": "remove_column", "column": "w"}])
    assert len(kept.rows) == 130_000


def test_merge_with_many_matches():
    left = ImportCandidate(kind="csv", headers=["k"], rows=[{"k": "a"}] * 400, options={}, notices=[])
    right = ImportCandidate(kind="csv", headers=["k"], rows=[{"k": "a"}] * 300, options={}, notices=[])
    result = merge_candidates(left, right, left_keys=["k"], right_keys=["k"], join_kind="inner")
    assert len(apply_transformations(result, []).rows) == 400 * 300
    with pytest.raises(QueryError, match=ABOVE):
        merge_candidates(left, ImportCandidate(kind="csv", headers=["k"], rows=[{"k": "a"}] * 600, options={},
                                               notices=[]), left_keys=["k"], right_keys=["k"], join_kind="inner")


def test_an_imported_table_keeps_the_import_limit():
    with pytest.raises(TransformationError, match=f"{MAX_DATA_ROWS:,}-row import limit"):
        apply_transformations(table(MAX_DATA_ROWS + 1), [])


def test_two_files_of_60000_rows_append_save_reopen_and_refresh(studio, tmp_path, monkeypatch):
    controller = studio()
    for name, start in (("left", 0), ("right", 60_000)):
        path = tmp_path / f"{name}.csv"
        path.write_text("k,v\n" + "".join(f"{i},{i % 7}\n" for i in range(start, start + 60_000)))
        assert controller._commit_import(path, parse_file(path, dict(NEW))), controller.statusMessage
    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    source = next(s for s in controller._project["data_sources"] if s.get("kind") == "query")

    def check(owner):
        rows = owner._loaded_candidates[str(source["id"])].rows
        assert (len(rows), int(rows[-1]["k"])) == (120_000, 119_999), owner.statusMessage

    check(controller)
    saved = tmp_path / "p.npa"
    assert controller._save_to(saved), controller.statusMessage
    again = studio("again")
    assert again.open_project_path(saved), again.statusMessage
    check(again)
    again.refresh_source()
    check(again)


def test_a_reference_of_an_append_above_the_import_limit_is_a_query_result_too():
    result = append_candidates([table(60_000), table(60_000)])
    reference = ImportCandidate(kind="query", headers=result.headers, rows=result.rows, options={}, notices=[])
    assert len(apply_transformations(reference, [{"op": "reverse_rows"}]).rows) == 120_000
