"""E1a-4: Keep top rows and Remove top rows take counts up to the store's row limit on a CSV store table.

Every test imports a real 150,000-row CSV through the real large-import path and runs the real command on a real
StudioController. A broken rule shows as an AssertionError (a count refused that must run, a count accepted above
the limit, a wrong row at an edge, a stale measure or row count).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.project import load_project, validate_project
from tests.store_column_step_support import (
    FIXTURES,
    assert_unchanged,
    make_controller,
    no_blocking_dialogs,
    qapp,
    record,
    set_measure,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
)
from tests.test_controller_store_keep_rows import keep_top, remove_top, reopen, rn_values, stat_rows
from tests.test_controller_store_part0_e1a3 import _click, _open_menu_item, _wait_closed
from tests.test_controller_store_remove_column_menu import Window

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

ROWS_N = 150_000
BIG = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, ROWS_N + 1)]
HEADERS = ["id", "region", "amount", "qty"]
LIMIT_TEXT = (
    "The number of rows must be a whole number from 0 to 1,000,000, the most a large-data table can hold. "
    "This table has {rows} rows."
)
STORE_RANGE_TEXT = "Transformation step 1 needs a whole number from 0 to 1,000,000."


def big_controller(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, rows=BIG)


def cells(rows: list[list[Any]]) -> list[list[str]]:
    return [[str(v) for v in r] for r in rows]


def amount_total(rows: list[list[Any]]) -> str:
    return f"{sum(r[2] for r in rows):,}"


def check_table(controller: StudioController, kept: list[list[Any]], *, stats: bool = True) -> None:
    """Every cell, the rn column, the counts and the measures equal what the kept source rows give."""
    assert table_rows(controller) == cells(kept)
    assert rn_values(controller) == list(range(len(kept)))
    count = len(kept)
    assert controller._active_store_candidate.row_count == record(controller)["row_count"] == count
    assert count == controller.rowCount == controller._store_table_model._total_rows
    if stats:  # a reopened table computes its statistics only when the summary is asked for
        assert stat_rows(controller) == count
    if kept:
        assert controller._measure_values["Count"] == f"{count:,}"
        assert controller._measure_values["Total Amount"] == amount_total(kept)
    else:  # COUNTROWS and SUM of no rows are blank, as for an empty in-memory table
        assert controller._measure_values["Count"] == controller._measure_values["Total Amount"] == "—"


def with_measures(controller: StudioController) -> None:
    set_measure(controller, "Count", "COUNTROWS(sales)")
    set_measure(controller, "Total Amount", "SUM(sales[amount])")


# ------------------------------------------------------------------ counts above the engine's 100,000
@pytest.mark.parametrize(
    "command, count, kept",
    [
        ("keep", 120_000, BIG[:120_000]),
        ("remove", 120_000, BIG[120_000:]),
        ("remove", 100_001, BIG[100_001:]),
        ("keep", 100_001, BIG[:100_001]),
        ("keep", 150_000, BIG),
        ("keep", 1_000_000, BIG),
        ("remove", 150_001, []),
        ("remove", 1_000_000, []),
    ],
)
def test_a_count_above_100000_runs_and_every_cell_is_the_right_source_row(
    tmp_path: Path, command: str, count: int, kept: list[list[Any]]
) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        with_measures(controller)
        run = keep_top if command == "keep" else remove_top
        assert run(controller, sid, count) is True, controller.statusMessage
        verb = "Kept the top" if command == "keep" else "Removed the top"
        assert controller.statusMessage == f"{verb} {count:,} rows: 4 columns, {len(kept):,} rows."
        step = {"op": "keep_top_rows" if command == "keep" else "remove_top_rows", "count": count}
        assert record(controller)["derived"]["steps"] == [step]
        check_table(controller, kept)
        assert controller.dirty is True
    finally:
        controller._close_project_store()


def test_a_chain_of_both_commands_above_100000_save_and_reopen(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        with_measures(controller)
        assert keep_top(controller, sid, 140_000) is True
        assert remove_top(controller, sid, 100_001) is True  # 39,999 rows left: ids 100,002 .. 140,000
        kept = BIG[100_001:140_000]
        assert len(kept) == 39_999
        check_table(controller, kept)
        assert remove_top(controller, sid, 39_999) is True
        check_table(controller, [])
        assert record(controller)["derived"]["steps"] == [
            {"op": "keep_top_rows", "count": 140_000}, {"op": "remove_top_rows", "count": 100_001},
            {"op": "remove_top_rows", "count": 39_999}]
    finally:
        controller._close_project_store()


def test_save_and_reopen_keep_a_count_above_100000(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        with_measures(controller)
        assert remove_top(controller, sid, 120_000) is True
        assert keep_top(controller, sid, 100_001) is True  # more than the 30,000 rows left: a no-op step
        kept = BIG[120_000:]
        check_table(controller, kept)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["data_sources"][0]["store"]["derived"]["steps"] == [
            {"op": "remove_top_rows", "count": 120_000}, {"op": "keep_top_rows", "count": 100_001}]
        validate_project(json.loads(json.dumps(saved)))
        loaded, recovered = load_project(project_path)
        assert recovered is False
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            check_table(reopened, kept, stats=False)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_the_validator_refuses_a_saved_count_above_the_store_limit(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 120_000) is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        steps = saved["data_sources"][0]["store"]["derived"]["steps"]
        steps[0]["count"] = 1_000_000
        validate_project(json.loads(json.dumps(saved)))  # the limit itself is a valid saved count
        steps[0]["count"] = 1_000_001
        from analytics_studio.project import ProjectFileError

        with pytest.raises(ProjectFileError):
            validate_project(json.loads(json.dumps(saved)))
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the limit and the refusals
@pytest.mark.parametrize("command", ["keep", "remove"])
@pytest.mark.parametrize("bad", [1_000_001, "1000001", 5_000_000, 10**12])
def test_a_count_above_the_store_limit_is_refused_by_name_with_the_limit_and_the_rows(
    tmp_path: Path, command: str, bad: Any
) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        before = snapshot(controller)
        started = (controller.keepTopStoreRows if command == "keep" else controller.removeTopStoreRows)(sid, bad)
        assert started is False
        assert controller.statusMessage == LIMIT_TEXT.format(rows="150,000")
        assert controller._large_import_job is None
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["keep", "remove"])
def test_the_store_limit_itself_is_allowed(tmp_path: Path, command: str) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        run = keep_top if command == "keep" else remove_top
        assert run(controller, sid, 1_000_000) is True, controller.statusMessage
        assert record(controller)["derived"]["steps"][0]["count"] == 1_000_000
        assert controller._active_store_candidate.row_count == (ROWS_N if command == "keep" else 0)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["keep", "remove"])
def test_negative_and_non_integer_counts_are_refused_as_before(tmp_path: Path, command: str) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        before = snapshot(controller)
        method = controller.keepTopStoreRows if command == "keep" else controller.removeTopStoreRows
        for bad in (-1, "-120000", -1_000_001):
            assert method(sid, bad) is False
            assert controller.statusMessage == STORE_RANGE_TEXT
        for bad in (2.5, "abc", "", "1e6", True, None):
            assert method(sid, bad) is False
            assert controller.statusMessage == "The number of rows must be a whole number."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_the_limit_text_reports_the_rows_of_the_table_the_command_runs_on(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        assert remove_top(controller, sid, 120_000) is True
        assert controller.keepTopStoreRows(sid, 2_000_000) is False
        assert controller.statusMessage == LIMIT_TEXT.format(rows="30,000")
    finally:
        controller._close_project_store()


def test_the_store_limit_is_a_slot_of_the_controller_and_the_dialog_names_it(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    window = Window(controller)
    try:
        assert controller.storeRowLimit() == 1_000_000
        _open_menu_item(window, 0, 6)  # Keep top rows...
        dialog, field = window.child("dataViewRowCountDialog"), window.child("dataViewRowCountField")
        assert window.wait_until(lambda: dialog.property("visible") is True), "the number dialog never opened"
        assert window.child("dataViewRowCountLimit").property("text") == "From 0 to 1,000,000"
        field.setProperty("text", "1000001")
        _click(window, "dataViewRowCountOk")
        assert dialog.property("visible") is True
        assert dialog.property("refusalText") == LIMIT_TEXT.format(rows="150,000")
        field.setProperty("text", "120000")
        _click(window, "dataViewRowCountOk")
        _wait_closed(window, dialog)
        wait_for_job(controller)
        assert controller._active_store_candidate.row_count == 120_000
    finally:
        window.close()
        controller._close_project_store()


def test_a_big_step_leaves_no_extra_table_and_the_old_derived_table_is_reclaimed_after_the_save(tmp_path: Path) -> None:
    controller, sid = big_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 140_000) is True
        assert remove_top(controller, sid, 120_000) is True
        assert len(tables(controller)) == 3  # raw, first and second derived table
        assert controller._save_to(tmp_path / "p.npa") is True
        assert len(tables(controller)) == 2
    finally:
        controller._close_project_store()
