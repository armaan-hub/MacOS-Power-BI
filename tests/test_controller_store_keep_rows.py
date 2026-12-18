"""E1a-3: Keep columns, Keep top rows and Remove top rows on a store-backed CSV table.

Every test imports a real CSV through the real large-import path, runs the real command on a real
StudioController and reads the real store, project file and controller state. A broken rule shows as an
AssertionError (a refusal that is not made, a table that is not reclaimed, a cell that is wrong, a row count
that is stale).
"""

from __future__ import annotations

import csv
import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, ProjectFileError, load_project, validate_project
from analytics_studio.store import stats as store_stats
from analytics_studio.store.base import StoreError
from analytics_studio.store.duck_store import DuckStore
from analytics_studio.store.session import ProjectStore
from tests.store_column_step_support import (
    BUSY_TEXT,
    FIXTURES,
    HEADERS,
    ROWS,
    assert_unchanged,
    derived_name,
    expected_cells,
    export_rows,
    file_hash,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    remove,
    rename,
    run,
    set_measure,
    slow_ctas,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_column_steps import NOT_BLOCKED_CASES, refuse
from tests.test_controller_store_remove_column import REFERENCE_CASES, _measure

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

WIDE = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 31)]  # 30 rows: big enough for the row steps to cut
# E1a-4 fix 1: the controller always plans a row step against the store limit, so a negative count names 1,000,000.
STORE_RANGE_TEXT = "Transformation step 1 needs a whole number from 0 to 1,000,000."
# E1a-4: a count above the engine's 100,000 is planned against the store's own limit (1,000,000 rows).
STORE_COUNT_TEXT = (
    "The number of rows must be a whole number from 0 to 1,000,000, the most a large-data table can hold. "
    "This table has 7 rows."
)
WHOLE_TEXT = "The number of rows must be a whole number."


def keep_columns(controller: StudioController, sid: str, columns: list[str]) -> bool:
    return run(controller, "keepStoreColumns", sid, columns)


def keep_top(controller: StudioController, sid: str, count: Any) -> bool:
    return run(controller, "keepTopStoreRows", sid, count)


def remove_top(controller: StudioController, sid: str, count: Any) -> bool:
    return run(controller, "removeTopStoreRows", sid, count)


def reopen(project_path: Path) -> StudioController:
    reopened = StudioController()
    reopened._store_async = False
    assert reopened.open_project_path(project_path) is True
    assert reopened._source_load_errors == {}
    return reopened


def csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    return rows[0], rows[1:]


def rn_values(controller: StudioController) -> list[int]:
    table = controller._active_store_candidate.store_table
    return [int(r[0]) for r in controller._project_store.store.execute(f'SELECT "__rn" FROM "{table}" ORDER BY "__rn"', [])]


def stat_rows(controller: StudioController) -> int:
    return controller._active_store_candidate.stats.rows


# One entry per command (on the 7-row default table): how to run it, what the table looks like afterwards, the texts.
COMMANDS: dict[str, dict[str, Any]] = {
    "keep_columns": {
        "run": lambda c, sid: keep_columns(c, sid, ["qty", "id"]),
        "start": lambda c, sid: c.keepStoreColumns(sid, ["qty", "id"]),
        "again": lambda c, sid: c.keepStoreColumns(sid, ["id"]),
        "headers": ["id", "qty"],
        "rows": ROWS,
        "step": {"op": "keep_columns", "columns": ["qty", "id"]},
        "name": "Keep columns",
        "canceled": "Keep columns canceled.",
        "failed": "Could not keep the columns. The table was not changed.",
        "failed_prefix": "Could not keep the columns",
        "disk": "Not enough free disk space to keep only these columns.",
        "status": "Kept 2 columns, removed 2: 2 columns, 7 rows.",
    },
    "keep_top": {
        "run": lambda c, sid: keep_top(c, sid, 3),
        "start": lambda c, sid: c.keepTopStoreRows(sid, 3),
        "again": lambda c, sid: c.keepTopStoreRows(sid, 2),
        "headers": HEADERS,
        "rows": ROWS[:3],
        "step": {"op": "keep_top_rows", "count": 3},
        "name": "Keep top rows",
        "canceled": "Keep top rows canceled.",
        "failed": "Could not keep the top rows. The table was not changed.",
        "failed_prefix": "Could not keep the top rows",
        "disk": "Not enough free disk space to keep the top rows.",
        "status": "Kept the top 3 rows: 4 columns, 3 rows.",
    },
    "remove_top": {
        "run": lambda c, sid: remove_top(c, sid, 3),
        "start": lambda c, sid: c.removeTopStoreRows(sid, 3),
        "again": lambda c, sid: c.removeTopStoreRows(sid, 1),
        "headers": HEADERS,
        "rows": ROWS[3:],
        "step": {"op": "remove_top_rows", "count": 3},
        "name": "Remove top rows",
        "canceled": "Remove top rows canceled.",
        "failed": "Could not remove the top rows. The table was not changed.",
        "failed_prefix": "Could not remove the top rows",
        "disk": "Not enough free disk space to remove the top rows.",
        "status": "Removed the top 3 rows: 4 columns, 4 rows.",
    },
}
COMMAND_IDS = list(COMMANDS)


def cells(command: str) -> list[list[str]]:
    spec = COMMANDS[command]
    return expected_cells(HEADERS, spec["rows"], spec["headers"])


# ------------------------------------------------------------------ success, save, close, reopen


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_command_save_close_reopen(tmp_path: Path, command: str) -> None:
    spec = COMMANDS[command]
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Count", "COUNTROWS(sales)")
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        expected_count = str(len(spec["rows"]))
        expected_qty = str(sum(r[3] for r in spec["rows"]))
        assert COMMANDS[command]["run"](controller, sid) is True, controller.statusMessage
        assert controller.statusMessage == spec["status"]
        assert controller.dirty is True
        assert controller._active_store_candidate.headers == spec["headers"]
        assert record(controller)["derived"]["steps"] == [spec["step"]]
        assert table_rows(controller) == cells(command)
        # Every place that holds the row count says the new count; the measures were recomputed from the kept rows.
        count = len(spec["rows"])
        assert controller._active_store_candidate.row_count == record(controller)["row_count"] == count
        assert stat_rows(controller) == count == controller.rowCount == controller._store_table_model._total_rows
        assert controller._measure_values["Count"] == expected_count
        assert controller._measure_values["Qty Total"] == expected_qty
        assert controller.headers == spec["headers"] and controller.columnCount == len(spec["headers"])
        assert export_rows(controller, tmp_path / "out.csv") == [spec["headers"], *cells(command)]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1)])
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == spec["headers"]
            assert reopened._active_store_candidate.row_count == count
            assert record(reopened)["derived"]["steps"] == [spec["step"]]
            assert table_rows(reopened) == cells(command)
            assert reopened._measure_values["Count"] == expected_count
            assert reopened._measure_values["Qty Total"] == expected_qty
            assert export_rows(reopened, tmp_path / "out2.csv") == [spec["headers"], *cells(command)]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_keep_columns_keeps_the_source_order_and_records_the_listed_order(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_columns(controller, sid, ["qty", "region", "id"]) is True
        assert controller._active_store_candidate.headers == ["id", "region", "qty"], "the engine returns the source order"
        assert record(controller)["derived"]["steps"] == [{"op": "keep_columns", "columns": ["qty", "region", "id"]}]
        assert list(record(controller)["column_types"]) == ["id", "region", "qty"] or set(record(controller)["column_types"]) == {"id", "region", "qty"}
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, ["id", "region", "qty"])
        assert controller.statusMessage == "Kept 3 columns, removed 1: 3 columns, 7 rows."
    finally:
        controller._close_project_store()


def test_keep_columns_remaps_the_bookkeeping_of_the_removed_columns(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        model = controller._project["model"]["tables"][0]
        model["column_summarizations"] = {"amount": "sum", "qty": "sum"}
        model["hidden_columns"] = ["amount", "qty"]
        assert keep_columns(controller, sid, ["id", "qty"]) is True
        model = controller._project["model"]["tables"][0]  # the swap replaced the project dict
        for holder in (model, record(controller)):
            assert set(holder["column_types"]) == {"id", "qty"}
        assert model["column_summarizations"] == {"qty": "sum"}
        assert model["hidden_columns"] == ["qty"]
    finally:
        controller._close_project_store()


def test_keep_top_rows_keeps_the_first_rows_in_order_and_remove_top_rows_renumbers(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        _, source = csv_rows(tmp_path / "sales.csv")
        assert keep_top(controller, sid, 12) is True
        assert table_rows(controller) == source[:12]
        assert rn_values(controller) == list(range(12))
        assert remove_top(controller, sid, 5) is True
        assert table_rows(controller) == source[5:12], "the rows kept are the 6th to the 12th of the source file"
        assert rn_values(controller) == list(range(7)), "the row numbers must start again at 0 with no gap"
        assert record(controller)["row_count"] == 7 == controller._active_store_candidate.row_count
        assert record(controller)["derived"]["steps"] == [
            {"op": "keep_top_rows", "count": 12}, {"op": "remove_top_rows", "count": 5}]
    finally:
        controller._close_project_store()


def test_a_measure_after_a_row_step_equals_the_value_computed_from_the_source_rows(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        _, source = csv_rows(tmp_path / "sales.csv")
        set_measure(controller, "Count", "COUNTROWS(sales)")
        set_measure(controller, "Total Amount", "SUM(sales[amount])")
        def total(rows: list[list[str]]) -> str:
            return f"{sum(int(r[2]) for r in rows):,}"

        assert controller._measure_values == {"Count": "30", "Total Amount": total(source)}
        assert remove_top(controller, sid, 10) is True
        assert controller._measure_values == {"Count": "20", "Total Amount": total(source[10:])}
        assert keep_top(controller, sid, 4) is True
        assert controller._measure_values == {"Count": "4", "Total Amount": total(source[10:14])}
    finally:
        controller._close_project_store()


def test_a_row_step_updates_the_grid_pages_and_the_model_row_count(tmp_path: Path) -> None:
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = controller._store_table_model
        assert grid.pageCount == 3
        grid.nextPage()
        assert grid.currentPage == 2
        assert keep_top(controller, sid, 700) is True
        assert grid._total_rows == 700 and grid.pageCount == 2 and controller.rowCount == 700
        assert grid.currentPage == 1, "the grid goes back to the first page when the row count changes"
        assert grid._rows[0]["id"] == "1"
        assert remove_top(controller, sid, 650) is True
        assert grid._total_rows == 50 and grid.pageCount == 1 and controller.rowCount == 50
        assert grid._rows[0]["id"] == "651"
    finally:
        controller._close_project_store()


def test_a_row_step_resets_the_page_but_a_column_step_keeps_it(tmp_path: Path) -> None:
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = controller._store_table_model
        grid.nextPage()
        assert keep_columns(controller, sid, ["id", "region", "qty"]) is True
        assert grid.currentPage == 2, "a command that leaves the row count alone keeps the page"
        assert remove_top(controller, sid, 0) is True
        assert grid.currentPage == 2, "a row step that removes nothing keeps the page too"
        assert remove_top(controller, sid, 100) is True
        assert grid.currentPage == 1 and grid._total_rows == 1100
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains with the earlier steps


def test_a_chain_of_every_kind_of_step_gives_the_right_cells_and_survives_a_reopen(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        _, source = csv_rows(tmp_path / "sales.csv")
        set_measure(controller, "Total Qty", "SUM(sales[qty])")
        set_measure(controller, "Count", "COUNTROWS(sales)")
        index = {h: i for i, h in enumerate(HEADERS)}

        def table_is(headers: list[str], rows: list[list[str]], source_of: dict[str, str] | None = None) -> None:
            assert controller._active_store_candidate.headers == headers
            mapping = source_of or {}
            assert table_rows(controller) == [[r[index[mapping.get(h, h)]] for h in headers] for r in rows]

        assert remove(controller, sid, "region") is True
        table_is(["id", "amount", "qty"], source)
        assert keep_top(controller, sid, 20) is True
        table_is(["id", "amount", "qty"], source[:20])
        assert rename(controller, sid, "amount", "total") is True
        table_is(["id", "total", "qty"], source[:20], {"total": "amount"})
        assert remove_top(controller, sid, 5) is True
        table_is(["id", "total", "qty"], source[5:20], {"total": "amount"})
        assert keep_columns(controller, sid, ["total", "qty"]) is True
        table_is(["total", "qty"], source[5:20], {"total": "amount"})
        assert move(controller, sid, "total", "right") is True
        table_is(["qty", "total"], source[5:20], {"total": "amount"})
        expected = {"Total Qty": f"{sum(int(r[3]) for r in source[5:20]):,}", "Count": "15"}
        assert controller._measure_values == expected
        steps = record(controller)["derived"]["steps"]
        assert [s["op"] for s in steps] == [
            "remove_column", "keep_top_rows", "rename_column", "remove_top_rows", "keep_columns", "reorder_columns"]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 6)])
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert record(reopened)["derived"]["steps"] == steps
            assert reopened._active_store_candidate.headers == ["qty", "total"]
            assert table_rows(reopened) == [[r[index["qty"]], r[index["amount"]]] for r in source[5:20]]
            assert reopened._measure_values == expected
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_the_saved_file_with_every_new_op_passes_the_validator(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        assert keep_columns(controller, sid, ["id", "amount"]) is True
        assert keep_top(controller, sid, 20) is True
        assert remove_top(controller, sid, 2) is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        steps = saved["data_sources"][0]["store"]["derived"]["steps"]
        assert [s["op"] for s in steps] == ["keep_columns", "keep_top_rows", "remove_top_rows"]
        validate_project(json.loads(json.dumps(saved)))
        loaded, recovered = load_project(project_path)
        assert recovered is False and loaded["data_sources"][0]["store"]["derived"]["steps"] == steps
        # The validator refuses a count it cannot replay and a column list with a repeated name.
        for broken, change in (
            ("count", lambda p: p["data_sources"][0]["store"]["derived"]["steps"].__setitem__(
                1, {"op": "keep_top_rows", "count": 1_000_001})),
            ("columns", lambda p: p["data_sources"][0]["store"]["derived"]["steps"].__setitem__(
                0, {"op": "keep_columns", "columns": ["id", "id"]})),
        ):
            project = json.loads(json.dumps(saved))
            change(project)
            with pytest.raises(ProjectFileError):
                validate_project(project)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the 0-row table


def test_keeping_zero_rows_leaves_a_working_empty_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Count", "COUNTROWS(sales) + 0")
        set_measure(controller, "Blank", "COUNTROWS(sales)")
        assert keep_top(controller, sid, 0) is True
        assert controller.statusMessage == "Kept the top 0 rows: 4 columns, 0 rows."
        candidate = controller._active_store_candidate
        assert candidate.row_count == 0 == record(controller)["row_count"] == controller.rowCount
        assert stat_rows(controller) == 0 and all(c.rows == 0 for c in candidate.stats.columns)
        assert table_rows(controller) == []
        grid = controller._store_table_model
        assert grid._total_rows == 0 and grid.pageCount == 0 and grid._rows == []
        assert controller._measure_values["Count"] == "0"
        assert controller._measure_values["Blank"] == "—", "COUNTROWS of an empty table is blank, as for an empty in-memory table"
        assert export_rows(controller, tmp_path / "empty.csv") == [HEADERS]
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == 0
            assert reopened._active_store_candidate.headers == HEADERS
            assert table_rows(reopened) == []
            assert reopened._measure_values["Count"] == "0"
            assert record(reopened)["derived"]["steps"] == [{"op": "keep_top_rows", "count": 0}]
            # The empty table can be changed further.
            assert rename(reopened, sid, "region", "area") is True
            assert keep_columns(reopened, sid, ["id", "area"]) is True
            assert remove_top(reopened, sid, 4) is True
            assert reopened._active_store_candidate.headers == ["id", "area"]
            assert reopened._active_store_candidate.row_count == 0
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_removing_every_row_leaves_an_empty_table_and_a_count_beyond_the_table_is_allowed(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 1000) is True
        assert controller._active_store_candidate.row_count == 7 and table_rows(controller) == cells_all()
        assert remove_top(controller, sid, 7) is True
        assert controller._active_store_candidate.row_count == 0 and table_rows(controller) == []
        assert remove_top(controller, sid, 1000) is True
        assert controller._active_store_candidate.row_count == 0
        assert record(controller)["derived"]["steps"] == [
            {"op": "keep_top_rows", "count": 1000}, {"op": "remove_top_rows", "count": 7},
            {"op": "remove_top_rows", "count": 1000}]
    finally:
        controller._close_project_store()


def cells_all() -> list[list[str]]:
    return [[str(v) for v in r] for r in ROWS]


def test_the_count_limits_come_from_the_engine(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        for command in (keep_top, remove_top):
            for bad, text in ((-1, STORE_RANGE_TEXT), ("-5", STORE_RANGE_TEXT), (1_000_001, STORE_COUNT_TEXT),
                              ("1000001", STORE_COUNT_TEXT), (10_000_000, STORE_COUNT_TEXT)):
                refuse(controller, lambda: getattr(controller, "keepTopStoreRows" if command is keep_top else "removeTopStoreRows")(sid, bad),
                       text, before)
        assert keep_top(controller, sid, 100_000) is True, "100,000 is the limit and is allowed"
        assert remove_top(controller, sid, " 2 ") is True, "text of digits with spaces is read as a number"
        assert controller._active_store_candidate.row_count == 5
        assert record(controller)["derived"]["steps"] == [
            {"op": "keep_top_rows", "count": 100_000}, {"op": "remove_top_rows", "count": 2}]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("bad", ["abc", "", "2.5", 2.5, "1e3", True, None, [3], "3 rows", "٣"])
@pytest.mark.parametrize("method", ["keepTopStoreRows", "removeTopStoreRows"])
def test_a_count_that_is_not_a_whole_number_is_refused_by_name(tmp_path: Path, method: str, bad: Any) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        refuse(controller, lambda: getattr(controller, method)(sid, bad), WHOLE_TEXT)
        assert getattr(controller, method)(sid, 2.0) is True, "a whole number that arrives as a float is a whole number"
        wait_for_job(controller)
        assert controller._active_store_candidate.row_count in (2, 5)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ keep columns refusals


def test_keep_columns_refusals_name_the_reason(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        start = controller.keepStoreColumns
        refuse(controller, lambda: start(sid, ["id", "nope"]), "Column 'nope' does not exist.", before)
        refuse(controller, lambda: start(sid, ["REGION"]), "Column 'REGION' does not exist.", before)
        refuse(controller, lambda: start(sid, []), "Transformation step 1 needs one or more column names.", before)
        refuse(controller, lambda: start(sid, [""]), "Transformation step 1 needs one or more column names.", before)
        refuse(controller, lambda: start(sid, None), "Transformation step 1 needs one or more column names.", before)
        refuse(controller, lambda: start(sid, ["id", "id"]), "Transformation step 1 contains a duplicate column name.", before)
        # E1a-4: a list that keeps every column is no longer refused (the engine accepts it); see test_controller_store_e1a4_followups.
        assert keep_columns(controller, sid, ["id"]) is True
        assert controller._active_store_candidate.headers == ["id"]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("change,text", [pytest.param(c, t, id=i) for i, c, t in REFERENCE_CASES])
def test_keep_columns_is_blocked_by_every_kind_of_reference_to_a_removed_column(tmp_path: Path, change: Any, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        change(controller._project, sid)
        refuse(controller, lambda: controller.keepStoreColumns(sid, ["id", "amount", "qty"]), text)
        # The same reference is no obstacle when its column stays.
        assert keep_columns(controller, sid, ["id", "region"]) is True
    finally:
        controller._close_project_store()


def test_keep_columns_names_the_first_blocking_place_of_the_removed_set_and_counts_the_rest(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _measure(controller._project, sid)
        controller._project["model"]["tables"][0]["key_column"] = "region"
        refuse(controller, lambda: controller.keepStoreColumns(sid, ["id"]),
               "Cannot remove column 'region': it is still used by measure 'Total' (and 1 more place).")
        controller._project["model"]["measures"] = [{"name": "Qty", "expression": "SUM(sales[qty])"}]
        controller._project["model"]["tables"][0]["key_column"] = None
        refuse(controller, lambda: controller.keepStoreColumns(sid, ["id", "amount"]),
               "Cannot remove column 'qty': it is still used by measure 'Qty'.")
        assert keep_columns(controller, sid, ["id", "qty"]) is True
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["keep_top", "remove_top"])
@pytest.mark.parametrize("change", NOT_BLOCKED_CASES)
def test_row_steps_are_not_blocked_by_references_and_leave_them_alone(tmp_path: Path, change: Any, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        change(controller._project, sid)
        project_before = json.dumps(controller._project["model"], sort_keys=True)
        assert COMMANDS[command]["run"](controller, sid) is True, controller.statusMessage
        assert json.dumps(controller._project["model"], sort_keys=True) == project_before
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals common to every command


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_when_the_store_is_busy(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert COMMANDS[command]["start"](controller, sid) is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
        controller._large_import_job = object()
        try:
            assert COMMANDS[command]["start"](controller, sid) is False
            assert controller.statusMessage == BUSY_TEXT
        finally:
            controller._large_import_job = None
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_when_the_disk_is_low(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        size = os.path.getsize(controller._project_store.path)
        monkeypatch.setattr(StudioController, "_store_free_space", lambda self, d: int(size * 1.1) - 1)
        refuse(controller, lambda: COMMANDS[command]["start"](controller, sid), COMMANDS[command]["disk"])
        monkeypatch.setattr(StudioController, "_store_free_space", lambda self, d: size * 2)
        assert COMMANDS[command]["run"](controller, sid) is True
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_parquet_tables(tmp_path: Path, command: str) -> None:
    import duckdb

    path = tmp_path / "p.parquet"
    connection = duckdb.connect()
    connection.execute(f"COPY (SELECT 1 AS a, 'x' AS b UNION ALL SELECT 2, 'y') TO '{path}' (FORMAT parquet)")
    connection.close()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    try:
        assert controller._import_large(path, {"kind": "parquet", "options": {}}) is True
        wait_for_job(controller)
        sid = controller._active_store_candidate.source_id
        calls = {
            "keep_columns": lambda: controller.keepStoreColumns(sid, ["a"]),
            "keep_top": lambda: controller.keepTopStoreRows(sid, 1),
            "remove_top": lambda: controller.removeTopStoreRows(sid, 1),
        }
        refuse(controller, calls[command], f"{COMMANDS[command]['name']} is not available for Parquet tables yet.")
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_in_memory_tables_and_unknown_tables(tmp_path: Path, command: str) -> None:
    from analytics_studio.file_import import parse_file

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    try:
        assert controller._commit_import(source, parse_file(source)) is True
        sid = controller._active_source_id
        before = json.dumps(controller._project, sort_keys=True, default=str)
        calls = {
            "keep_columns": (lambda t: controller.keepStoreColumns(t, ["a"]), lambda: controller.keepOnlyActiveStoreColumn("a")),
            "keep_top": (lambda t: controller.keepTopStoreRows(t, 1), lambda: controller.keepTopActiveStoreRows(1)),
            "remove_top": (lambda t: controller.removeTopStoreRows(t, 1), lambda: controller.removeTopActiveStoreRows(1)),
        }
        by_table, active = calls[command]
        name = COMMANDS[command]["name"]
        assert by_table(sid) is False
        assert controller.statusMessage == f"{name} is available only for large-data tables imported from CSV."
        assert active() is False
        assert controller.statusMessage == f"{name} is available only for large-data tables imported from CSV."
        assert by_table("no such table") is False
        assert controller.statusMessage == "The table was not found."
        assert json.dumps(controller._project, sort_keys=True, default=str) == before
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_a_store_source_of_another_kind_and_a_table_that_is_not_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        name = COMMANDS[command]["name"]
        controller._project["data_sources"][0]["kind"] = "json"
        refuse(controller, lambda: COMMANDS[command]["start"](controller, sid),
               f"{name} is available only for large-data tables imported from CSV.")
        controller._project["data_sources"][0]["kind"] = "csv"
        monkeypatch.setattr(controller, "_active_store_candidate", None)
        before = snapshot(controller)
        assert COMMANDS[command]["start"](controller, sid) is False
        assert controller.statusMessage == "Open the large-data table first."
        assert before["project"] == snapshot(controller)["project"]
    finally:
        monkeypatch.undo()
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_the_table_can_be_named_by_store_table_or_model_name(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        starts = {
            "keep_columns": lambda ref: controller.keepStoreColumns(ref, ["qty", "id"]),
            "keep_top": lambda ref: controller.keepTopStoreRows(ref, 3),
            "remove_top": lambda ref: controller.removeTopStoreRows(ref, 3),
        }
        assert starts[command](record(controller)["table"]) is True
        wait_for_job(controller)
        assert table_rows(controller) == cells(command)
        second = controller.keepStoreColumns("sales", ["id"]) if command == "keep_columns" else starts[command]("sales")
        assert second is True
        wait_for_job(controller)
        assert len(record(controller)["derived"]["steps"]) == 2
    finally:
        controller._close_project_store()


def _set_up_cap(controller: StudioController, steps: int) -> None:
    rec = record(controller)
    rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                      "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                      "steps": [{"op": "keep_top_rows", "count": 5}] * steps}


CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_a_257th_step(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert COMMANDS[command]["run"](controller, sid) is True  # the 256th step
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        refuse(controller, lambda: COMMANDS[command]["again"](controller, sid), CAP_TEXT)
    finally:
        controller._close_project_store()


def test_the_256_cap_counts_the_new_ops_with_the_old_ones(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 5)
        assert keep_columns(controller, sid, ["id", "region", "amount"]) is True
        assert remove_top(controller, sid, 1) is True
        assert rename(controller, sid, "amount", "total") is True
        assert keep_top(controller, sid, 20) is True
        assert move(controller, sid, "total", "left") is True
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        for start in (lambda: controller.keepStoreColumns(sid, ["id"]),
                      lambda: controller.keepTopStoreRows(sid, 2),
                      lambda: controller.removeTopStoreRows(sid, 1),
                      lambda: controller.removeStoreColumn(sid, "id"),
                      lambda: controller.moveStoreColumn(sid, "id", "right")):
            refuse(controller, start, CAP_TEXT)
        project = json.loads(json.dumps(controller._project))
        project["data_sources"][0]["store"]["derived"]["steps"].append({"op": "keep_top_rows", "count": 1})
        with pytest.raises(ProjectFileError):
            validate_project(project)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel and failure leave nothing


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_cancel_at_the_ctas_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = DuckStore.create_table_as_select

        def cancelling(self, name, select_sql, *, expected_headers, cancel_event=None):
            controller._project_store.request_cancel()
            return real(self, name, select_sql, expected_headers=expected_headers, cancel_event=cancel_event)

        monkeypatch.setattr(DuckStore, "create_table_as_select", cancelling)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert controller.statusMessage == COMMANDS[command]["canceled"]
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_cancel_after_the_table_exists_drops_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: dict[str, Any] = {}
        real = store_stats.compute_table_stats

        def cancelling(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            controller._project_store.request_cancel()
            return real(store, table, column_types, **kwargs)

        monkeypatch.setattr(store_stats, "compute_table_stats", cancelling)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen["existed"] is True
        assert controller.statusMessage == COMMANDS[command]["canceled"]
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_cancel_of_a_really_running_ctas_leaves_nothing_and_a_retry_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert COMMANDS[command]["start"](controller, sid) is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            controller._large_import_job.cancel()
            wait_for_job(controller)
        assert stats_started == [], "the cancel did not interrupt the running statement: the table was built and measured"
        assert controller.statusMessage == COMMANDS[command]["canceled"]
        assert_unchanged(controller, before)
        assert derived_name(controller, sid, 1) not in tables(controller)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert table_rows(controller) == cells(command)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_in_stats_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: dict[str, Any] = {}

        def failing(store, table, column_types, **kwargs):
            seen["existed"] = store.has_table(table)
            raise StoreError("stats broke")

        monkeypatch.setattr(store_stats, "compute_table_stats", failing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen["existed"] is True
        assert controller.statusMessage == "stats broke"
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_in_store_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: list[tuple[str, int]] = []

        def failing(self, table, headers, physical_types, row_count):
            seen.append((table, row_count))
            raise StoreError(f"Table '{table}' does not match.")

        monkeypatch.setattr(ProjectStore, "validate_table", failing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen == [(derived_name(controller, sid, 1), len(COMMANDS[command]["rows"]))], \
            "the new table must be validated before the swap, with its own row count"
        assert controller.statusMessage == f"{COMMANDS[command]['failed_prefix']}: Table '{seen[0][0]}' does not match."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_in_project_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    import analytics_studio.controller as controller_module

    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: list[dict[str, Any]] = []

        def failing(project: dict[str, Any]) -> dict[str, Any]:
            seen.append(project)
            raise ProjectFileError("the project is not valid")

        monkeypatch.setattr(controller_module, "validate_project", failing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert len(seen) == 1, "the next project must be validated once before anything is swapped"
        assert seen[0]["data_sources"][0]["store"]["table"] == derived_name(controller, sid, 1)
        assert controller.statusMessage == COMMANDS[command]["failed"]
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_during_the_swap_restores_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = controller._refresh_model_view
        calls = {"n": 0}

        def failing_once() -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("the model view broke")
            real()

        monkeypatch.setattr(controller, "_refresh_model_view", failing_once)
        assert COMMANDS[command]["run"](controller, sid) is True
        monkeypatch.setattr(controller, "_refresh_model_view", real)
        assert calls["n"] >= 1
        assert controller.statusMessage == COMMANDS[command]["failed"]
        assert_unchanged(controller, before)
        assert controller._store_table_model._total_rows == len(ROWS), "the grid shows the old table again"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_grid_failure_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        monkeypatch.setattr(controller._store_table_model, "replace_data", lambda *a, **k: False)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert controller.statusMessage == COMMANDS[command]["failed"]
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_a_plan_refusal_in_the_job_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    from analytics_studio.store import pq_plan

    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        real = pq_plan.plan_step
        calls = {"n": 0}

        def refusing(table_name: str, headers: Any, step: dict[str, Any], **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:  # the pre-check of the command passes; the planner of the job refuses
                return real(table_name, headers, step, **kwargs)
            return pq_plan.PlanRefusal("The planner says no.")

        monkeypatch.setattr(pq_plan, "plan_step", refusing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert controller.statusMessage == "The planner says no."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_commit_pending_is_cleared_after_a_failure_and_readers_are_refused_while_it_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    from analytics_studio.store.base import StoreBusyError

    controller, sid = make_controller(tmp_path)
    try:
        store = controller._project_store
        seen: dict[str, Any] = {}
        real_wait = ProjectStore.wait_for_readers

        def watching(self, timeout: float = 10.0) -> bool:
            seen["pending"] = self.is_commit_pending
            try:
                with self.read_lease():
                    seen["lease"] = "granted"
            except StoreBusyError as exc:
                seen["lease"] = f"refused: {exc}"
            return real_wait(self, timeout)

        monkeypatch.setattr(ProjectStore, "wait_for_readers", watching)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen["pending"] is True
        assert seen["lease"] == "refused: The store is busy with another operation."
        assert store.is_commit_pending is False
        monkeypatch.setattr(ProjectStore, "wait_for_readers", real_wait)
        monkeypatch.setattr(store_stats, "compute_table_stats", lambda *a, **k: (_ for _ in ()).throw(StoreError("x")))
        assert COMMANDS[command]["again"](controller, sid) is True
        wait_for_job(controller)
        assert controller.statusMessage == "x"
        assert store.is_commit_pending is False
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_commit_pending_is_cleared_when_readers_do_not_leave_or_the_job_cannot_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    from analytics_studio.store.base import StoreBusyError
    from analytics_studio.store.jobs import StoreJob

    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        with monkeypatch.context() as patched:
            patched.setattr(StudioController, "_STORE_COLUMN_WAIT_S", 0.05)
            with controller._project_store.read_lease():
                refuse(controller, lambda: COMMANDS[command]["start"](controller, sid), BUSY_TEXT, before)

        def refusing(self, pool):
            raise StoreBusyError("The store is busy with another operation.")

        with monkeypatch.context() as patched:
            patched.setattr(StoreJob, "start", refusing)
            refuse(controller, lambda: COMMANDS[command]["start"](controller, sid),
                   "The store is busy with another operation.", before)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ unsaved work: crash, discard, Save As


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_crash_before_save_leaves_the_saved_project_and_the_old_table(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        g1 = raw_name(controller, sid)
        saved_bytes = file_hash(project_path)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert file_hash(project_path) == saved_bytes
        assert g1 in tables(controller), "the table the saved project names must still exist"
        controller._close_project_store()  # the "crash"
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == HEADERS
            assert reopened._active_store_candidate.row_count == len(ROWS)
            assert "derived" not in record(reopened)
            assert tables(reopened) == [g1]
            assert table_rows(reopened) == cells_all()
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_discard_reopens_as_last_saved(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=WIDE)
    try:
        assert keep_top(controller, sid, 20) is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved_bytes = file_hash(project_path)
        d1 = derived_name(controller, sid, 1)
        assert remove_top(controller, sid, 5) is True
        assert keep_columns(controller, sid, ["id", "qty"]) is True
        assert len(tables(controller)) == 4
        assert file_hash(project_path) == saved_bytes
        controller._dirty = False
        controller._close_project_store()  # discard
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == HEADERS
            assert reopened._active_store_candidate.row_count == 20
            assert record(reopened)["derived"]["steps"] == [{"op": "keep_top_rows", "count": 20}]
            assert tables(reopened) == sorted([raw_name(reopened, sid), d1])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_save_reclaims_the_middle_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 5) is True
        assert keep_columns(controller, sid, ["id"]) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1),
                                             derived_name(controller, sid, 2)])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 2)])
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_save_as_copies_every_referenced_table_and_the_copy_opens(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert COMMANDS[command]["run"](controller, sid) is True
        first, second = tmp_path / "a.npa", tmp_path / "copies" / "b.npa"
        second.parent.mkdir()
        assert controller._save_to(first) is True
        assert controller._save_to(second) is True
        controller._close_project_store()
        copy = reopen(second)
        try:
            assert copy._active_store_candidate.headers == COMMANDS[command]["headers"]
            assert copy._active_store_candidate.row_count == len(COMMANDS[command]["rows"])
            assert tables(copy) == sorted([raw_name(copy, sid), derived_name(copy, sid, 1)])
            assert record(copy)["derived"]["steps"] == [COMMANDS[command]["step"]]
            assert table_rows(copy) == cells(command)
        finally:
            copy._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ reload clears the steps (with the confirm)


def _count_questions(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[str]:
    asked: list[str] = []

    def question(parent, title, text, *args, **kwargs):
        asked.append(text)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_reload_with_a_step_declined_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert COMMANDS[command]["run"](controller, sid) is True
        before = snapshot(controller)
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.No)
        assert controller.reloadLargeTable() is False
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        assert "1 step)" in asked[0]
        assert controller.statusMessage == "Reload canceled."
        assert_unchanged(controller, before)
        assert record(controller)["derived"]["steps"] == [COMMANDS[command]["step"]]
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_reload_with_a_step_accepted_clears_it_and_reclaims_after_the_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert COMMANDS[command]["run"](controller, sid) is True
        g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        g2 = ProjectStore.table_name(sid, 2)
        rec = record(controller)
        assert "derived" not in rec and rec["table"] == g2 and rec["headers"] == HEADERS
        assert rec["row_count"] == len(ROWS) == controller._active_store_candidate.row_count
        assert controller._active_store_candidate.headers == HEADERS
        assert tables(controller) == sorted([g1, d1, g2])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [g2]
    finally:
        controller._close_project_store()
