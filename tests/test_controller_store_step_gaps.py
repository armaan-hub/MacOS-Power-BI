"""E1a-2 Part 0: the review gaps left by E1a-1 (Team-Thinker TASK 33), through a real StudioController.

Every test imports a real CSV through the real large-import path and runs the real commands. A broken rule
shows as an AssertionError from real controller, project or store state.
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store.session import ProjectStore
from tests.store_column_step_support import (
    FIXTURES,
    HEADERS,
    ROWS,
    assert_unchanged,
    derived_name,
    duplicate,
    expected_cells,
    export_rows,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    remove,
    rename,
    slow_ctas,
    snapshot,
    tables,
    wait_for_job,
    write_csv,
)

# The fixtures (the autouse one blocks real dialogs) are used by name.
USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)

TEXT_JOB_RUNNING = (
    "A large-data job is still running (import, reload or a column change). "
    "Wait for it to finish or cancel it before opening or starting a project."
)


# ------------------------------------------------------------------ 1. controller state after every command


def test_controller_headers_column_count_field_names_and_export_follow_every_command(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        steps = [
            (lambda: remove(controller, sid, "region"), ["id", "amount", "qty"], {}),
            (lambda: rename(controller, sid, "amount", "total"), ["id", "total", "qty"], {"total": "amount"}),
            (lambda: duplicate(controller, sid, "qty", "qty copy"), ["id", "total", "qty", "qty copy"],
             {"total": "amount", "qty copy": "qty"}),
            (lambda: move(controller, sid, "qty copy", "left"), ["id", "total", "qty copy", "qty"],
             {"total": "amount", "qty copy": "qty"}),
        ]
        for number, (command, headers, source_of) in enumerate(steps):
            assert command() is True, controller.statusMessage
            assert controller.headers == headers
            assert controller.columnCount == len(headers)
            assert controller.fieldNames == headers
            assert controller._active_store_candidate.headers == headers
            assert controller._store_table_model._headers == headers
            rows = export_rows(controller, tmp_path / f"out{number}.csv")
            assert rows[0] == headers
            assert rows[1:] == expected_cells(HEADERS, ROWS, headers, source_of)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 2. Cancel of a CTAS that is really executing


def test_cancel_of_a_really_running_ctas_leaves_nothing_and_a_retry_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        running = threading.Event()
        with monkeypatch.context() as patched:
            stats_started = slow_ctas(patched, running)
            assert controller.removeStoreColumn(sid, "region") is True
            assert running.wait(60), "the CREATE TABLE AS SELECT never started executing"
            assert controller._large_import_job is not None
            controller._large_import_job.cancel()  # what the Cancel button of the progress dialog calls
            wait_for_job(controller)
        assert stats_started == [], "the cancel did not interrupt the running statement: the table was built and measured"
        assert controller.statusMessage == "Remove column canceled."
        assert_unchanged(controller, before)
        assert derived_name(controller, sid, 1) not in tables(controller), "the half-built table was not dropped"
        # The same command works afterwards and takes the same table name.
        assert remove(controller, sid, "region") is True
        assert record(controller)["table"] == derived_name(controller, sid, 1)
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 3. No project replaced under a running store job


def _saved_project(tmp_path: Path) -> Path:
    other = tmp_path / "other"
    other.mkdir()
    controller, _ = make_controller(other, stem="saved")
    try:
        path = tmp_path / "saved.npa"
        assert controller._save_to(path) is True
    finally:
        controller._close_project_store()
    return path


def _pause_import(monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    """Hold the next large import or reload inside the real job until ``release`` is set."""
    from analytics_studio.store import large_import

    started, release = threading.Event(), threading.Event()
    real = large_import.run_large_import

    def held(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert release.wait(60), "the test never released the held job"
        return real(*args, **kwargs)

    monkeypatch.setattr(large_import, "run_large_import", held)
    return started, release


def _assert_replacement_refused(controller: StudioController, saved: Path) -> None:
    project, project_store, status_before = controller._project, controller._project_store, controller._dirty
    assert controller.open_project_path(saved) is False
    assert controller.statusMessage == TEXT_JOB_RUNNING
    controller._set_status("")
    controller.new_project_dialog()  # a dirty project would ask first; the refusal must come before the question
    assert controller.statusMessage == TEXT_JOB_RUNNING
    assert controller._project is project, "the project was replaced under a running job"
    assert controller._project_store is project_store
    assert controller._dirty is status_before
    assert controller._large_import_job is not None


@pytest.mark.parametrize("job", ["import", "reload", "remove_column", "rename_column", "duplicate_column", "move_column"])
def test_open_and_new_project_are_refused_while_a_store_job_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    saved = _saved_project(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    if job == "import":
        write_csv(work / "sales.csv")
        controller = StudioController()
        controller._store_async = False
        controller._effective_app_data_dir = lambda: str(work / "appdata")  # type: ignore[method-assign]
        (work / "appdata").mkdir()
        started, release = _pause_import(monkeypatch)
        assert controller._import_large(work / "sales.csv", {"kind": "csv", "options": {}}) is True
        assert started.wait(60)
        try:
            _assert_replacement_refused(controller, saved)
        finally:
            release.set()
            wait_for_job(controller)
            controller._close_project_store()
        return
    controller, sid = make_controller(work)
    release = threading.Event()
    try:
        if job == "reload":
            from PySide6.QtWidgets import QMessageBox

            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
            started, release = _pause_import(monkeypatch)
            assert controller.reloadLargeTable() is True
            assert started.wait(60)
        else:
            running = threading.Event()
            slow_ctas(monkeypatch, running)
            command = {
                "remove_column": lambda: controller.removeStoreColumn(sid, "region"),
                "rename_column": lambda: controller.renameStoreColumn(sid, "region", "area"),
                "duplicate_column": lambda: controller.duplicateStoreColumn(sid, "region", "area"),
                "move_column": lambda: controller.moveStoreColumn(sid, "region", "left"),
            }[job]
            assert command() is True, controller.statusMessage
            assert running.wait(60)
        _assert_replacement_refused(controller, saved)
    finally:
        release.set()
        if controller._large_import_job is not None:
            controller._large_import_job.cancel()
        wait_for_job(controller)
        controller._close_project_store()


def test_open_and_new_project_work_again_when_the_job_has_ended(tmp_path: Path) -> None:
    saved = _saved_project(tmp_path)
    (tmp_path / "w").mkdir()
    controller, sid = make_controller(tmp_path / "w")
    try:
        assert remove(controller, sid, "region") is True
        controller._dirty = False
        assert controller.open_project_path(saved) is True
        assert controller._active_store_candidate.headers == HEADERS
        controller.new_project_dialog()
        assert controller._project_store is None
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 4. Two store sources, one broken


def _two_source_project(tmp_path: Path) -> tuple[Path, str, list[str], list[str]]:
    """Save a project with two store sources: A (a derived table of the imported one) and B (a copy of A's table).

    Returns (project path, source id of A, the tables A's record needs, the tables B's record needs).
    """
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        d1, g1 = derived_name(controller, sid, 1), raw_name(controller, sid)
        headers = record(controller)["headers"]
        b_table = "src_other_g1"
        controller._project_store.call(
            lambda s: s.create_table_as_select(b_table, f'SELECT * FROM "{d1}"', expected_headers=headers))
        controller._close_project_store()
    finally:
        controller._close_project_store()
    data = json.loads(project_path.read_text(encoding="utf-8"))
    first = data["data_sources"][0]
    second = copy.deepcopy(first)
    second["id"] = "other"
    second["store"]["table"] = b_table
    second["store"].pop("derived")
    data["data_sources"].append(second)
    project_path.write_text(json.dumps(data), encoding="utf-8")
    return project_path, sid, [g1, d1], [b_table]


def _open(project_path: Path) -> StudioController:
    reopened = StudioController()
    reopened._store_async = False
    reopened.open_project_path(project_path)
    return reopened


def _tables_in_file(project_path: Path) -> list[str]:
    probe = ProjectStore.open(ProjectStore.data_file_for(str(project_path)))
    try:
        return sorted(probe.call(lambda s: s.table_names()))
    finally:
        probe.close()


def test_two_store_sources_that_are_both_intact_open_and_reclaim_strays(tmp_path: Path) -> None:
    # The control for the broken case: the project built here is valid, and the open does drop a stray table.
    project_path, sid, a_tables, b_tables = _two_source_project(tmp_path)
    probe = ProjectStore.open(ProjectStore.data_file_for(str(project_path)))
    try:
        probe.call(lambda s: s.create_table_as_select("src_stray_g1", f'SELECT * FROM "{b_tables[0]}"',
                                                      expected_headers=["id", "amount", "qty"]))
    finally:
        probe.close()
    reopened = _open(project_path)
    try:
        assert reopened._source_load_errors == {}
        assert sorted(reopened._loaded_candidates) == sorted([sid, "other"])
        assert tables(reopened) == sorted([*a_tables, *b_tables])
    finally:
        reopened._close_project_store()


@pytest.mark.parametrize("broken", ["other_table_missing", "derived_table_of_the_first_missing"])
def test_one_broken_store_source_is_refused_by_name_and_no_table_of_any_source_is_dropped(
    tmp_path: Path, broken: str
) -> None:
    project_path, sid, a_tables, b_tables = _two_source_project(tmp_path)
    g1, d1 = a_tables
    headers = ["id", "amount", "qty"]
    probe = ProjectStore.open(ProjectStore.data_file_for(str(project_path)))
    try:
        probe.call(lambda s: s.create_table_as_select("src_stray_g1", f'SELECT * FROM "{d1}"', expected_headers=headers))
        probe.call(lambda s: s.drop_table(b_tables[0] if broken == "other_table_missing" else d1))
    finally:
        probe.close()
    expected_before = _tables_in_file(project_path)
    reopened = _open(project_path)
    try:
        bad = "other" if broken == "other_table_missing" else sid
        good = sid if broken == "other_table_missing" else "other"
        missing = b_tables[0] if broken == "other_table_missing" else d1
        assert [k for k in reopened._source_load_errors if k != "__active_selection__"] == [bad]
        assert f"Table '{missing}' is missing from the store." in reopened._source_load_errors[bad]
        assert good in reopened._loaded_candidates and bad not in reopened._loaded_candidates
    finally:
        reopened._close_project_store()
    assert _tables_in_file(project_path) == expected_before, "a table was dropped although one source was refused"
    assert "src_stray_g1" in expected_before and g1 in expected_before


# ------------------------------------------------------------------ 5. Grid filter, sort and page after a command


def _grid(controller: StudioController) -> Any:
    return controller._store_table_model


def test_removing_a_column_drops_its_grid_filter_and_sort_and_keeps_the_others(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.sortByColumn(HEADERS.index("region"))
        assert grid.columnFilter("region") and grid.sortColumn == "region"
        assert remove(controller, sid, "region") is True
        assert grid.columnFilter("region") == {}, "the filter of a removed column stays"
        assert grid.columnFilter("qty") == {"operator": "greater_than", "value": "0"}
        assert grid.sortColumn == "" and grid.sortDirection == ""
        assert grid._filtered_rows == len([r for r in ROWS if r[3] > 0])
    finally:
        controller._close_project_store()


def test_removing_another_column_keeps_the_grid_sort(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.sortByColumn(HEADERS.index("amount"))
        grid.sortByColumn(HEADERS.index("amount"))  # descending
        assert remove(controller, sid, "region") is True
        assert (grid.sortColumn, grid.sortDirection) == ("amount", "descending")
        assert grid._rows[0]["amount"] == str(ROWS[-1][2])
    finally:
        controller._close_project_store()


def test_renaming_a_column_carries_the_grid_filter_and_sort_to_the_new_name(tmp_path: Path) -> None:
    # E1a-3 Part 0 item 4 replaces the E1a-2 pinned behaviour (the filter and sort were dropped on a rename).
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.sortByColumn(HEADERS.index("region"))
        assert rename(controller, sid, "region", "area") is True
        assert grid.columnFilter("region") == {}
        assert grid.columnFilter("area") == {"operator": "equals", "value": "R1"}
        assert grid.columnFilter("qty") == {"operator": "greater_than", "value": "0"}
        assert grid.sortColumn == "area"
    finally:
        controller._close_project_store()


def test_duplicating_and_moving_keep_the_grid_filter_and_sort(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        grid = _grid(controller)
        grid.setColumnFilter("region", "equals", "R1")
        grid.sortByColumn(HEADERS.index("amount"))
        assert duplicate(controller, sid, "region", "area") is True
        assert move(controller, sid, "amount", "left") is True
        assert grid.columnFilter("region") == {"operator": "equals", "value": "R1"}
        assert grid.sortColumn == "amount"
        assert grid._filtered_rows == len([r for r in ROWS if r[1] == "R1"])
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["remove", "rename", "duplicate", "move"])
def test_the_grid_keeps_its_page_after_a_command(tmp_path: Path, command: str) -> None:
    # E1a-3 Part 0 item 4 replaces the E1a-2 pinned behaviour (the grid went back to page 1): the row count is
    # unchanged by these commands, so the page that was open stays open and shows the rows of that page.
    rows = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 1201)]
    controller, sid = make_controller(tmp_path, rows=rows)
    try:
        grid = _grid(controller)
        grid.nextPage()
        assert grid.currentPage == 2 and grid.pageCount == 3
        run = {
            "remove": lambda: remove(controller, sid, "region"),
            "rename": lambda: rename(controller, sid, "region", "area"),
            "duplicate": lambda: duplicate(controller, sid, "region", "area"),
            "move": lambda: move(controller, sid, "region", "left"),
        }[command]
        assert run() is True
        assert grid.currentPage == 2 and grid.pageCount == 3
        assert grid._rows[0]["id"] == "501", "the open page must show its own rows of the new table"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 6. The table is still the previous table at commit


@pytest.mark.parametrize("command", ["remove", "rename", "duplicate", "move"])
def test_a_project_that_changed_under_the_job_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before_tables = tables(controller)
        before_candidate = controller._active_store_candidate
        real = StudioController._commit_store_step

        def tampered(self: StudioController, result: dict[str, Any], store: Any) -> bool:
            # Something else rebinds the source to another table between the end of the job and the handler.
            self._project["data_sources"][0]["store"]["table"] = "src_elsewhere_g1"
            return real(self, result, store)

        monkeypatch.setattr(StudioController, "_commit_store_step", tampered)
        run = {
            "remove": lambda: remove(controller, sid, "region"),
            "rename": lambda: rename(controller, sid, "region", "area"),
            "duplicate": lambda: duplicate(controller, sid, "region", "area"),
            "move": lambda: move(controller, sid, "region", "left"),
        }[command]
        assert run() is True
        assert controller.statusMessage.endswith("The table was not changed.")
        assert controller._active_store_candidate is before_candidate, "the candidate was swapped on a stale table"
        assert record(controller)["table"] == "src_elsewhere_g1" and "derived" not in record(controller)
        assert tables(controller) == before_tables, "the new table was not dropped"
        assert controller._project_store.is_commit_pending is False
    finally:
        controller._close_project_store()
