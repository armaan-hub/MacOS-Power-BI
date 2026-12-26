"""UX21.A4 OI-430: one Power Query command replays and profiles once, and a step result has its own cell limit."""
import os
import random
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from analytics_studio import local_table_dialogs as L
from analytics_studio import transformations as T
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError


def candidate(headers, rows):
    return ImportCandidate(kind="csv", headers=headers, rows=rows, options={}, notices=[], source_id="s")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["tests"])


def test_sort_command_replays_the_steps_once(app, monkeypatch):
    source = candidate(["a", "b"], [{"a": str(i % 7), "b": f"t{i % 3}"} for i in range(50)])
    dialog = L.TransformDataDialog(source)
    assert dialog._add_step({"op": "sort_rows", "column": "a", "direction": "asc"})
    calls = []
    real = L.apply_transformations
    monkeypatch.setattr(L, "apply_transformations", lambda *a, **k: calls.append(len(a[1])) or real(*a, **k))
    assert dialog._add_step({"op": "sort_rows", "column": "b", "direction": "desc"})
    assert calls == [2], calls  # the new list once; the form's input is the table already shown
    expected = sorted(sorted(source.rows, key=lambda r: int(r["a"])), key=lambda r: r["b"], reverse=True)
    assert [dict(r) for r in dialog._selected_preview_candidate().rows] == expected
    assert dialog._replay_memo is None  # nothing outlives the command


def test_profile_counts_are_the_plain_python_counts(app):
    rng = random.Random(7)
    pool = ["", None, "a", "A", "1", "1.0", "x"]
    rows = [{"t": rng.choice(pool), "n": rng.choice([None, 1, 2, 3, 3]),
             "m": rng.choice([1, 1.0, True, "1", Decimal("1.0"), Decimal("1.00"), None])} for _ in range(400)]
    dialog = L.TransformDataDialog(candidate(["t", "n", "m"], rows))
    for index, column in enumerate(["t", "n", "m"]):
        values = [r[column] for r in rows if r[column] is not None and r[column] != ""]
        seen = {}
        for value in values:
            # numbers are one kind (1, 1.0, Decimal 1.00); a boolean and a text stay apart
            key = ("b", value) if type(value) is bool else ("t", value) if type(value) is str else ("n", float(value))
            seen[key] = seen.get(key, 0) + 1
        assert dialog.profile_table.item(index, 2).text() == f"{len(seen):,}", column
        assert dialog.profile_table.item(index, 3).text() == f"{sum(1 for c in seen.values() if c == 1):,}"


def test_step_result_has_its_own_limit(monkeypatch):
    headers = [f"c{i}" for i in range(10)]
    rows = [{h: "1" for h in headers} for _ in range(50_000)]
    result = T.apply_transformations(candidate(headers, rows), [{"op": "add_index_column", "new_name": "i", "start": 0, "increment": 1}])
    assert len(result.headers) == 11 and len(result.rows) == 50_000
    # a saved step result comes back in as the input of the next replay
    assert len(T.apply_transformations(result, []).rows) == 50_000
    monkeypatch.setattr(T, "MAX_CELLS", 100)
    with pytest.raises(T.TransformationError, match="100-cell import limit"):
        T.apply_transformations(candidate(headers, rows[:11]), [])


def test_an_unsupported_cell_is_still_refused():
    for bad in (float("nan"), object(), Decimal("sNaN")):
        with pytest.raises(T.TransformationError, match="unsupported cell value"):
            T.apply_transformations(candidate(["a", "b"], [{"a": "1", "b": bad}]), [])
    error = PowerQueryCellError("r", "m")
    assert T.apply_transformations(candidate(["a"], [{"a": error}]), []).rows[0]["a"] == error


def test_the_import_limit_check_still_refuses_at_500_000():
    headers = [f"c{i}" for i in range(11)]
    rows = [{h: "1" for h in headers} for _ in range(46_000)]
    with pytest.raises(T.TransformationError, match="500,000-cell import limit"):
        T._check_candidate_limits(headers, rows, max_cells=500_000)


def test_unpivot_passes_the_old_limit():
    headers = [f"c{i}" for i in range(20)]
    rows = [{h: str(n) for h in headers} for n in range(10_000)]
    result = T.apply_transformations(candidate(headers, rows), [
        {"op": "unpivot_columns", "columns": headers[10:], "attribute_name": "k", "value_name": "v"}])
    assert (len(result.rows), len(result.headers)) == (100_000, 12)  # 1,200,000 cells
    assert [result.rows[i]["k"] for i in (0, 9, 10)] == ["c10", "c19", "c10"]


def test_move_step_replays_the_new_step_list_once(app, monkeypatch):
    source = candidate(["a", "b"], [{"a": str(i % 7), "b": f"t{i % 3}"} for i in range(50)])
    dialog = L.TransformDataDialog(source)
    for new_name in ("c", "d", "e"):
        assert dialog._add_step({"op": "duplicate_column", "column": "a", "new_name": new_name})
    dialog._select_step_row(1)
    calls = []
    real = L.apply_transformations
    monkeypatch.setattr(L, "apply_transformations", lambda *a, **k: calls.append(repr(a[1])) or real(*a, **k))
    dialog._move_step(1)
    assert [s["new_name"] for s in dialog._steps] == ["c", "e", "d"]
    assert calls.count(repr(dialog._steps)) == 1, len(calls)
    assert len(calls) == len(set(calls))  # no step list replayed twice within the command
    assert dialog._replay_memo is None
