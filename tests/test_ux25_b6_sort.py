"""UX25.B6 OI-644: Sort descending + Close & Apply on an appended query must be quick and give the same cells as before."""
from __future__ import annotations

import itertools
import json
import time
from copy import deepcopy
from decimal import Decimal

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio import controller as controller_module
from analytics_studio import file_import, local_table_dialogs, query_engine, transformations
from analytics_studio.controller import StudioController, _candidate_snapshot_matches
from analytics_studio.file_import import ImportCandidate, LineagedRow
from analytics_studio.power_query_values import (
    NAN_CELL, NestedList, NestedRecord, PowerQueryCellError, cell_key, is_cell_error,
)

app = QApplication.instance() or QApplication(["b6"])
NEW = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
LIMIT = 15.0


def _v(i):
    return "" if i % 4999 == 7 else str(i % 997)


def test_sort_and_apply_at_100000_rows(tmp_path, monkeypatch):
    n = 100_000
    monkeypatch.setattr(query_engine, "MAX_QUERY_ROWS", n)
    monkeypatch.setattr(transformations, "MAX_QUERY_ROWS", n)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    c = StudioController()
    c._effective_app_data_dir = lambda: str(tmp_path / "app")
    for name, first in (("left", 0), ("right", n // 2)):
        path = tmp_path / f"{name}.csv"
        path.write_text("k,g,v,t\n" + "".join(
            f"{i},G{i % 12},{_v(i)},n{i % 50}\n" for i in range(first, first + n // 2)))
        assert c._commit_import(path, file_import.parse_file(path, dict(NEW))), c.statusMessage

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert c.append_queries_dialog() is not False, c.statusMessage

    def sort(dialog):
        names = [dialog._query_states[i]["name"] for i in dialog._query_order]
        dialog.query_list.setCurrentRow(next(i for i, x in enumerate(names) if x.startswith("Append")))
        assert dialog._add_step({"op": "sort_rows", "column": "v", "direction": "desc"}), dialog.error_label.text()
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", sort)
    query = next(s for s in c._project["data_sources"] if s.get("kind") == "query")
    assert c.selectTable(str(query["id"])), c.statusMessage
    start = time.perf_counter()
    assert c.transform_data_dialog() is not False, c.statusMessage
    seconds = time.perf_counter() - start
    print(f"\nSort + Close & Apply at {n:,} rows: {seconds:.1f} s")
    query = next(s for s in c._project["data_sources"] if s.get("kind") == "query")
    assert "sort_rows" in json.dumps(c._project, default=str)
    # OI-659: the applied cells are plain Python sorted(): v descending, blanks last, ties in appended order
    plain = [(i, f"G{i % 12}", None if _v(i) == "" else int(_v(i)), f"n{i % 50}") for i in range(n)]
    plain = sorted(plain, key=lambda r: -1 if r[2] is None else r[2], reverse=True)
    applied = [tuple(None if row[h] in ("", None) else str(row[h]) for h in ("k", "g", "v", "t"))
               for row in c._loaded_candidates[str(query["id"])].rows]
    assert applied == [tuple(None if x is None else str(x) for x in r) for r in plain]
    assert seconds < LIMIT, f"Sort + Close & Apply took {seconds:.1f} s (limit {LIMIT:.0f} s)"


def _error(row):
    return PowerQueryCellError(reason="DataFormat.Error", message="bad", value="x", target_type="whole_number", row=row)


def test_sorted_cells_equal_plain_python():
    values = [5, None, 3, 5, _error(5), 9, None, 3, -1, 5] * 5
    rows = [{"v": v, "i": i} for i, v in enumerate(values)]
    candidate = ImportCandidate(kind="csv", headers=["v", "i"], rows=deepcopy(rows), options=dict(NEW), notices=[])
    for direction in ("asc", "desc"):
        out = transformations.apply_transformations(
            candidate, [{"op": "sort_rows", "column": "v", "direction": direction}],
            initial_types={"v": "whole_number", "i": "whole_number"})
        got = [r["i"] for r in out.rows]
        blanks = [i for i, v in enumerate(values) if v is None]
        errors = [i for i, v in enumerate(values) if is_cell_error(v)]
        numbers = sorted((i for i, v in enumerate(values) if isinstance(v, int)),
                         key=lambda i: values[i], reverse=direction == "desc")
        assert [i for i in got if i not in errors and i not in blanks] == numbers
        assert sorted(got) == list(range(len(values)))
        assert [i for i in got if i in blanks] == blanks and [i for i in got if i in errors] == errors
        for row in out.rows:
            assert row["v"] == values[row["i"]]
    assert [r["i"] for r in candidate.rows] == list(range(len(values)))


def test_row_copies_are_independent():
    nested = NestedRecord(a=NestedList([1]))
    rows = [LineagedRow({"a": "x", "b": 1, "c": _error(1)}, source_rows=(("s", 1),), source_rows_truncated=True),
            LineagedRow({"a": nested, "b": Decimal("2"), "c": NAN_CELL}, source_rows=(("s", 2),)),
            {"a": "plain", "b": None, "c": 1.5}]
    rows.append(rows[0])
    memo = {}
    out = transformations.copy_rows(rows, memo)
    assert out == rows and [type(r) for r in out] == [type(r) for r in rows]
    assert [list(r) for r in out] == [list(r) for r in rows]
    assert all(a is not b for a, b in zip(out, rows))
    assert out[0] is out[3]  # as deepcopy: one object stays one object
    assert out[0].source_rows == (("s", 1),) and out[0].source_rows_truncated is True
    assert out[1]["a"] is not nested and out[1]["a"]["a"] is not nested["a"]
    assert out[1]["c"] is NAN_CELL
    out[0]["b"] = 99
    out[1]["a"]["a"].append(2)
    assert rows[0]["b"] == 1 and nested["a"] == [1]

    holder = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={}, notices=[])
    appended = query_engine.append_candidates([holder, holder])
    assert appended.rows[0] is not holder.rows[0] and appended.rows[0] is not appended.rows[1]
    appended.rows[0]["a"] = "2"
    assert holder.rows[0]["a"] == "1" and appended.rows[1]["a"] == "1"


def _old_match(left, right):
    def cell(value):
        if is_cell_error(value):
            return ("error", value.reason, value.message, cell_key(value.value), value.target_type,
                    value.culture, value.row)
        return cell_key(value)

    def rows(candidate):
        return tuple(tuple(sorted((str(k), cell(v)) for k, v in row.items())) for row in candidate.rows)

    return (left.kind == right.kind and left.headers == right.headers and left.options == right.options
            and left.notices == right.notices and rows(left) == rows(right))


def test_snapshot_match_is_the_old_answer():
    shared = "abc"
    cells = [1, 1.0, True, False, 0, Decimal("1"), Decimal("1.00"), "1", "", None, NAN_CELL, Decimal("NaN"),
             float("nan"), shared, "abd", _error(1), _error(2),
             PowerQueryCellError(reason="DataFormat.Error", message="bad", value="x", target_type="whole_number",
                                 row=1, source_rows=(("s", 9),)),
             NestedRecord(a=1), NestedRecord(a=1.0), NestedList([1])]

    def make(rows):
        candidate = ImportCandidate(kind="csv", headers=["a", "b"], rows=[], options={}, notices=[])
        candidate.rows = rows
        return candidate

    pairs = [([{"a": x, "b": shared}], [{"a": y, "b": shared}]) for x, y in itertools.product(cells, repeat=2)]
    pairs += [
        ([{"a": 1, "b": 2}], [{"b": 2, "a": 1}]),
        ([{"a": 1, "b": 2}], [{"a": 1}]),
        ([{"a": 1}], [{"a": 1, "b": 2}]),
        ([{"a": 1, "b": 2}], [{"a": 1, "c": 2}]),
        ([{"a": 1}], []),
        ([{"a": 1}], [{"a": 1}, {"a": 1}]),
        ([{1: "x"}], [{"1": "x"}]),
        ([{"a": "x"}, {"a": "y"}], [{"a": "x"}, {"a": "z"}]),
    ]
    seen = set()
    for left, right in pairs:
        a, b = make(left), make(right)
        expected = _old_match(a, b)
        seen.add(expected)
        assert _candidate_snapshot_matches(a, b) is expected, (left, right)
    assert seen == {True, False}
    assert controller_module._candidate_snapshot_matches(None, make([])) is False


def test_infer_types_and_conversion_of_repeats():
    rows = [{"a": "1", "b": "x", "c": "2026-01-02", "d": "007", "e": ""}] * 300 + [
        {"a": "2.5", "b": "1", "c": "2026-01-03", "d": "8", "e": _error(1)}]
    assert transformations.infer_column_types(list("abcde"), rows, import_rules=2) == {
        "a": "decimal_number", "b": "text", "c": "date", "d": "text", "e": "text"}
    cells = [{"a": "5"}, {"a": "x"}, {"a": "5"}, {"a": "x"}]
    transformations._convert_column(cells, "a", "whole_number")
    assert [cells[0]["a"], cells[2]["a"]] == [5, 5]
    assert [cells[1]["a"].row, cells[3]["a"].row] == [2, 4]
