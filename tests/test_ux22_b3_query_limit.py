"""UX22.B3 OI-477: Append and Merge take what a step result may hold (2,000,000 cells), and refuse more before they copy."""

import os
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import query_engine
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.query_engine import QueryError, append_candidates, merge_candidates

WIDE = [f"c{i}" for i in range(10)]


def table(headers, rows):
    return ImportCandidate(kind="test", headers=list(headers), rows=rows, options={}, notices=[])


def wide(count, start=0):
    return [{h: f"{start + r}-{h}" for h in WIDE} for r in range(count)]


def merged(left, right):
    return merge_candidates(left, right, left_keys=["c0"], right_keys=["k"], join_kind="left_outer")


def test_append_over_the_old_limit_answers():
    first, second = wide(60_000), wide(1_000, 60_000)
    result = append_candidates([table(WIDE, first), table(WIDE, second)])
    assert result.headers == WIDE
    assert [dict(row) for row in result.rows] == wide(61_000)  # 610,000 cells


def test_merge_over_the_old_limit_answers():
    right = [{"k": f"{r}-c0", "n": r} for r in range(0, 60_000, 2)]
    result = merged(table(WIDE, wide(60_000)), table(["k", "n"], right))
    expected = [
        {**row, "k": f"{r}-c0" if r % 2 == 0 else None, "n": r if r % 2 == 0 else None}
        for r, row in enumerate(wide(60_000))
    ]
    assert result.headers == [*WIDE, "k", "n"]
    assert [dict(row) for row in result.rows] == expected  # 720,000 cells


def test_append_over_the_step_limit_is_refused_before_any_row_is_copied(monkeypatch):
    headers = [f"c{i}" for i in range(21)]
    row = dict.fromkeys(headers, 1)
    sources = [table(headers, [row] * 50_000), table(headers, [row] * 50_000)]  # 2,100,000 cells

    def copied(_value):
        raise AssertionError("rows were copied before the limit was checked")

    monkeypatch.setattr(query_engine, "copy_rows", copied)
    with pytest.raises(QueryError, match="The appended table exceeds the 2,000,000-cell limit."):
        append_candidates(sources)


def test_merge_over_the_step_limit_is_refused():
    headers = [f"c{i}" for i in range(20)]
    left = [{**dict.fromkeys(headers, 1), "c0": "a"} for _ in range(100_000)]  # x 21 columns = 2,100,000 cells
    with pytest.raises(QueryError, match="The merged table exceeds the 2,000,000-cell limit."):
        merged(table(headers, left), table(["k"], [{"k": "a"}]))


def test_a_saved_append_over_the_old_limit_reopens_and_refreshes(tmp_path):
    app = QApplication.instance() or QApplication(["Analytics Studio tests"])

    def controller(name):
        return StudioController(app, QSettings(str(tmp_path / name), QSettings.Format.IniFormat))

    def write(path, start):  # 30,000 x 10 = 300,000 cells: each file is under the import limit
        lines = [",".join(WIDE)] + [",".join(f"{start + r}-{h}" for h in WIDE) for r in range(30_000)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    first = controller("first.ini")
    paths, ids = [tmp_path / "north.csv", tmp_path / "south.csv"], []
    for path, start in zip(paths, (0, 30_000)):
        write(path, start)
        assert first._commit_import(path, parse_file(path))
        ids.append(first.activeTableId)
    dialog = Mock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.candidate = append_candidates([first._loaded_candidates[source_id] for source_id in ids])
    dialog.source_ids = ids
    dialog.query_name = "Both"
    with patch("analytics_studio.controller.AppendQueriesDialog", return_value=dialog):
        assert first.append_queries_dialog(), first.statusMessage
    query_id = first.activeTableId
    assert first._save_to(tmp_path / "big.npa"), first.statusMessage

    reopened = controller("second.ini")
    assert reopened.open_project_path(tmp_path / "big.npa"), reopened.statusMessage
    assert [dict(row) for row in reopened._loaded_candidates[query_id].rows] == wide(60_000)
    for path, start in zip(paths, (100_000, 130_000)):
        write(path, start)
    reopened.refresh_all_sources()
    assert [dict(row) for row in reopened._loaded_candidates[query_id].rows] == wide(60_000, 100_000)


@pytest.mark.parametrize("kind", ["inner", "left_outer", "right_outer", "full_outer", "left_anti", "right_anti"])
def test_every_join_kind_answers_over_the_old_limit(kind):
    """UX28.A3 OI-517. Left keys are 0..59,999, right keys 30,000..89,999; plain Python gives the pairs of each kind."""
    left = wide(60_000)
    right = [{"k": f"{r}-c0", "n": r} for r in range(30_000, 90_000)]
    result = merge_candidates(table(WIDE, left), table(["k", "n"], right), left_keys=["c0"], right_keys=["k"], join_kind=kind)
    both = [(r, r) for r in range(30_000, 60_000)]
    only_left = [(r, None) for r in range(30_000)]
    only_right = [(None, r) for r in range(60_000, 90_000)]
    pairs = {"inner": both, "left_outer": only_left + both, "right_outer": both + only_right,
             "full_outer": only_left + both + only_right, "left_anti": only_left, "right_anti": only_right}[kind]
    empty = dict.fromkeys(WIDE)
    assert [dict(row) for row in result.rows] == [
        {**(left[a] if a is not None else empty), "k": None if b is None else f"{b}-c0", "n": b} for a, b in pairs]


def test_a_merge_of_exactly_the_cell_limit_answers():
    headers = [f"c{i}" for i in range(19)]
    left = [{**dict.fromkeys(headers, 1), "c0": "a"} for _ in range(100_000)]  # x 20 columns = 2,000,000 cells
    result = merged(table(headers, left), table(["k"], [{"k": "a"}]))
    assert len(result.rows) == 100_000 and len(result.headers) == 20
