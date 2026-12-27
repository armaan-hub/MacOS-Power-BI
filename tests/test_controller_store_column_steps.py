"""E1a-2: Rename column, Duplicate column and Move column left/right on a store-backed CSV table.

Every test imports a real CSV through the real large-import path, runs the real command on a real
StudioController and reads the real store, project file and controller state. A broken rule shows as an
AssertionError (a refusal that is not made, a table that is not reclaimed, a cell that is wrong).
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
    duplicate,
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
    set_measure,
    slow_ctas,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_remove_column import (
    REFERENCE_CASES,
    _key_column,
    _measure,
)

# The fixtures (the autouse one blocks real dialogs) are used by name.
USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

# One entry per command: how to run it on the column "region", what the table looks like afterwards, the texts.
COMMANDS: dict[str, dict[str, Any]] = {
    "rename": {
        "run": lambda c, sid: rename(c, sid, "region", "area"),
        "start": lambda c, sid: c.renameStoreColumn(sid, "region", "area"),
        "headers": ["id", "area", "amount", "qty"],
        "source_of": {"area": "region"},
        "step": {"op": "rename_column", "column": "region", "new_name": "area"},
        "name": "Rename column",
        "canceled": "Rename column canceled.",
        "failed": "Could not rename the column. The table was not changed.",
        "failed_prefix": "Could not rename the column",
        "disk": "Not enough free disk space to rename the column.",
        "status": "Renamed column 'region' to 'area': 4 columns, 7 rows.",
        "blocked": True,
    },
    "duplicate": {
        "run": lambda c, sid: duplicate(c, sid, "region", "area"),
        "start": lambda c, sid: c.duplicateStoreColumn(sid, "region", "area"),
        "headers": ["id", "region", "amount", "qty", "area"],
        "source_of": {"area": "region"},
        "step": {"op": "duplicate_column", "column": "region", "new_name": "area"},
        "name": "Duplicate column",
        "canceled": "Duplicate column canceled.",
        "failed": "Could not duplicate the column. The table was not changed.",
        "failed_prefix": "Could not duplicate the column",
        "disk": "Not enough free disk space to duplicate the column.",
        "status": "Duplicated column 'region' as 'area': 5 columns, 7 rows.",
        "blocked": False,
    },
    "move": {
        "run": lambda c, sid: move(c, sid, "region", "right"),
        "start": lambda c, sid: c.moveStoreColumn(sid, "region", "right"),
        "headers": ["id", "amount", "region", "qty"],
        "source_of": {},
        "step": {"op": "reorder_columns", "columns": ["id", "amount", "region", "qty"]},
        "name": "Move column",
        "canceled": "Move column canceled.",
        "failed": "Could not move the column. The table was not changed.",
        "failed_prefix": "Could not move the column",
        "disk": "Not enough free disk space to move the column.",
        "status": "Moved column 'region' right: 4 columns, 7 rows.",
        "blocked": False,
    },
}
COMMAND_IDS = list(COMMANDS)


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


# ------------------------------------------------------------------ success, save, close, reopen


SUCCESS_CASES = [
    pytest.param(lambda c, s: rename(c, s, "amount", "total"), ["id", "region", "total", "qty"], {"total": "amount"},
                 {"op": "rename_column", "column": "amount", "new_name": "total"},
                 "Renamed column 'amount' to 'total': 4 columns, 7 rows.", id="rename"),
    pytest.param(lambda c, s: duplicate(c, s, "region", "area"), ["id", "region", "amount", "qty", "area"],
                 {"area": "region"}, {"op": "duplicate_column", "column": "region", "new_name": "area"},
                 "Duplicated column 'region' as 'area': 5 columns, 7 rows.", id="duplicate"),
    pytest.param(lambda c, s: move(c, s, "amount", "left"), ["id", "amount", "region", "qty"], {},
                 {"op": "reorder_columns", "columns": ["id", "amount", "region", "qty"]},
                 "Moved column 'amount' left: 4 columns, 7 rows.", id="move_left"),
    pytest.param(lambda c, s: move(c, s, "id", "right"), ["region", "id", "amount", "qty"], {},
                 {"op": "reorder_columns", "columns": ["region", "id", "amount", "qty"]},
                 "Moved column 'id' right: 4 columns, 7 rows.", id="move_right"),
]


@pytest.mark.parametrize("command,headers,source_of,step,status", SUCCESS_CASES)
def test_command_save_close_reopen(tmp_path: Path, command: Any, headers: list[str], source_of: dict[str, str],
                                   step: dict[str, Any], status: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        before_values = dict(controller._measure_values)
        key_before = controller._store_key_base()
        g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
        assert command(controller, sid) is True, controller.statusMessage
        assert controller.statusMessage == status
        assert controller.dirty is True
        assert controller._active_store_candidate.headers == headers
        assert controller._active_store_candidate.store_table == d1
        assert tables(controller) == sorted([g1, d1]), "nothing may be dropped before a save"
        rec = record(controller)
        assert rec["table"] == d1 and rec["headers"] == headers and rec["row_count"] == 7
        assert rec["derived"]["raw_table"] == g1 and rec["derived"]["raw_headers"] == HEADERS
        assert rec["derived"]["steps"] == [step]
        assert controller._measure_values == before_values
        assert controller._store_key_base() != key_before and d1 in controller._store_key_base()[1][0]
        # Every cell equals the source CSV read through the new header names and order.
        source_headers, source_rows = csv_rows(tmp_path / "sales.csv")
        assert table_rows(controller) == expected_cells(source_headers, source_rows, headers, source_of)
        assert export_rows(controller, tmp_path / "out.csv") == [headers, *expected_cells(
            source_headers, source_rows, headers, source_of)]
        assert controller.headers == headers and controller.columnCount == len(headers)

        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([g1, d1])
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [step]
        controller._close_project_store()

        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == headers
            assert reopened._active_store_candidate.row_count == 7
            assert record(reopened)["derived"]["steps"] == [step]
            assert tables(reopened) == sorted([g1, d1])
            assert table_rows(reopened) == expected_cells(source_headers, source_rows, headers, source_of)
            assert reopened._measure_values == before_values, "a measure on an untouched column changed"
            assert reopened._store_table_model._headers == headers
            assert export_rows(reopened, tmp_path / "out2.csv")[0] == headers
            # The reopened project can be changed again.
            assert remove(reopened, sid, "id") is True
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_rename_stores_the_stripped_name_and_a_case_only_rename_is_allowed(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert rename(controller, sid, "amount", "  total  ") is True
        assert controller._active_store_candidate.headers == ["id", "region", "total", "qty"]
        assert record(controller)["derived"]["steps"] == [{"op": "rename_column", "column": "amount", "new_name": "total"}]
        assert rename(controller, sid, "region", "REGION") is True
        assert controller._active_store_candidate.headers == ["id", "REGION", "total", "qty"]
        assert table_rows(controller) == [[str(r[0]), r[1], str(r[2]), str(r[3])] for r in ROWS]
    finally:
        controller._close_project_store()


def test_duplicate_appends_the_copy_at_the_end_like_the_engine(tmp_path: Path) -> None:
    # The Power Query engine (transformations._duplicate_column) and the plan both append the copy after the last column.
    controller, sid = make_controller(tmp_path)
    try:
        assert duplicate(controller, sid, "id", "id2") is True
        assert controller._active_store_candidate.headers == ["id", "region", "amount", "qty", "id2"]
        rows = table_rows(controller)
        assert all(row[0] == row[4] for row in rows)
    finally:
        controller._close_project_store()


def test_move_swaps_with_the_neighbour_and_records_every_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        assert controller._active_store_candidate.headers == ["id", "amount", "region", "qty"]
        assert move(controller, sid, "id", "right") is True
        assert controller._active_store_candidate.headers == ["amount", "id", "region", "qty"]
        assert move(controller, sid, "qty", "left") is True
        assert controller._active_store_candidate.headers == ["amount", "id", "qty", "region"]
        assert [s["columns"] for s in record(controller)["derived"]["steps"]] == [
            ["id", "amount", "region", "qty"], ["amount", "id", "region", "qty"], ["amount", "id", "qty", "region"]]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ chains


CHAINS = [
    pytest.param(
        [lambda c, s: rename(c, s, "amount", "total"), lambda c, s: remove(c, s, "total")],
        ["id", "region", "qty"], {},
        [{"op": "rename_column", "column": "amount", "new_name": "total"}, {"op": "remove_column", "column": "total"}],
        id="rename_then_remove"),
    pytest.param(
        [lambda c, s: duplicate(c, s, "region", "area"), lambda c, s: rename(c, s, "area", "zone")],
        ["id", "region", "amount", "qty", "zone"], {"zone": "region"},
        [{"op": "duplicate_column", "column": "region", "new_name": "area"},
         {"op": "rename_column", "column": "area", "new_name": "zone"}],
        id="duplicate_then_rename"),
    pytest.param(
        [lambda c, s: move(c, s, "qty", "left"), lambda c, s: remove(c, s, "amount")],
        ["id", "region", "qty"], {},
        [{"op": "reorder_columns", "columns": ["id", "region", "qty", "amount"]},
         {"op": "remove_column", "column": "amount"}],
        id="move_then_remove"),
]


@pytest.mark.parametrize("commands,headers,source_of,steps", CHAINS)
def test_chains_record_every_step_and_survive_a_save_and_reopen(
    tmp_path: Path, commands: list[Any], headers: list[str], source_of: dict[str, str], steps: list[dict[str, Any]]
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        for command in commands:
            assert command(controller, sid) is True, controller.statusMessage
        assert controller._active_store_candidate.headers == headers
        assert record(controller)["derived"]["steps"] == steps
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 2)])
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == headers
            assert record(reopened)["derived"]["steps"] == steps
            assert table_rows(reopened) == expected_cells(HEADERS, ROWS, headers, source_of)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_all_four_ops_are_accepted_by_the_saved_file_validator(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert rename(controller, sid, "amount", "total") is True
        assert duplicate(controller, sid, "region", "area") is True
        assert move(controller, sid, "area", "left") is True
        assert remove(controller, sid, "total") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        loaded, recovered = load_project(project_path)
        assert recovered is False
        ops = [s["op"] for s in loaded["data_sources"][0]["store"]["derived"]["steps"]]
        assert ops == ["rename_column", "duplicate_column", "reorder_columns", "remove_column"]
        assert validate_project(loaded)["data_sources"][0]["store"]["derived"]["steps"] == (
            loaded["data_sources"][0]["store"]["derived"]["steps"])
        # The validator still checks the step fields: a rename without a new name is refused.
        broken = json.loads(json.dumps(loaded))
        broken["data_sources"][0]["store"]["derived"]["steps"][0].pop("new_name")
        with pytest.raises(ProjectFileError):
            validate_project(broken)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals


def refuse(controller: StudioController, start: Any, text: str, before: dict[str, Any] | None = None) -> None:
    before = before or snapshot(controller)
    assert start() is False
    assert controller.statusMessage == text
    assert_unchanged(controller, before)


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_a_column_that_does_not_exist(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        calls = {
            "rename": lambda col: controller.renameStoreColumn(sid, col, "x"),
            "duplicate": lambda col: controller.duplicateStoreColumn(sid, col, "x"),
            "move": lambda col: controller.moveStoreColumn(sid, col, "left"),
        }
        refuse(controller, lambda: calls[command]("nope"), "Column 'nope' does not exist.")
        refuse(controller, lambda: calls[command]("REGION"), "Column 'REGION' does not exist.")
    finally:
        controller._close_project_store()


RENAME_NAME_REFUSALS = [
    ("", "Transformation step 1 needs a new column name."),
    ("   ", "Transformation step 1 needs a new column name."),
    ("id", "Column 'id' already exists."),
    ("ID", "duplicate column names under ASCII case folding: 'ID'"),
    ("__hidden", "column name '__hidden' starts with '__'"),
    ("a\x01b", "column name 'a\x01b' contains control character (ord 1)"),
    ("region", "The column is already named 'region'."),
    ("  region  ", "The column is already named 'region'."),
]
DUPLICATE_NAME_REFUSALS = [
    ("", "Transformation step 1 needs a new column name."),
    ("   ", "Transformation step 1 needs a new column name."),
    ("id", "Cannot duplicate 'region': output column 'id' already exists."),
    ("region", "Cannot duplicate 'region': output column 'region' already exists."),
    ("ID", "duplicate column names under ASCII case folding: 'ID'"),
    ("__hidden", "column name '__hidden' starts with '__'"),
    ("a\x01b", "column name 'a\x01b' contains control character (ord 1)"),
]


@pytest.mark.parametrize("new_name,text", RENAME_NAME_REFUSALS)
def test_rename_refuses_a_bad_new_name_with_the_plan_text(tmp_path: Path, new_name: str, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        refuse(controller, lambda: controller.renameStoreColumn(sid, "region", new_name), text)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("new_name,text", DUPLICATE_NAME_REFUSALS)
def test_duplicate_refuses_a_bad_new_name_with_the_plan_text(tmp_path: Path, new_name: str, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        refuse(controller, lambda: controller.duplicateStoreColumn(sid, "region", new_name), text)
    finally:
        controller._close_project_store()


def test_a_table_with_512_columns_cannot_get_a_copy_but_can_be_renamed(tmp_path: Path) -> None:
    headers = [f"c{i}" for i in range(512)]
    controller, sid = make_controller(tmp_path, headers=headers, rows=[list(range(512)), list(range(512))], stem="wide")
    try:
        refuse(controller, lambda: controller.duplicateStoreColumn(sid, "c0", "copy"),
               "The table exceeds the 512-column import limit.")
        assert rename(controller, sid, "c0", "first") is True
        assert controller._active_store_candidate.headers[0] == "first"
        assert move(controller, sid, "c1", "left") is True
        assert controller._active_store_candidate.headers[:3] == ["c1", "first", "c2"]
    finally:
        controller._close_project_store()


def test_move_refuses_the_edges_a_single_column_table_and_a_bad_direction(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        refuse(controller, lambda: controller.moveStoreColumn(sid, "id", "left"), "Column 'id' is already the first column.")
        refuse(controller, lambda: controller.moveStoreColumn(sid, "qty", "right"), "Column 'qty' is already the last column.")
        refuse(controller, lambda: controller.moveStoreColumn(sid, "id", "up"), "Move column needs the direction left or right.")
        refuse(controller, lambda: controller.moveStoreColumn(sid, "id", ""), "Move column needs the direction left or right.")
        # The far ends still allow the move that goes inward.
        assert move(controller, sid, "id", "right") is True
        assert move(controller, sid, "qty", "left") is True
        assert controller._active_store_candidate.headers == ["region", "id", "qty", "amount"]
    finally:
        controller._close_project_store()
    (tmp_path / "one").mkdir()
    one, one_sid = make_controller(tmp_path / "one", headers=["a"], rows=[[1], [2]], stem="one")
    try:
        refuse(one, lambda: one.moveStoreColumn(one_sid, "a", "left"), "Cannot move the only column of a table.")
        refuse(one, lambda: one.moveStoreColumn(one_sid, "a", "right"), "Cannot move the only column of a table.")
        assert duplicate(one, one_sid, "a", "b") is True
    finally:
        one._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_when_the_store_is_busy(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert COMMANDS[command]["start"](controller, sid) is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
        # While another job object of the controller runs, the command is refused the same way.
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
            "rename": lambda: controller.renameStoreColumn(sid, "a", "c"),
            "duplicate": lambda: controller.duplicateStoreColumn(sid, "a", "c"),
            "move": lambda: controller.moveStoreColumn(sid, "b", "left"),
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
            "rename": (lambda t: controller.renameStoreColumn(t, "a", "c"), lambda: controller.renameActiveStoreColumn("a", "c")),
            "duplicate": (lambda t: controller.duplicateStoreColumn(t, "a", "c"), lambda: controller.duplicateActiveStoreColumn("a", "c")),
            "move": (lambda t: controller.moveStoreColumn(t, "a", "right"), lambda: controller.moveActiveStoreColumn("a", "right")),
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
        refuse_before = snapshot(controller)
        assert COMMANDS[command]["start"](controller, sid) is False
        assert controller.statusMessage == "Open the large-data table first."
        assert refuse_before["project"] == snapshot(controller)["project"]
    finally:
        monkeypatch.undo()
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_the_table_can_be_named_by_store_table_or_model_name(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        starts = {
            "rename": lambda ref: controller.renameStoreColumn(ref, "region", "area"),
            "duplicate": lambda ref: controller.duplicateStoreColumn(ref, "region", "area"),
            "move": lambda ref: controller.moveStoreColumn(ref, "region", "right"),
        }
        assert starts[command](record(controller)["table"]) is True
        wait_for_job(controller)
        assert controller._active_store_candidate.headers == COMMANDS[command]["headers"]
    finally:
        controller._close_project_store()
    (tmp_path / "second").mkdir()
    other, _ = make_controller(tmp_path / "second")
    try:
        started = {
            "rename": lambda: other.renameStoreColumn("sales", "region", "area"),
            "duplicate": lambda: other.duplicateStoreColumn("sales", "region", "area"),
            "move": lambda: other.moveStoreColumn("sales", "region", "right"),
        }[command]()
        assert started is True
        wait_for_job(other)
        assert other._active_store_candidate.headers == COMMANDS[command]["headers"]
    finally:
        other._close_project_store()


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
        again = {
            "rename": lambda: controller.renameStoreColumn(sid, "id", "key"),
            "duplicate": lambda: controller.duplicateStoreColumn(sid, "id", "key"),
            "move": lambda: controller.moveStoreColumn(sid, "id", "right"),
        }[command]
        refuse(controller, again, CAP_TEXT)
    finally:
        controller._close_project_store()


def test_the_256_cap_counts_steps_of_every_op(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 4)
        assert rename(controller, sid, "amount", "total") is True
        assert duplicate(controller, sid, "region", "area") is True
        assert move(controller, sid, "area", "left") is True
        assert remove(controller, sid, "total") is True
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        for start in (lambda: controller.removeStoreColumn(sid, "id"),
                      lambda: controller.renameStoreColumn(sid, "id", "key"),
                      lambda: controller.duplicateStoreColumn(sid, "id", "key"),
                      lambda: controller.moveStoreColumn(sid, "id", "right")):
            refuse(controller, start, CAP_TEXT)
        # The validator agrees: 257 mixed steps do not load.
        project = json.loads(json.dumps(controller._project))
        project["data_sources"][0]["store"]["derived"]["steps"].append({"op": "remove_column", "column": "qty"})
        with pytest.raises(ProjectFileError):
            validate_project(project)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ references: rename is blocked, duplicate and move are not


def _rename_text(text: str) -> str:
    return text.replace("Cannot remove", "Cannot rename", 1)


@pytest.mark.parametrize("change,text", [pytest.param(c, t, id=i) for i, c, t in REFERENCE_CASES])
def test_rename_is_blocked_by_every_kind_of_reference_like_remove(tmp_path: Path, change: Any, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        change(controller._project, sid)
        refuse(controller, lambda: controller.renameStoreColumn(sid, "region", "area"), _rename_text(text))
        # A column nothing names can still be renamed in the same project.
        assert rename(controller, sid, "amount", "total") is True
    finally:
        controller._close_project_store()


def _valid_relationship(project: dict[str, Any], sid: str) -> None:
    """A relationship the project validator accepts: a second model table (over a query of the first) joined on region."""
    model_table = project["model"]["tables"][0]
    project["data_sources"].append({
        "id": "q1", "name": "Q1", "kind": "query",
        "query_definition": {"operation": "reference", "source_ids": [sid]}, "transform_steps": []})
    project["model"]["tables"].append({**json.loads(json.dumps(model_table)), "id": "q1", "name": "Q1", "source_id": "q1"})
    project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "r1", "from": "sales[region]", "to": "Q1[region]",
        "from_table_id": sid, "from_column": "region", "to_table_id": "q1", "to_column": "region",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]


NOT_BLOCKED_CASES = [pytest.param(_valid_relationship if i == "relationship" else c, id=i) for i, c, _ in REFERENCE_CASES]


@pytest.mark.parametrize("command", ["duplicate", "move"])
@pytest.mark.parametrize("change", NOT_BLOCKED_CASES)
def test_duplicate_and_move_are_not_blocked_by_references_and_keep_them(tmp_path: Path, change: Any, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        change(controller._project, sid)
        project_before = json.dumps(controller._project["model"], sort_keys=True)
        assert COMMANDS[command]["run"](controller, sid) is True, controller.statusMessage
        assert controller._active_store_candidate.headers == COMMANDS[command]["headers"]
        # The references to "region" are still in the project, untouched.
        assert json.dumps(controller._project["model"], sort_keys=True).count("region") >= project_before.count("region")
        for relationship in controller._project["model"]["relationships"]:
            assert relationship["from_column"] == "region"
    finally:
        controller._close_project_store()


def test_rename_reports_the_first_blocking_place_and_counts_the_rest(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _measure(controller._project, sid)
        _key_column(controller._project, sid)
        refuse(controller, lambda: controller.renameStoreColumn(sid, "region", "area"),
               "Cannot rename column 'region': it is still used by measure 'Total' (and 1 more place).")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ bookkeeping


def test_rename_remaps_every_type_and_summary_map_in_place(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        table = controller._project["model"]["tables"][0]
        table["column_summarizations"] = {"amount": "sum", "qty": "average"}
        table["hidden_columns"] = ["amount", "id"]
        assert rename(controller, sid, "amount", "total") is True, controller.statusMessage
        model = controller._project["model"]["tables"][0]
        assert list(model["column_types"]) == ["id", "region", "total", "qty"]
        assert model["column_types"]["total"] == "whole_number"
        assert list(record(controller)["column_types"]) == ["id", "region", "total", "qty"]
        assert record(controller)["column_types"]["total"] == "whole_number"
        assert model["column_summarizations"] == {"total": "sum", "qty": "average"}
        assert model["hidden_columns"] == ["total", "id"]
        candidate = controller._active_store_candidate
        assert candidate.model_types == {"id": "text", "region": "text", "total": "whole_number", "qty": "whole_number"}
    finally:
        controller._close_project_store()


def test_duplicate_copies_the_model_type_of_the_source_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert duplicate(controller, sid, "amount", "amount copy") is True
        model = controller._project["model"]["tables"][0]
        assert model["column_types"]["amount copy"] == "whole_number"
        assert model["column_types"]["amount"] == "whole_number"
        assert record(controller)["column_types"]["amount copy"] == "whole_number"
        assert controller._active_store_candidate.model_types["amount copy"] == "whole_number"
        assert duplicate(controller, sid, "region", "area") is True
        assert controller._project["model"]["tables"][0]["column_types"]["area"] == "text"
    finally:
        controller._close_project_store()


def test_move_leaves_every_type_map_as_it_was(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        model_before = json.dumps(controller._project["model"], sort_keys=True)
        types_before = dict(record(controller)["column_types"])
        assert move(controller, sid, "amount", "left") is True
        assert json.dumps(controller._project["model"], sort_keys=True) == model_before
        assert record(controller)["column_types"] == types_before
        assert controller._active_store_candidate.model_types == types_before
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_stats_and_types_carry_over_by_header(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        old = controller._active_store_candidate
        old_stats = {c.name: c for c in old.stats.columns}
        assert COMMANDS[command]["run"](controller, sid) is True
        new = controller._active_store_candidate
        source_of = COMMANDS[command]["source_of"]
        assert [c.name for c in new.stats.columns] == new.headers
        for stat in new.stats.columns:
            before = old_stats[source_of.get(stat.name, stat.name)]
            assert (stat.rows, stat.null_count, stat.empty_count, stat.distinct_approx, stat.max_chars, stat.approx_bytes) == (
                before.rows, before.null_count, before.empty_count, before.distinct_approx, before.max_chars,
                before.approx_bytes)
        for header in new.headers:
            assert new.model_types[header] == old.model_types[source_of.get(header, header)]
        assert new.stats.rows == old.stats.rows == 7
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_cache_key_moves_and_a_visual_is_refreshed_from_the_new_table(tmp_path: Path, command: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        controller.add_visual("bar", "Bars", 0, 0, 300, 200)
        controller.add_field_to_well("X-axis", "id")
        controller.add_field_to_well("Y-axis", "__dax_measure__:Qty Total")
        controller._report_filter_context_cache.clear()
        before = controller.visualSeries("Bars")
        values = dict(controller._measure_values)
        key = controller._store_key_base()
        assert len(before) == 7, before
        assert COMMANDS[command]["run"](controller, sid) is True
        controller._report_filter_context_cache.clear()
        assert controller.visualSeries("Bars") == before
        assert controller._measure_values == values
        assert controller._store_key_base() != key
        assert controller._store_key_base()[1] == ((sid, derived_name(controller, sid, 1)),)
        for mapping in (controller._loaded_candidates, controller._raw_candidates, controller._query_candidates):
            assert mapping[sid] is controller._active_store_candidate
        assert controller._store_table_model._table_name == derived_name(controller, sid, 1)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_the_new_step_is_planned_on_the_current_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    from analytics_studio.store import pq_plan

    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "qty") is True
        seen: list[tuple[str, list[str], dict[str, Any]]] = []
        real = pq_plan.plan_step

        def spy(table_name: str, headers: Any, step: dict[str, Any], **kwargs: Any) -> Any:
            seen.append((table_name, list(headers), dict(step)))
            return real(table_name, headers, step, **kwargs)

        monkeypatch.setattr(pq_plan, "plan_step", spy)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen, "plan_step was never called"
        # Every call (the pre-check and the job) plans only the new step on the current derived table.
        for table, headers, step in seen:
            assert table == derived_name(controller, sid, 1)
            assert headers == ["id", "region", "amount"]
        assert seen[-1][2]["op"] == COMMANDS[command]["step"]["op"]
        assert record(controller)["table"] == derived_name(controller, sid, 2)
        assert record(controller)["derived"]["steps"][-1]["op"] == COMMANDS[command]["step"]["op"]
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
            controller._project_store.request_cancel()  # the user pressed Cancel just before the table is built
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
        assert controller._active_store_candidate.headers == COMMANDS[command]["headers"]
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
        seen: list[str] = []

        def failing(self, table, headers, physical_types, row_count):
            seen.append(table)
            raise StoreError(f"Table '{table}' does not match.")

        monkeypatch.setattr(ProjectStore, "validate_table", failing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert seen == [derived_name(controller, sid, 1)], "the new table must be validated before the swap"
        assert controller.statusMessage == f"{COMMANDS[command]['failed_prefix']}: Table '{seen[0]}' does not match."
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
            # The pre-check of the command (the first call) passes; the planner of the job (the second call) refuses.
            if calls["n"] == 1:
                return real(table_name, headers, step, **kwargs)
            return pq_plan.PlanRefusal("The planner says no.")

        monkeypatch.setattr(pq_plan, "plan_step", refusing)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert controller.statusMessage == "The planner says no."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_commit_pending_is_cleared_and_readers_are_refused_while_it_waits(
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
        # After a failure the flag is cleared too.
        monkeypatch.setattr(ProjectStore, "wait_for_readers", real_wait)
        monkeypatch.setattr(store_stats, "compute_table_stats", lambda *a, **k: (_ for _ in ()).throw(StoreError("x")))
        controller._project["data_sources"][0]["store"]["headers"] = list(
            controller._active_store_candidate.headers)  # a no-op, the table stays the current one
        again = {"rename": lambda: controller.renameStoreColumn(sid, "id", "key"),
                 "duplicate": lambda: controller.duplicateStoreColumn(sid, "id", "key"),
                 "move": lambda: controller.moveStoreColumn(sid, "id", "right")}[command]
        assert again() is True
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
            assert "derived" not in record(reopened)
            assert tables(reopened) == [g1]  # the unsaved derived table is reclaimed at open
            assert table_rows(reopened) == [[str(v) for v in r] for r in ROWS]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_discard_reopens_as_last_saved(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert rename(controller, sid, "amount", "total") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved_bytes = file_hash(project_path)
        d1 = derived_name(controller, sid, 1)
        assert duplicate(controller, sid, "region", "area") is True
        assert move(controller, sid, "area", "left") is True
        assert tables(controller) == sorted([raw_name(controller, sid), d1,
                                             derived_name(controller, sid, 2), derived_name(controller, sid, 3)])
        assert file_hash(project_path) == saved_bytes
        controller._dirty = False
        controller._close_project_store()  # discard
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == ["id", "region", "total", "qty"]
            assert record(reopened)["derived"]["steps"] == [
                {"op": "rename_column", "column": "amount", "new_name": "total"}]
            assert tables(reopened) == sorted([raw_name(reopened, sid), d1])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_save_reclaims_the_middle_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert duplicate(controller, sid, "region", "area") is True
        assert move(controller, sid, "area", "left") is True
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
            assert tables(copy) == sorted([raw_name(copy, sid), derived_name(copy, sid, 1)])
            assert record(copy)["derived"]["steps"] == [COMMANDS[command]["step"]]
            assert table_rows(copy) == expected_cells(HEADERS, ROWS, COMMANDS[command]["headers"],
                                                      COMMANDS[command]["source_of"])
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
        assert controller._active_store_candidate.headers == HEADERS
        assert tables(controller) == sorted([g1, d1, g2])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [g2]
    finally:
        controller._close_project_store()
