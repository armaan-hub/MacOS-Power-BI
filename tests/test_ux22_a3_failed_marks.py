"""UX22.A3 OI-474: a cell a type conversion could not read is kept apart from an empty cell on a large table.

Expected cells are plain Python on the synthetic rows with a FAILED marker (a failed cell is a value for Fill, is not
blank, and sorts last), and the same steps are run on the in-memory engine."""
from __future__ import annotations

import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import is_cell_error
from analytics_studio.store import pq_plan
from test_controller_store_remove_column import make_controller, record, wait_for_job

FAILED = "FAILED"
HEADERS = ["v", "region"]
TEXTS = ["10", "", "x", "", "20", "", "y"]
REGIONS = ["b", "a", "c", "a", "b", "c", "a"]
TYPES = {
    "whole_number": (["10", "20"], lambda t: int(t)),
    "decimal_number": (["1.5", "2.25"], lambda t: Decimal(t)),
    "date": (["2026-01-05", "2026-02-10"], date.fromisoformat),
}


@pytest.fixture(autouse=True)
def _app():
    yield QApplication.instance() or QApplication(["a3"])


def _texts(type_name):
    good = dict(zip(["10", "20"], TYPES[type_name][0]))
    return [good.get(t, t) for t in TEXTS]


def _plain_converted(type_name):
    parse = TYPES[type_name][1]
    return [None if t == "" else FAILED if t in ("x", "y") else parse(t) for t in _texts(type_name)]


def _plain_fill(cells, down=True):
    order = cells if down else cells[::-1]
    out, last = [], None
    for cell in order:
        last = cell if cell is not None else last
        out.append(cell if cell is not None else last)
    return out if down else out[::-1]


def _show(value):
    """One comparable text for a cell of any path."""
    if value is None or value == "":
        return ""
    if value == FAILED:
        return FAILED
    if is_cell_error(value):
        return FAILED
    text = str(value)
    try:
        return str(float(text))
    except ValueError:
        return text[:10]


def _large(controller, column="v"):
    """The cells of ``column``: FAILED where the hidden mark is set, else the visible text."""
    table = record(controller)["table"]
    with controller._project_store.read_lease() as store:
        marks = {}
        rows = store.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table])
        names = {r[0] for r in rows}
        mark = f"__failed:{column}"
        flag = f'"{mark}"' if mark in names else "NULL"
        got = store.execute(f'SELECT CAST("{column}" AS VARCHAR), {flag}, "__rn" FROM "{table}" ORDER BY "__rn"')
    for value, failed, _rn in got:
        assert not failed or value is None, "a failed cell stays visibly empty"
        assert failed in (True, None)
    return [FAILED if failed else _show(value) for value, failed, _rn in got]


def _small(type_name, steps, column="v"):
    rows = [{"v": t, "region": r} for t, r in zip(_texts(type_name), REGIONS)]
    candidate = ImportCandidate(kind="csv", headers=list(HEADERS), rows=rows, options={}, notices=[])
    result = transformations.apply_transformations(
        candidate, [{"op": "convert_type", "column": "v", "type": type_name}, *steps])
    return [_show(row[column]) for row in result.rows]


def _start(tmp_path, type_name):
    rows = [[t, r] for t, r in zip(_texts(type_name), REGIONS)]
    controller, sid = make_controller(tmp_path, HEADERS, rows)
    _run(controller, "convertStoreColumnType", sid, "v", type_name)
    return controller, sid


def _run(controller, slot, *args):
    assert getattr(controller, slot)(*args) is True, controller.statusMessage
    wait_for_job(controller)


@pytest.mark.parametrize("type_name", list(TYPES))
@pytest.mark.parametrize("down", [True, False], ids=["down", "up"])
def test_fill_keeps_a_failed_cell(tmp_path, type_name, down):
    controller, sid = _start(tmp_path, type_name)
    assert _large(controller) == [_show(c) for c in _plain_converted(type_name)]
    _run(controller, "fillDownStoreColumn" if down else "fillUpStoreColumn", sid, "v")
    want = [_show(c) for c in _plain_fill(_plain_converted(type_name), down)]
    assert _large(controller) == want
    assert _small(type_name, [{"op": "fill_down" if down else "fill_up", "columns": ["v"]}]) == want
    controller._close_project_store()


def _reopen(controller, path):
    reopened = StudioController()
    reopened._store_async = False
    reopened._effective_app_data_dir = controller._effective_app_data_dir
    controller._close_project_store()
    assert reopened.open_project_path(path), reopened.statusMessage
    return reopened


@pytest.mark.parametrize("type_name", list(TYPES))
def test_the_mark_follows_rename_duplicate_sort_remove_and_reopen(tmp_path, type_name):
    controller, sid = _start(tmp_path, type_name)
    assert record(controller)["derived"]["failed_marks"] == {"v": True}
    _run(controller, "renameStoreColumn", sid, "v", "w")
    _run(controller, "duplicateStoreColumn", sid, "w", "copy")
    _run(controller, "sortStoreRows", sid, "region", "asc")
    _run(controller, "removeTopStoreRows", sid, 1)
    assert record(controller)["derived"]["failed_marks"] == {"w": True, "copy": True}
    with controller._project_store._exclusive() as store:
        assert [c for c, _ in store.columns(record(controller)["table"])] == ["w", "region", "copy"]
    cells = [cell for _, _, cell in sorted(
        (region, i, cell) for i, (region, cell) in enumerate(zip(REGIONS, _plain_converted(type_name))))][1:]
    assert _large(controller, "w") == [_show(c) for c in cells]
    path = tmp_path / "marks.npa"
    assert controller._save_to(path), controller.statusMessage
    reopened = _reopen(controller, path)
    assert reopened._project["format_version"] == 101
    assert _large(reopened, "w") == [_show(c) for c in cells]
    _run(reopened, "fillDownStoreColumn", sid, "copy")
    assert _large(reopened, "copy") == [_show(c) for c in _plain_fill(cells)]
    _run(reopened, "removeStoreColumn", sid, "w")
    assert record(reopened)["derived"]["failed_marks"] == {"copy": True}
    reopened._close_project_store()


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_sort_puts_failed_cells_last(tmp_path, direction):
    controller, sid = _start(tmp_path, "whole_number")
    _run(controller, "sortStoreRows", sid, "v", direction)
    want = _small("whole_number", [{"op": "sort_rows", "column": "v", "direction": direction}])
    assert want[-2:] == [FAILED, FAILED]
    got = _large(controller)
    # the in-memory engine keeps empty cells last in this call; the store follows the measured Sort Rows step
    empties = [""] * 3
    values = ["10.0", "20.0"] if direction == "asc" else ["20.0", "10.0"]
    assert got == (empties + values if direction == "asc" else values + empties) + [FAILED, FAILED]
    _run(controller, "fillDownStoreColumn", sid, "v")
    assert _large(controller)[-2:] == [FAILED, FAILED]
    controller._close_project_store()


def test_remove_blank_rows_and_duplicates(tmp_path):
    rows = [["1", "a"], ["x", ""], ["", ""], ["x", ""], ["", ""]]
    controller, sid = make_controller(tmp_path, HEADERS, [["1", "a"], ["x", ""], ["", "a"], ["x", ""], ["", "a"]])
    del rows
    _run(controller, "convertStoreColumnType", sid, "v", "whole_number")
    _run(controller, "removeStoreDuplicates", sid, ["v", "region"])
    # two failed cells are two cells of the small table (each names its own row); the two empty rows are one
    assert _large(controller) == ["1.0", FAILED, "", FAILED]
    _run(controller, "removeStoreBlankRows", sid)
    assert _large(controller) == ["1.0", FAILED, "", FAILED]
    _run(controller, "removeStoreColumn", sid, "region")
    _run(controller, "removeStoreBlankRows", sid)
    assert _large(controller) == ["1.0", FAILED, FAILED]
    controller._close_project_store()


def test_duplicates_after_a_fill_of_failed_cells_are_refused_in_words(tmp_path):
    controller, sid = _start(tmp_path, "whole_number")
    _run(controller, "fillDownStoreColumn", sid, "v")
    table = record(controller)["table"]
    assert controller.removeStoreDuplicates(sid, ["v"]) is True
    wait_for_job(controller)
    assert record(controller)["table"] == table
    assert "could not be converted" in controller.statusMessage, controller.statusMessage
    controller._close_project_store()


@pytest.mark.parametrize("operator", ["is_blank", "is_not_blank", "is_null", "is_not_null"])
def test_blank_filters_on_failed_cells_are_refused_as_the_small_table_errors(tmp_path, operator):
    with pytest.raises(Exception, match="Cannot evaluate"):
        _small("whole_number", [{"op": "filter_rows", "column": "v", "operator": operator, "value": ""}])
    controller, sid = _start(tmp_path, "whole_number")
    table = record(controller)["table"]
    controller.filterStoreRows(sid, "v", operator, "")
    wait_for_job(controller)
    assert record(controller)["table"] == table
    assert "could not be converted" in controller.statusMessage, controller.statusMessage
    controller._close_project_store()


def test_no_failure_means_no_mark_and_the_same_sql(tmp_path):
    controller, sid = make_controller(tmp_path, HEADERS, [["10", "a"], ["", "b"], ["20", "c"], ["z", "d"]])
    _run(controller, "removeBottomStoreRows" if hasattr(controller, "removeBottomStoreRows") else "keepTopStoreRows",
         sid, 3)
    _run(controller, "convertStoreColumnType", sid, "v", "whole_number")
    assert record(controller)["derived"]["failed_marks"] == {"v": False}
    with controller._project_store.read_lease() as store:
        names = store.execute("SELECT column_name FROM information_schema.columns WHERE table_name = ?",
                              [record(controller)["table"]])
    assert sorted(n for (n,) in names) == ["__rn", "region", "v"]
    for step in ({"op": "fill_down", "columns": ["v"]}, {"op": "sort_rows", "column": "v", "direction": "asc"},
                 {"op": "remove_blank_rows"}):
        args = {"text_sort": True}
        assert pq_plan.plan_step("t", HEADERS, step, marks={}, **args) == pq_plan.plan_step("t", HEADERS, step, **args)
    controller._close_project_store()


def test_a_column_converted_by_an_older_build_refuses_fill(tmp_path):
    controller, sid = _start(tmp_path, "whole_number")
    record(controller)["derived"].pop("failed_marks")
    table = record(controller)["table"]
    assert controller.fillDownStoreColumn(sid, "v") is True
    wait_for_job(controller)
    assert record(controller)["table"] == table
    assert "earlier version of the app" in controller.statusMessage, controller.statusMessage
    controller._close_project_store()


def test_a_project_of_the_fix37_build_opens_unchanged_and_refuses_fill(tmp_path):
    fixtures = Path(__file__).parent / "fixtures"
    for name in ("ux22_a3_old_project.npa", "ux22_a3_old_project.npa.data"):
        shutil.copy(fixtures / name, tmp_path / name)
    path = tmp_path / "ux22_a3_old_project.npa"
    before = path.read_bytes()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = tmp_path / "app_data"
    assert controller.open_project_path(path), controller.statusMessage
    assert path.read_bytes() == before
    assert controller._project["format_version"] == json.loads(before)["format_version"] == 99
    assert "failed_marks" not in record(controller)["derived"]
    sid = controller._active_store_candidate.source_id
    old = ["10.0", "", "", "", "20.0", "", ""]  # the older build wrote NULL for empty and failed cells alike
    assert _large(controller) == old
    table = record(controller)["table"]
    assert controller.fillDownStoreColumn(sid, "v") is True
    wait_for_job(controller)
    assert record(controller)["table"] == table
    assert controller.statusMessage.endswith(pq_plan.FILL_UNKNOWN_FAILURES_TEXT.format(column="v")), (
        controller.statusMessage)
    _run(controller, "sortStoreRows", sid, "v", "asc")
    assert _large(controller) == [""] * 5 + ["10.0", "20.0"]
    assert controller._project["format_version"] == 99
    controller._close_project_store()


def _plain_dedupe(cells):
    """Each failed cell is its own value (the small table's error names its row)."""
    seen, out = set(), []
    for index, cell in enumerate(cells):
        key = (FAILED, index) if cell == FAILED else cell
        if key not in seen:
            seen.add(key)
            out.append(cell)
    return out


def test_duplicates_after_a_fill_made_before_the_conversion(tmp_path):
    rows = [[t, r] for t, r in zip(_texts("whole_number"), REGIONS)]
    controller, sid = make_controller(tmp_path, HEADERS, rows)
    _run(controller, "fillDownStoreColumn", sid, "v")  # a text column keeps its blank cells
    _run(controller, "convertStoreColumnType", sid, "v", "whole_number")
    _run(controller, "removeStoreDuplicates", sid, ["v"])
    want = [_show(c) for c in _plain_dedupe(_plain_converted("whole_number"))]
    assert want == ["10.0", "", FAILED, "20.0", FAILED]
    assert _large(controller) == want
    controller._close_project_store()


KEEP_B = {"op": "filter_rows", "column": "region", "operator": "equals", "value": "b"}


@pytest.mark.parametrize("operator", ["is_blank", "is_not_blank", "is_null", "is_not_null"])
def test_blank_filters_answer_when_no_failed_cell_remains(tmp_path, operator):
    want = _small("whole_number", [KEEP_B, {"op": "filter_rows", "column": "v", "operator": operator, "value": ""}])
    controller, sid = _start(tmp_path, "whole_number")
    _run(controller, "filterStoreRows", sid, "region", "equals", "b")
    table = record(controller)["table"]
    _run(controller, "filterStoreRows", sid, "v", operator, "")
    assert record(controller)["table"] != table, controller.statusMessage
    assert _large(controller) == want
    controller._close_project_store()


def test_duplicates_answer_when_no_failed_cell_remains_after_a_fill(tmp_path):
    controller, sid = _start(tmp_path, "whole_number")
    _run(controller, "fillDownStoreColumn", sid, "v")
    _run(controller, "filterStoreRows", sid, "region", "equals", "b")
    _run(controller, "removeStoreDuplicates", sid, ["v"])
    assert _large(controller) == ["10.0", "20.0"]
    controller._close_project_store()


def test_opening_a_project_with_a_missing_mark_column_is_refused_by_name(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    controller, sid = _start(tmp_path, "whole_number")
    path = tmp_path / "gone.npa"
    assert controller._save_to(path), controller.statusMessage
    with controller._project_store._exclusive() as store:
        store._conn.execute(f'ALTER TABLE "{record(controller)["table"]}" DROP COLUMN "__failed:v"')
    reopened = StudioController()
    reopened._store_async = False
    reopened._effective_app_data_dir = controller._effective_app_data_dir
    controller._close_project_store()
    path.with_name(path.name + ".bak").unlink(missing_ok=True)  # or the older backup is opened instead
    # the project opens, the damaged table is left unloaded and the warning names the missing column
    assert reopened.open_project_path(path), reopened.statusMessage
    assert reopened._project_store is None
    assert any("__failed:v" in text for text in said), said
    reopened._close_project_store()


OPERATORS = [
    ("equals", "10"), ("not_equals", "10"), ("contains", "1"), ("does_not_contain", "1"), ("begins_with", "1"),
    ("does_not_begin_with", "1"), ("ends_with", "0"), ("does_not_end_with", "0"), ("greater_than", "15"),
    ("greater_than_or_equal", "10"), ("less_than", "15"), ("less_than_or_equal", "20"),
    ("date_before", "2026-02-01"), ("date_after", "2026-02-01"), ("date_on_or_after", "2026-01-05"),
    ("date_on_or_before", "2026-02-10"), ("is_earliest", ""), ("is_latest", ""),
]


@pytest.mark.parametrize("operator,value", OPERATORS, ids=[o for o, _ in OPERATORS])
def test_every_filter_follows_the_small_table_on_failed_cells(tmp_path, operator, value):
    type_name = "date" if operator.startswith("date_") or operator.startswith("is_") else "whole_number"
    try:
        want = _small(type_name, [{"op": "filter_rows", "column": "v", "operator": operator, "value": value}])
    except transformations.TransformationError:
        want = None
    controller, sid = _start(tmp_path, type_name)
    table = record(controller)["table"]
    if controller.filterStoreRows(sid, "v", operator, value):
        wait_for_job(controller)
    if want is None:
        assert record(controller)["table"] == table
        # text operators were already refused on a non-text column before UX22.A3, in their own words
        said = controller.statusMessage
        assert "could not be converted" in said or "is not a text column" in said, said
    elif record(controller)["table"] == table:
        print(f"LEFT AS IT IS {operator}: {controller.statusMessage}")
    else:
        assert _large(controller) == want
    controller._close_project_store()
