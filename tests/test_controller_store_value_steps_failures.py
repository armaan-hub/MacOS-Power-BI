"""E2a-1 part B1: the refusals, cancel and failure paths, unsaved work, Save As, Reload and Undo of the six value
commands (Filter rows, Remove duplicates, Remove blank rows, Trim Text, Clean Text, Replace Values).

Same style as the keep and remove rows tests: a real StudioController on a real imported CSV store project; a broken
rule shows as an AssertionError.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, ProjectFileError, validate_project
from analytics_studio.store import stats as store_stats
from analytics_studio.store.base import StoreError
from analytics_studio.store.duck_store import DuckStore
from analytics_studio.store.session import ProjectStore
from tests.store_undo_support import full_state, undo
from tests.store_value_step_support import (
    COMMAND_IDS,
    COMMANDS,
    FIXTURES,
    HEADERS_V,
    ROWS_V,
    assert_unchanged,
    cells_of,
    derived_name,
    file_hash,
    make_controller,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    run,
    set_measure,
    slow_ctas,
    snapshot,
    table_rows,
    tables,
    wait_for_job,
    write_csv,
)
from tests.test_controller_store_column_steps import refuse
from tests.test_controller_store_keep_rows import keep_top, reopen
from tests.test_controller_store_remove_column import BUSY_TEXT

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)
CAP_TEXT = ("This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.")


def _cells(command: str) -> list[list[str]]:
    return cells_of(COMMANDS[command]["rows"])


def _make(tmp_path: Path) -> tuple[StudioController, str]:
    return make_controller(tmp_path, HEADERS_V, ROWS_V)


# ------------------------------------------------------------------ refusals shared by all the commands


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_when_the_store_is_busy(tmp_path: Path, command: str) -> None:
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
    try:
        size = os.path.getsize(controller._project_store.path)
        monkeypatch.setattr(StudioController, "_store_free_space", lambda self, d: int(size * 1.1) - 1)
        refuse(controller, lambda: COMMANDS[command]["start"](controller, sid), COMMANDS[command]["disk"])
        monkeypatch.setattr(StudioController, "_store_free_space", lambda self, d: size * 2)
        assert COMMANDS[command]["run"](controller, sid) is True
    finally:
        controller._close_project_store()


_PARQUET_CALLS = {
    "filter": lambda c, sid: c.filterStoreRows(sid, "a", "equals", "1"),
    "duplicates": lambda c, sid: c.removeStoreDuplicates(sid, []),
    "blank": lambda c, sid: c.removeStoreBlankRows(sid),
    "trim": lambda c, sid: c.trimStoreColumn(sid, "b"),
    "clean": lambda c, sid: c.cleanStoreColumn(sid, "b"),
    "replace": lambda c, sid: c.replaceStoreValue(sid, "b", "x", "z"),
}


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
        refuse(controller, lambda: _PARQUET_CALLS[command](controller, sid),
               f"{COMMANDS[command]['name']} is not available for Parquet tables yet.")
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_in_memory_tables_and_unknown_tables(tmp_path: Path, command: str) -> None:
    from analytics_studio.file_import import parse_file

    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, "x"], [3, "y"]])
    controller = StudioController()
    try:
        assert controller._commit_import(source, parse_file(source)) is True
        sid = controller._active_source_id
        before = json.dumps(controller._project, sort_keys=True, default=str)
        calls = {
            "filter": lambda t: controller.filterStoreRows(t, "a", "equals", "1"),
            "duplicates": lambda t: controller.removeStoreDuplicates(t, []),
            "blank": lambda t: controller.removeStoreBlankRows(t),
            "trim": lambda t: controller.trimStoreColumn(t, "b"),
            "clean": lambda t: controller.cleanStoreColumn(t, "b"),
            "replace": lambda t: controller.replaceStoreValue(t, "b", "x", "z"),
        }
        name = COMMANDS[command]["name"]
        assert calls[command](sid) is False
        assert controller.statusMessage == f"{name} is available only for large-data tables imported from CSV."
        assert calls[command]("no such table") is False
        assert controller.statusMessage == "The table was not found."
        assert json.dumps(controller._project, sort_keys=True, default=str) == before
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_a_store_source_of_another_kind_and_a_table_that_is_not_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
    try:
        starts = {
            "filter": lambda ref: controller.filterStoreRows(ref, "name", "contains", "n"),
            "duplicates": lambda ref: controller.removeStoreDuplicates(ref, []),
            "blank": lambda ref: controller.removeStoreBlankRows(ref),
            "trim": lambda ref: controller.trimStoreColumn(ref, "name"),
            "clean": lambda ref: controller.cleanStoreColumn(ref, "note"),
            "replace": lambda ref: controller.replaceStoreValue(ref, "name", "Bob", "Rob"),
        }
        assert starts[command](record(controller)["table"]) is True
        wait_for_job(controller)
        assert table_rows(controller) == _cells(command)
        assert starts[command]("sales") is True
        wait_for_job(controller)
        assert len(record(controller)["derived"]["steps"]) == 2
    finally:
        controller._close_project_store()


def _set_up_cap(controller: StudioController, steps: int) -> None:
    rec = record(controller)
    rec["derived"] = {"raw_table": rec["table"], "raw_headers": list(rec["headers"]),
                      "raw_physical_types": list(rec["physical_types"]), "raw_row_count": rec["row_count"],
                      "steps": [{"op": "keep_top_rows", "count": 5}] * steps}


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_refuses_a_257th_step(tmp_path: Path, command: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 1)
        assert COMMANDS[command]["run"](controller, sid) is True  # the 256th step
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        refuse(controller, lambda: COMMANDS[command]["again"](controller, sid), CAP_TEXT)
    finally:
        controller._close_project_store()


def test_the_256_cap_counts_the_value_steps_with_the_other_steps(tmp_path: Path) -> None:
    rows = [[f"N{i} ", i, "2026-01-01", f"k{i}"] for i in range(1, 31)]
    controller, sid = make_controller(tmp_path, HEADERS_V, rows)
    try:
        _set_up_cap(controller, STORE_DERIVED_MAX_STEPS - 6)
        assert run(controller, "trimStoreColumn", sid, "name") is True
        assert run(controller, "cleanStoreColumn", sid, "note") is True
        assert run(controller, "replaceStoreValue", sid, "note", "k1", "one") is True
        assert run(controller, "filterStoreRows", sid, "name", "not_equals", "N2") is True
        assert run(controller, "removeStoreDuplicates", sid, ["note"]) is True
        assert run(controller, "removeStoreBlankRows", sid) is True
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        for start in (lambda: controller.trimStoreColumn(sid, "name"),
                      lambda: controller.cleanStoreColumn(sid, "note"),
                      lambda: controller.replaceStoreValue(sid, "note", "a", "b"),
                      lambda: controller.filterStoreRows(sid, "name", "equals", "x"),
                      lambda: controller.removeStoreDuplicates(sid, []),
                      lambda: controller.removeStoreBlankRows(sid),
                      lambda: controller.keepTopStoreRows(sid, 2)):
            refuse(controller, start, CAP_TEXT)
        project = json.loads(json.dumps(controller._project))
        project["data_sources"][0]["store"]["derived"]["steps"].append({"op": "remove_blank_rows"})
        with pytest.raises(ProjectFileError):
            validate_project(project)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ cancel and failure leave nothing


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_cancel_at_the_ctas_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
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
        assert table_rows(controller) == _cells(command)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_in_stats_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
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

    controller, sid = _make(tmp_path)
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
        assert seen[0]["data_sources"][0]["store"]["derived"]["steps"] == [COMMANDS[command]["step"]]
        assert controller.statusMessage == COMMANDS[command]["failed"]
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_failure_during_the_swap_restores_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = _make(tmp_path)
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
        assert controller._store_table_model._total_rows == len(ROWS_V), "the grid shows the old table again"
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_grid_failure_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    controller, sid = _make(tmp_path)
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

    controller, sid = _make(tmp_path)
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

    controller, sid = _make(tmp_path)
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

    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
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
            assert reopened._active_store_candidate.headers == HEADERS_V
            assert reopened._active_store_candidate.row_count == len(ROWS_V)
            assert "derived" not in record(reopened)
            assert tables(reopened) == [g1]
            assert table_rows(reopened) == cells_of(ROWS_V)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_discard_reopens_as_last_saved(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert run(controller, "trimStoreColumn", sid, "name") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        saved_bytes = file_hash(project_path)
        d1 = derived_name(controller, sid, 1)
        assert run(controller, "filterStoreRows", sid, "name", "contains", "n") is True
        assert run(controller, "removeStoreDuplicates", sid, []) is True
        assert len(tables(controller)) == 4
        assert file_hash(project_path) == saved_bytes
        controller._dirty = False
        controller._close_project_store()  # discard
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.row_count == len(ROWS_V)
            assert record(reopened)["derived"]["steps"] == [{"op": "trim_text", "column": "name"}]
            assert tables(reopened) == sorted([raw_name(reopened, sid), d1])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_commands_then_save_reclaims_the_middle_table(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert run(controller, "replaceStoreValue", sid, "name", "Bob", "Rob") is True
        assert run(controller, "removeStoreDuplicates", sid, []) is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1),
                                             derived_name(controller, sid, 2)])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 2)])
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_save_as_copies_every_referenced_table_and_the_copy_opens(tmp_path: Path, command: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert COMMANDS[command]["run"](controller, sid) is True
        first, second = tmp_path / "a.npa", tmp_path / "copies" / "b.npa"
        second.parent.mkdir()
        assert controller._save_to(first) is True
        assert controller._save_to(second) is True
        controller._close_project_store()
        copy = reopen(second)
        try:
            assert copy._active_store_candidate.headers == HEADERS_V
            assert copy._active_store_candidate.row_count == len(COMMANDS[command]["rows"])
            assert tables(copy) == sorted([raw_name(copy, sid), derived_name(copy, sid, 1)])
            assert record(copy)["derived"]["steps"] == [COMMANDS[command]["step"]]
            assert table_rows(copy) == _cells(command)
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
    controller, sid = _make(tmp_path)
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
    controller, sid = _make(tmp_path)
    try:
        assert COMMANDS[command]["run"](controller, sid) is True
        g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        g2 = ProjectStore.table_name(sid, 2)
        rec = record(controller)
        assert "derived" not in rec and rec["table"] == g2 and rec["headers"] == HEADERS_V
        assert rec["row_count"] == len(ROWS_V) == controller._active_store_candidate.row_count
        assert table_rows(controller) == cells_of(ROWS_V)
        assert tables(controller) == sorted([g1, d1, g2])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [g2]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ undo (E1c-1: one level, same session, before a save)


def _measures(controller: StudioController) -> None:
    set_measure(controller, "Rows", "COUNTROWS(sales) + 0")
    set_measure(controller, "Qty Total", "SUM(sales[qty])")


@pytest.mark.parametrize("command", COMMAND_IDS)
def test_undo_gives_back_exactly_the_table_before_the_step(tmp_path: Path, command: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        before = full_state(controller)
        before_tables = tables(controller)
        assert COMMANDS[command]["run"](controller, sid) is True, controller.statusMessage
        after = full_state(controller)
        assert after["project"] != before["project"] and after["table"] != before["table"], "the step did something"
        assert controller.canUndoStoreStep is True
        assert len(tables(controller)) == len(before_tables) + 1
        assert undo(controller, sid) is True, controller.statusMessage
        assert controller.statusMessage.startswith("Undid the last step: ") and controller.statusMessage.endswith(".")
        restored = full_state(controller)
        for key in before:
            assert restored[key] == before[key], f"{key} differs after undo of {command}"
        assert restored["candidate"] is before["candidate"]
        assert restored["cells"] == cells_of(ROWS_V)
        assert tables(controller) == before_tables, "the table of the undone step was not dropped"
        assert "derived" not in record(controller)
        assert controller.canUndoStoreStep is False
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("command", ["filter", "duplicates"])
def test_undo_of_a_row_dropping_step_brings_the_rows_and_the_measures_back(tmp_path: Path, command: str) -> None:
    controller, sid = _make(tmp_path)
    try:
        _measures(controller)
        before_measures = dict(controller._measure_values)
        assert COMMANDS[command]["run"](controller, sid) is True
        assert controller._measure_values["Rows"] == str(len(COMMANDS[command]["rows"]))
        assert controller._measure_values != before_measures, "the step changed the measures"
        assert undo(controller, sid) is True
        assert controller._measure_values == before_measures
        assert controller._active_store_candidate.row_count == len(ROWS_V)
        assert controller._store_table_model._total_rows == len(ROWS_V)
    finally:
        controller._close_project_store()


def test_undo_after_a_save_is_refused_by_name_for_a_value_step_and_the_next_step_can_be_undone(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert run(controller, "trimStoreColumn", sid, "name") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        assert controller.canUndoStoreStep is False
        state = full_state(controller)
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            "Cannot undo the last step: the project was saved after it. The table before it still exists, "
            "but undo is only available before the next save. Importing the table again starts over and clears all steps.")
        assert full_state(controller) == state
        assert run(controller, "filterStoreRows", sid, "name", "contains", "n") is True
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.row_count == len(ROWS_V)
    finally:
        controller._close_project_store()


def test_a_canceled_value_step_does_not_disturb_the_undo_record_of_the_step_before(tmp_path: Path) -> None:
    controller, sid = _make(tmp_path)
    try:
        assert keep_top(controller, sid, 8) is True
        record_object = controller._store_undo[sid]
        assert controller.trimStoreColumn(sid, "qty") is False  # refused: a number column
        assert controller.filterStoreRows(sid, "nope", "equals", "x") is False
        assert controller._store_undo[sid] is record_object and controller.canUndoStoreStep is True
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.row_count == len(ROWS_V)
    finally:
        controller._close_project_store()
