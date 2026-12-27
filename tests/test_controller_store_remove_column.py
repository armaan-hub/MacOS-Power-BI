"""E1a-1: "Remove column" on a store-backed CSV table, through a real StudioController.

Every test imports a real CSV through the real large-import path, runs the real command and reads the
real store, project file and controller state. A broken rule shows as an AssertionError.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.project import STORE_DERIVED_MAX_STEPS, load_project
from analytics_studio.store import stats as store_stats
from analytics_studio.store.base import StoreBusyError, StoreError
from analytics_studio.store.session import ProjectStore

HEADERS = ["id", "region", "amount", "qty"]
ROWS = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 8)]
BUSY_TEXT = "The large-data store is busy. Try again in a moment."


@pytest.fixture
def qapp() -> QApplication:
    return QApplication.instance() or QApplication(["remove_column_test"])


@pytest.fixture(autouse=True)
def no_blocking_dialogs(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    def bad(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"A blocking dialog was opened: {args} {kwargs}")

    for owner, name in (
        (QFileDialog, "getOpenFileName"), (QFileDialog, "getSaveFileName"), (QFileDialog, "getExistingDirectory"),
        (QMessageBox, "information"), (QMessageBox, "critical"), (QMessageBox, "question"),
        (QInputDialog, "getText"), (QInputDialog, "getItem"), (QDialog, "exec"), (QDialog, "exec_"),
    ):
        monkeypatch.setattr(owner, name, bad)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)


def write_csv(path: Path, headers: list[str] = HEADERS, rows: list[list[Any]] = ROWS) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


def wait_for_job(controller: StudioController, timeout: float = 30.0) -> None:
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while controller._large_import_job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    assert controller._large_import_job is None, "the job did not finish"


def make_controller(tmp_path: Path, headers: list[str] = HEADERS, rows: list[list[Any]] = ROWS,
                    stem: str = "sales") -> tuple[StudioController, str]:
    path = write_csv(tmp_path / f"{stem}.csv", headers, rows)
    appdata = tmp_path / "appdata"
    appdata.mkdir(exist_ok=True)
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(appdata)  # type: ignore[method-assign]
    assert controller._import_large(path, {"kind": "csv", "options": {}}) is True
    wait_for_job(controller)
    assert controller._active_store_candidate is not None
    return controller, controller._active_store_candidate.source_id


def remove(controller: StudioController, source_id: str, column: str) -> bool:
    started = controller.removeStoreColumn(source_id, column)
    if started:
        wait_for_job(controller)
    return started


def tables(controller: StudioController) -> list[str]:
    return sorted(controller._project_store.call(lambda s: s.table_names()))


def record(controller: StudioController) -> dict[str, Any]:
    return controller._project["data_sources"][0]["store"]


def table_rows(controller: StudioController) -> list[list[str]]:
    """Every cell of the live table, read through the real store reader (headers in order)."""
    candidate = controller._active_store_candidate
    names = ", ".join('"' + h.replace('"', '""') + '"' for h in candidate.headers)
    store = controller._project_store.store
    return [list(r) for r in store.execute(f'SELECT {names} FROM "{candidate.store_table}" ORDER BY __rn', [])]


def snapshot(controller: StudioController) -> dict[str, Any]:
    """Everything a failed Remove column must leave alone."""
    candidate = controller._active_store_candidate
    return {
        "tables": tables(controller),
        "project": json.dumps(controller._project, sort_keys=True, default=str),
        "candidate": candidate,
        "headers": list(controller._headers),
        "dirty": controller._dirty,
        "loaded": dict(controller._loaded_candidates),
        "raw": dict(controller._raw_candidates),
        "query": dict(controller._query_candidates),
        "grid_headers": list(controller._store_table_model._headers),
        "grid_table": controller._store_table_model._table_name,
        "pending": controller._project_store.is_commit_pending,
    }


def assert_unchanged(controller: StudioController, before: dict[str, Any]) -> None:
    after = snapshot(controller)
    assert after["tables"] == before["tables"], "the store tables changed (an orphan table or a drop)"
    assert after["project"] == before["project"], "the project changed"
    assert after["candidate"] is before["candidate"], "the candidate was swapped"
    assert after["headers"] == before["headers"]
    assert after["dirty"] == before["dirty"], "the dirty flag changed"
    for key in ("loaded", "raw", "query"):
        assert after[key] == before[key] and all(after[key][k] is v for k, v in before[key].items()), key
    assert after["grid_headers"] == before["grid_headers"] and after["grid_table"] == before["grid_table"]
    assert after["pending"] is False, "commit_pending was left set"
    assert controller._large_import_job is None


def raw_name(controller: StudioController, source_id: str) -> str:
    return ProjectStore.table_name(source_id, 1)


def derived_name(controller: StudioController, source_id: str, k: int) -> str:
    return f"{raw_name(controller, source_id)}_d{k}"


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def set_measure(controller: StudioController, name: str, expression: str) -> None:
    assert controller.create_measure(name, expression) is True, controller.statusMessage


# ------------------------------------------------------------------ happy path


def test_remove_save_close_reopen(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        set_measure(controller, "Amount Total", "SUM(sales[amount])")
        before_values = dict(controller._measure_values)
        key_before = controller._store_key_base()
        g1, d1, d2 = raw_name(controller, sid), derived_name(controller, sid, 1), derived_name(controller, sid, 2)

        assert remove(controller, sid, "region") is True
        assert controller.statusMessage == "Removed column 'region': 3 columns, 7 rows."
        assert remove(controller, sid, "id") is True
        assert controller._active_store_candidate.headers == ["amount", "qty"]
        assert controller._active_store_candidate.store_table == d2
        assert controller.dirty is True
        # Nothing is dropped before a save: the raw table and both derived tables exist.
        assert tables(controller) == sorted([g1, d1, d2])
        rec = record(controller)
        assert rec["table"] == d2 and rec["headers"] == ["amount", "qty"] and rec["row_count"] == 7
        assert rec["derived"]["raw_table"] == g1 and rec["derived"]["raw_headers"] == HEADERS
        assert rec["derived"]["steps"] == [
            {"op": "remove_column", "column": "region"}, {"op": "remove_column", "column": "id"}]
        assert list(rec["column_types"]) == ["amount", "qty"]
        assert list(controller._project["model"]["tables"][0]["column_types"]) == ["amount", "qty"]
        # A measure over a kept column gives the same value, and the cache key moved to the new table.
        assert controller._measure_values == before_values
        assert controller._store_key_base() != key_before
        assert d2 in controller._store_key_base()[1][0]
        assert table_rows(controller) == [[str(r[2]), str(r[3])] for r in ROWS]

        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        # The save reclaims the middle table only: the raw table and the current derived table stay.
        assert tables(controller) == sorted([g1, d2])
        saved = json.loads(project_path.read_text(encoding="utf-8"))
        assert saved["format_version"] == 99  # UX4.1: a large table is imported under import rules 2
        assert saved["data_sources"][0]["store"]["derived"]["steps"][1] == {"op": "remove_column", "column": "id"}
        loaded, recovered = load_project(project_path)
        assert recovered is False and loaded["data_sources"][0]["store"]["table"] == d2
        controller._close_project_store()

        reopened = StudioController()
        reopened._store_async = False
        try:
            assert reopened.open_project_path(project_path) is True
            assert reopened._source_load_errors == {}
            assert reopened._active_store_candidate.headers == ["amount", "qty"]
            assert reopened._active_store_candidate.row_count == 7
            assert record(reopened)["derived"]["steps"] == rec["derived"]["steps"]
            assert tables(reopened) == sorted([g1, d2]), "open must keep the raw table and the derived table"
            assert table_rows(reopened) == [[str(r[2]), str(r[3])] for r in ROWS]
            assert reopened._measure_values == before_values
            # A reopened derived table can be derived again, and the saved raw table is still readable.
            assert reopened.removeStoreColumn(sid, "amount") is False
            assert reopened.statusMessage == (
                "Cannot remove column 'amount': it is still used by measure 'Amount Total'.")
            reopened._project["model"]["measures"] = [
                m for m in reopened._project["model"]["measures"] if m["name"] != "Amount Total"]
            assert remove(reopened, sid, "amount") is True
            assert record(reopened)["table"] == derived_name(reopened, sid, 3)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_two_removes_then_discard_reopens_as_last_saved(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        g1 = raw_name(controller, sid)
        saved_bytes = file_hash(project_path)
        assert controller.dirty is False
        assert remove(controller, sid, "region") is True
        assert controller.dirty is True, "a removed column is an unsaved change"
        assert remove(controller, sid, "id") is True
        assert tables(controller) == sorted([g1, derived_name(controller, sid, 1), derived_name(controller, sid, 2)])
        assert file_hash(project_path) == saved_bytes, "the project file must not change before a save"
        controller._dirty = False
        controller._close_project_store()  # discard: nothing is saved

        reopened = StudioController()
        reopened._store_async = False
        try:
            assert reopened.open_project_path(project_path) is True
            assert reopened._active_store_candidate.headers == HEADERS
            assert "derived" not in record(reopened)
            assert tables(reopened) == [g1]  # the two unsaved derived tables are reclaimed at open
            assert table_rows(reopened) == [[str(v) for v in r] for r in ROWS]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_crash_before_save_leaves_the_saved_project_and_old_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        assert remove(controller, sid, "region") is True
        assert remove(controller, sid, "id") is True
        assert controller._save_to(project_path) is True  # state S: saved with d2
        saved_bytes = file_hash(project_path)
        d2 = derived_name(controller, sid, 2)
        assert remove(controller, sid, "amount") is True  # d3, then the process "crashes"
        assert file_hash(project_path) == saved_bytes
        assert d2 in tables(controller), "the table the saved project names must still exist"
        controller._close_project_store()

        reopened = StudioController()
        reopened._store_async = False
        try:
            assert reopened.open_project_path(project_path) is True
            assert reopened._source_load_errors == {}
            assert record(reopened)["table"] == d2
            assert reopened._active_store_candidate.headers == ["amount", "qty"]
            assert table_rows(reopened) == [[str(r[2]), str(r[3])] for r in ROWS]
            assert derived_name(reopened, sid, 3) not in tables(reopened)
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_third_remove_picks_d3_even_with_a_stray_d2(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        d1, d2, d3 = (derived_name(controller, sid, k) for k in (1, 2, 3))
        headers = record(controller)["headers"]
        controller._project_store.call(
            lambda s: s.create_table_as_select(d2, f'SELECT * FROM "{d1}"', expected_headers=headers))
        assert remove(controller, sid, "id") is True
        assert record(controller)["table"] == d3
        assert d2 in tables(controller)
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        # The stray d2 and the middle table d1 are both reclaimed; raw and d3 stay.
        assert tables(controller) == sorted([raw_name(controller, sid), d3])
    finally:
        controller._close_project_store()


def test_save_as_copies_every_referenced_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        first = tmp_path / "one" / "a.npa"
        first.parent.mkdir()
        assert controller._save_to(first) is True
        assert remove(controller, sid, "id") is True
        second = tmp_path / "two" / "b.npa"
        second.parent.mkdir()
        assert controller._save_to(second) is True
        g1, d2 = raw_name(controller, sid), derived_name(controller, sid, 2)
        assert tables(controller) == sorted([g1, d2])
        controller._close_project_store()

        reopened = StudioController()
        reopened._store_async = False
        try:
            assert reopened.open_project_path(second) is True
            assert reopened._source_load_errors == {}
            assert tables(reopened) == sorted([g1, d2])
            assert reopened._active_store_candidate.headers == ["amount", "qty"]
            assert table_rows(reopened) == [[str(r[2]), str(r[3])] for r in ROWS]
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_missing_raw_table_on_open_is_refused_and_nothing_is_dropped(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
    stray = "src_stray_g1"
    try:
        assert remove(controller, sid, "region") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        headers = record(controller)["headers"]
        controller._project_store.call(
            lambda s: s.create_table_as_select(stray, f'SELECT * FROM "{d1}"', expected_headers=headers))
        controller._project_store.call(lambda s: s.drop_table(g1))
        controller._close_project_store()

        reopened = StudioController()
        reopened._store_async = False
        try:
            reopened.open_project_path(project_path)
            assert sid in reopened._source_load_errors
            assert f"Table '{g1}' is missing from the store." in reopened._source_load_errors[sid]
            assert reopened._active_store_candidate is None
        finally:
            reopened._close_project_store()
        # Nothing was dropped: the derived table and the stray table are still in the file.
        probe = ProjectStore.open(ProjectStore.data_file_for(str(project_path)))
        try:
            assert sorted(probe.call(lambda s: s.table_names())) == sorted([d1, stray])
        finally:
            probe.close()
    finally:
        controller._close_project_store()


def test_open_with_an_intact_raw_table_does_reclaim_strays(tmp_path: Path) -> None:
    # The control for the test above: with both tables valid, the open does drop the stray table.
    controller, sid = make_controller(tmp_path)
    d1 = derived_name(controller, sid, 1)
    stray = "src_stray_g1"
    try:
        assert remove(controller, sid, "region") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        headers = record(controller)["headers"]
        controller._project_store.call(
            lambda s: s.create_table_as_select(stray, f'SELECT * FROM "{d1}"', expected_headers=headers))
        controller._close_project_store()
        reopened = StudioController()
        reopened._store_async = False
        try:
            assert reopened.open_project_path(project_path) is True
            assert tables(reopened) == sorted([raw_name(reopened, sid), d1])
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("damage,fragment", [
    ("wrong_columns", "Columns differ"),
    ("wrong_rows", "Row count differs"),
    ("derived_wrong_columns", "Columns differ"),
    ("derived_wrong_rows", "Row count differs"),
])
def test_open_checks_the_raw_table_columns_and_row_count(tmp_path: Path, damage: str, fragment: str) -> None:
    controller, sid = make_controller(tmp_path)
    g1, d1 = raw_name(controller, sid), derived_name(controller, sid, 1)
    try:
        assert remove(controller, sid, "region") is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        controller._close_project_store()
        probe = ProjectStore.open(ProjectStore.data_file_for(str(project_path)))
        try:
            if damage == "wrong_rows":
                # Same four columns, but only 3 of the 7 rows.
                probe.call(lambda s: s.create_table_as_select(
                    "keep_part", f'SELECT * FROM "{g1}" WHERE __rn < 3', expected_headers=HEADERS))
                probe.call(lambda s: s.drop_table(g1))
                probe.call(lambda s: s.create_table_as_select(g1, 'SELECT * FROM "keep_part"', expected_headers=HEADERS))
                probe.call(lambda s: s.drop_table("keep_part"))
            elif damage == "derived_wrong_rows":
                probe.call(lambda s: s.create_table_as_select(
                    "keep_part", f'SELECT * FROM "{d1}" WHERE __rn < 3', expected_headers=["id", "amount", "qty"]))
                probe.call(lambda s: s.drop_table(d1))
                probe.call(lambda s: s.create_table_as_select(
                    d1, 'SELECT * FROM "keep_part"', expected_headers=["id", "amount", "qty"]))
                probe.call(lambda s: s.drop_table("keep_part"))
            elif damage == "derived_wrong_columns":
                # The raw table's four columns stand in for the derived table.
                probe.call(lambda s: s.drop_table(d1))
                probe.call(lambda s: s.create_table_as_select(d1, f'SELECT * FROM "{g1}"', expected_headers=HEADERS))
            else:
                # The derived table's three columns stand in for the raw table.
                probe.call(lambda s: s.drop_table(g1))
                probe.call(lambda s: s.create_table_as_select(
                    g1, f'SELECT * FROM "{d1}"', expected_headers=["id", "amount", "qty"]))
        finally:
            probe.close()
        reopened = StudioController()
        reopened._store_async = False
        try:
            reopened.open_project_path(project_path)
            assert sid in reopened._source_load_errors
            assert fragment in reopened._source_load_errors[sid], reopened._source_load_errors[sid]
            assert f"'{d1 if damage.startswith('derived') else g1}'" in reopened._source_load_errors[sid]
            assert reopened._active_store_candidate is None
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ failures after the new table exists


def test_cancel_at_the_ctas_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.duck_store import DuckStore

    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = DuckStore.create_table_as_select

        def cancelling(self, name, select_sql, *, expected_headers, cancel_event=None):
            controller._project_store.request_cancel()  # the user pressed Cancel just before the table is built
            return real(self, name, select_sql, expected_headers=expected_headers, cancel_event=cancel_event)

        monkeypatch.setattr(DuckStore, "create_table_as_select", cancelling)
        assert remove(controller, sid, "region") is True
        assert controller.statusMessage == "Remove column canceled."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_cancel_after_the_ctas_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: dict[str, Any] = {}
        real = store_stats.compute_table_stats

        def cancelling(store, table, column_types, **kwargs):
            seen["table_existed"] = store.has_table(table)
            controller._project_store.request_cancel()
            return real(store, table, column_types, **kwargs)

        monkeypatch.setattr(store_stats, "compute_table_stats", cancelling)
        assert remove(controller, sid, "region") is True
        assert seen["table_existed"] is True, "the cancel must come after the table was built"
        assert controller.statusMessage == "Remove column canceled."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_failure_in_stats_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        seen: dict[str, Any] = {}

        def failing(store, table, column_types, **kwargs):
            seen["table_existed"] = store.has_table(table)
            raise StoreError("stats broke")

        monkeypatch.setattr(store_stats, "compute_table_stats", failing)
        assert remove(controller, sid, "region") is True
        assert seen["table_existed"] is True
        assert controller.statusMessage == "stats broke"
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_failure_in_store_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = ProjectStore.validate_table
        seen: list[str] = []

        def failing(self, table, headers, physical_types, row_count):
            seen.append(table)
            raise StoreError(f"Table '{table}' does not match.")

        monkeypatch.setattr(ProjectStore, "validate_table", failing)
        assert remove(controller, sid, "region") is True
        monkeypatch.setattr(ProjectStore, "validate_table", real)
        assert seen == [derived_name(controller, sid, 1)], "the new table must be validated before the swap"
        assert controller.statusMessage == f"Could not remove the column: Table '{seen[0]}' does not match."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_failure_in_project_validation_drops_the_new_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import analytics_studio.controller as controller_module
    from analytics_studio.project import ProjectFileError

    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = controller_module.validate_project
        calls: list[int] = []

        def failing(value):
            calls.append(1)
            raise ProjectFileError("the project is not valid")

        monkeypatch.setattr(controller_module, "validate_project", failing)
        assert remove(controller, sid, "region") is True
        monkeypatch.setattr(controller_module, "validate_project", real)
        assert calls, "the next project must be validated before the swap"
        assert controller.statusMessage == "Could not remove the column. The table was not changed."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_failure_during_the_swap_restores_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        real = controller._refresh_model_view
        state = {"calls": 0}

        def failing_once() -> None:
            # Fails only once the new project is live (the dirty flag is set in the swap), not on an earlier refresh.
            if controller._dirty and not state["calls"]:
                state["calls"] += 1
                assert controller._active_store_candidate is not before["candidate"], "the swap had not happened"
                raise RuntimeError("refresh broke")
            real()

        monkeypatch.setattr(controller, "_refresh_model_view", failing_once)
        assert remove(controller, sid, "region") is True
        assert state["calls"] == 1, "the failure must happen after the swap"
        assert controller.statusMessage == "Could not remove the column. The table was not changed."
        assert_unchanged(controller, before)
        monkeypatch.setattr(controller, "_refresh_model_view", real)
        # The restored controller still works: a plain remove now succeeds.
        assert remove(controller, sid, "region") is True
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
    finally:
        controller._close_project_store()


def test_grid_failure_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller._save_to(tmp_path / "p.npa") is True
        before = snapshot(controller)
        monkeypatch.setattr(controller._store_table_model, "replace_data", lambda *a, **k: False)
        assert remove(controller, sid, "region") is True
        assert controller.statusMessage == "Could not remove the column. The table was not changed."
        monkeypatch.undo()
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_plan_refusal_by_the_engine_text_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The column exists for the controller's own check, but the planner refuses a name starting with "__".
    controller, sid = make_controller(tmp_path, headers=["id", "ok"], rows=[[1, 2]])
    try:
        before = snapshot(controller)
        from analytics_studio.store import pq_plan

        monkeypatch.setattr(pq_plan, "plan_step", lambda *a, **k: pq_plan.PlanRefusal("The planner says no."))
        assert remove(controller, sid, "ok") is True
        assert controller.statusMessage == "The planner says no."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ locks


def test_commit_pending_is_set_while_waiting_and_cleared_after(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
        assert remove(controller, sid, "region") is True
        assert seen["pending"] is True
        assert seen["lease"] == "refused: The store is busy with another operation."
        assert store.is_commit_pending is False
    finally:
        controller._close_project_store()


def test_readers_that_do_not_leave_refuse_the_command_and_clear_the_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        monkeypatch.setattr(StudioController, "_STORE_COLUMN_WAIT_S", 0.05)
        with controller._project_store.read_lease():
            assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_commit_pending_is_cleared_when_the_job_cannot_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.jobs import StoreJob

    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)

        def refusing(self, pool):
            raise StoreBusyError("The store is busy with another operation.")

        monkeypatch.setattr(StoreJob, "start", refusing)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == "The store is busy with another operation."
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ refusals


def assert_refused(controller: StudioController, source_ref: str, column: str, text: str,
                   before: dict[str, Any] | None = None) -> None:
    before = before or snapshot(controller)
    assert controller.removeStoreColumn(source_ref, column) is False
    assert controller.statusMessage == text
    assert_unchanged(controller, before)


def test_refuses_a_column_that_does_not_exist(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert_refused(controller, sid, "nope", "Column 'nope' does not exist.")
        assert_refused(controller, sid, "REGION", "Column 'REGION' does not exist.")
    finally:
        controller._close_project_store()


def test_refuses_the_last_column(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, headers=["a", "b"], rows=[[1, 2], [3, 4]], stem="two")
    try:
        assert remove(controller, sid, "a") is True
        assert_refused(controller, sid, "b", "Cannot remove the last column from a table.")
    finally:
        controller._close_project_store()


def test_refuses_when_the_store_is_busy(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = snapshot(controller)
        with controller._project_store.job():
            assert controller.removeStoreColumn(sid, "region") is False
            assert controller.statusMessage == BUSY_TEXT
        assert_unchanged(controller, before)
        # While another job object of the controller runs, the command is refused the same way.
        controller._large_import_job = object()
        try:
            assert controller.removeStoreColumn(sid, "region") is False
            assert controller.statusMessage == BUSY_TEXT
        finally:
            controller._large_import_job = None
        assert_unchanged(controller, before)
    finally:
        controller._close_project_store()


def test_refuses_when_the_disk_is_low(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        size = os.path.getsize(controller._project_store.path)
        asked: list[float] = []

        def free(self, directory: str) -> int:
            asked.append(size * 1.1)
            return int(size * 1.1) - 1

        monkeypatch.setattr(StudioController, "_store_free_space", free)
        assert_refused(controller, sid, "region", "Not enough free disk space to remove the column.")
        assert asked
        # Exactly 1.1 times the data file is enough.
        monkeypatch.setattr(StudioController, "_store_free_space", lambda self, d: size * 2)
        assert remove(controller, sid, "region") is True
    finally:
        controller._close_project_store()


def test_refuses_a_257th_step(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        rec = record(controller)
        g1 = rec["table"]
        steps = [{"op": "keep_top_rows", "count": 5}] * (STORE_DERIVED_MAX_STEPS - 1)
        rec["derived"] = {"raw_table": g1, "raw_headers": list(rec["headers"]),
                          "raw_physical_types": list(rec["physical_types"]),
                          "raw_row_count": rec["row_count"], "steps": steps}
        # 255 steps: one more is allowed (the 256th)
        assert remove(controller, sid, "region") is True
        assert len(record(controller)["derived"]["steps"]) == STORE_DERIVED_MAX_STEPS
        before = snapshot(controller)
        assert_refused(
            controller, sid, "id",
            "This table already has 256 Power Query steps, the most a table can keep. "
            "Import the table again to start over.", before)
    finally:
        controller._close_project_store()


def test_refuses_parquet_tables(tmp_path: Path) -> None:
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
        assert controller.canRemoveStoreColumn is False
        assert_refused(controller, sid, "a", "Remove column is not available for Parquet tables yet.")
        assert "derived" not in record(controller)
    finally:
        controller._close_project_store()


def test_refuses_in_memory_tables(tmp_path: Path) -> None:
    source = write_csv(tmp_path / "small.csv", ["a", "b"], [[1, 2], [3, 4]])
    controller = StudioController()
    try:
        assert controller._commit_import(source, parse_file(source)) is True
        sid = controller._active_source_id
        assert controller._active_store_candidate is None
        assert controller.canRemoveStoreColumn is False
        before = json.dumps(controller._project, sort_keys=True, default=str)
        assert controller.removeStoreColumn(sid, "a") is False
        assert controller.statusMessage == "Remove column is available only for large-data tables imported from CSV."
        assert json.dumps(controller._project, sort_keys=True, default=str) == before
        assert controller.removeStoreColumn("no such table", "a") is False
        assert controller.statusMessage == "The table was not found."
    finally:
        controller._close_project_store()


def test_table_can_be_named_by_store_table_or_model_name(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, record(controller)["table"], "region") is True
        assert remove(controller, "sales", "id") is True
        assert controller._active_store_candidate.headers == ["amount", "qty"]
    finally:
        controller._close_project_store()


def _relationship(project: dict[str, Any], sid: str) -> None:
    project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "r1", "from": "sales[region]", "to": "other[region]",
        "from_table_id": sid, "from_column": "region", "to_table_id": "other", "to_column": "region",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]


def _measure(project: dict[str, Any], sid: str) -> None:
    project["model"]["measures"] = [{"name": "Total", "expression": "SUM(sales[region])"}]


def _visual(project: dict[str, Any], sid: str) -> None:
    project["report"]["pages"][0]["visuals"] = [
        {"id": "v1", "type": "column", "title": "Chart", "fields": {"Axis": ["region"]}}]


def _filter(project: dict[str, Any], sid: str) -> None:
    project["report"]["pages"][0]["filters"] = [
        {"table_id": sid, "column": "region", "logic": "and", "clauses": [{"operator": "equals", "value": "R1"}]}]


def _key_column(project: dict[str, Any], sid: str) -> None:
    project["model"]["tables"][0]["key_column"] = "region"


def _sort_by(project: dict[str, Any], sid: str) -> None:
    project["model"]["tables"][0]["column_sort_by"] = {"id": "region"}


def _query_source(project: dict[str, Any], sid: str) -> None:
    project["data_sources"].append({
        "id": "q1", "name": "Q1", "kind": "query",
        "query_definition": {"operation": "reference", "source_ids": [sid]},
        "transform_steps": [{"op": "trim_text", "column": "region"}]})


REFERENCE_CASES = [
    ("relationship", _relationship, "Cannot remove column 'region': it is still used by relationship 'r1' from_column."),
    ("measure", _measure, "Cannot remove column 'region': it is still used by measure 'Total'."),
    ("visual", _visual, "Cannot remove column 'region': it is still used by visual 'Chart' on page 'Overview' field well 'Axis'."),
    ("filter", _filter, "Cannot remove column 'region': it is still used by page 'Overview' page filter column."),
    ("key_column", _key_column, "Cannot remove column 'region': it is still used by model table 'sales' key_column."),
    ("sort_by", _sort_by, "Cannot remove column 'region': it is still used by model table 'sales' column_sort_by sort column."),
    ("query_source", _query_source,
     "Cannot remove column 'region': it is still used by query source 'q1' step 1 (trim_text) column."),
]


@pytest.mark.parametrize("change,text", [pytest.param(c, t, id=i) for i, c, t in REFERENCE_CASES])
def test_refuses_a_column_the_project_still_uses(tmp_path: Path, change: Any, text: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        change(controller._project, sid)
        assert_refused(controller, sid, "region", text)
        # A column nothing names can still be removed from the same project.
        assert remove(controller, sid, "amount") is True
    finally:
        controller._close_project_store()


def test_a_reference_from_two_places_names_the_first_and_counts_the_rest(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _measure(controller._project, sid)
        _key_column(controller._project, sid)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == (
            "Cannot remove column 'region': it is still used by measure 'Total' (and 1 more place).")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ reload of a table with steps


def _count_questions(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[str]:
    asked: list[str] = []

    def question(parent, title, text, *args, **kwargs):
        asked.append(text)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def test_reload_with_steps_declined_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        before = snapshot(controller)
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.No)
        assert controller.reloadLargeTable() is False
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        assert "1 step)" in asked[0]
        assert controller.statusMessage == "Reload canceled."
        assert_unchanged(controller, before)
        assert record(controller)["derived"]["steps"] == [{"op": "remove_column", "column": "region"}]
    finally:
        controller._close_project_store()


def test_reload_with_steps_accepted_clears_them_and_reclaims_after_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert remove(controller, sid, "id") is True
        g1 = raw_name(controller, sid)
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        # Only the steps question was asked: the file did not change, so the columns are compared with the RAW columns.
        assert len(asked) == 1 and "The saved Power Query steps for this table will be cleared" in asked[0]
        assert "2 steps)" in asked[0]
        g2 = ProjectStore.table_name(sid, 2)
        rec = record(controller)
        assert "derived" not in rec and rec["table"] == g2 and rec["headers"] == HEADERS
        assert controller._active_store_candidate.headers == HEADERS
        assert controller.dirty is True
        # Old tables stay until the next save, then every one of them is reclaimed.
        assert tables(controller) == sorted([g1, derived_name(controller, sid, 1), derived_name(controller, sid, 2), g2])
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [g2]
        # A new derive after the reload is named from the new generation.
        assert remove(controller, sid, "region") is True
        assert record(controller)["table"] == f"{g2}_d1"
    finally:
        controller._close_project_store()


def test_reload_without_steps_asks_no_steps_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.Yes)
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert asked == []
        assert record(controller)["generation"] == 2
    finally:
        controller._close_project_store()


def test_reload_of_a_changed_file_compares_with_the_raw_columns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        asked = _count_questions(monkeypatch, QMessageBox.StandardButton.Yes)
        write_csv(tmp_path / "sales.csv", ["id", "region", "amount", "qty", "extra"], [[1, "a", 2, 3, 4]])
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert len(asked) == 2, asked
        assert "The saved Power Query steps for this table will be cleared" in asked[0]
        assert "Added columns: extra" in asked[1]
        assert "Removed columns" not in asked[1], "a column removed by a step is not 'added' again"
        assert "region" not in asked[1].split("Added columns:")[1]
        assert controller._active_store_candidate.headers == ["id", "region", "amount", "qty", "extra"]
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ the project state in memory


def test_cache_key_and_candidates_move_to_the_new_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        old_candidate = controller._active_store_candidate
        key_before = controller._store_key_base()
        assert remove(controller, sid, "region") is True
        d1 = derived_name(controller, sid, 1)
        for mapping in (controller._loaded_candidates, controller._raw_candidates, controller._query_candidates):
            assert mapping[sid] is controller._active_store_candidate
        assert controller._active_store_candidate is not old_candidate
        assert controller._store_key_base() != key_before
        assert controller._store_key_base()[1] == ((sid, d1),)
        assert controller._store_table_model._table_name == d1
        assert controller._store_table_model._headers == ["id", "amount", "qty"]
        assert controller._measure_values == {"Qty Total": "12"}
        assert controller._active_store_candidate.stats is not None
        assert controller._project_store.is_commit_pending is False
    finally:
        controller._close_project_store()


def test_model_types_of_the_kept_columns_are_carried_over(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        old_types = dict(controller._active_store_candidate.model_types)
        assert set(old_types.values()) != {"text"}, "the test needs typed columns"
        assert remove(controller, sid, "region") is True
        new = controller._active_store_candidate
        assert new.model_types == {h: old_types[h] for h in ["id", "amount", "qty"]}
        assert list(controller._project["model"]["tables"][0]["column_types"].items()) == list(new.model_types.items())
        assert new.physical_types == [t for h, t in zip(HEADERS, controller._project_store.call(
            lambda s: [t for _, t in s.columns(raw_name(controller, sid))])) if h != "region"]
    finally:
        controller._close_project_store()


def test_a_store_source_of_another_kind_is_refused(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        controller._project["data_sources"][0]["kind"] = "json"
        assert_refused(controller, sid, "region", "Remove column is available only for large-data tables imported from CSV.")
    finally:
        controller._close_project_store()


def test_a_table_that_is_not_the_open_one_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        monkeypatch.setattr(controller, "_active_store_candidate", None)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == "Open the large-data table first."
        assert controller.removeActiveStoreColumn("region") is False
        assert controller.statusMessage == "Remove column is available only for large-data tables imported from CSV."
        assert controller.canRemoveStoreColumn is False
    finally:
        monkeypatch.undo()
        controller._close_project_store()


def test_a_missing_or_closed_store_is_refused_as_busy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        store = controller._project_store
        monkeypatch.setattr(controller, "_project_store", None)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == BUSY_TEXT
        monkeypatch.undo()
        monkeypatch.setattr(ProjectStore, "closed", property(lambda self: True))
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == BUSY_TEXT
        monkeypatch.undo()
        assert controller._project_store is store
    finally:
        monkeypatch.undo()
        controller._close_project_store()


def test_read_leases_are_ended_before_the_lock_is_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        calls: list[dict[str, Any]] = []
        real = StudioController._cancel_store_requests_for_job

        def spy(self) -> None:
            calls.append({"pending": self._project_store.is_commit_pending, "busy": self._project_store.busy})
            real(self)

        monkeypatch.setattr(StudioController, "_cancel_store_requests_for_job", spy)
        assert remove(controller, sid, "region") is True
        assert calls == [{"pending": False, "busy": False}]
    finally:
        controller._close_project_store()


def test_the_new_step_is_planned_on_the_current_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store import pq_plan

    controller, sid = make_controller(tmp_path)
    try:
        seen: list[tuple[str, list[str], dict[str, Any]]] = []
        real = pq_plan.plan_step

        def spy(table_name, headers, step, **kwargs):
            seen.append((table_name, list(headers), dict(step)))
            return real(table_name, headers, step, **kwargs)

        monkeypatch.setattr(pq_plan, "plan_step", spy)
        assert remove(controller, sid, "region") is True
        assert remove(controller, sid, "id") is True
        assert seen == [
            (raw_name(controller, sid), HEADERS, {"op": "remove_column", "column": "region"}),
            (derived_name(controller, sid, 1), ["id", "amount", "qty"], {"op": "remove_column", "column": "id"}),
        ]
    finally:
        controller._close_project_store()


def test_a_reader_is_asked_to_leave_and_the_job_starts_after_it_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        monkeypatch.setattr(StudioController, "_STORE_COLUMN_WAIT_S", 5.0)
        store = controller._project_store
        asked = threading.Event()
        holding = threading.Event()
        left = threading.Event()
        store.add_cancel_hook(asked.set)

        def reader() -> None:
            with store.read_lease():
                holding.set()
                asked.wait(10)  # leaves only when the command asks readers to stop
            left.set()

        thread = threading.Thread(target=reader)
        thread.start()
        assert holding.wait(10)
        try:
            assert controller.removeStoreColumn(sid, "region") is True
            wait_for_job(controller)
            assert asked.is_set() and left.is_set()
            assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
        finally:
            asked.set()
            thread.join(10)
            store.remove_cancel_hook(asked.set)
    finally:
        controller._close_project_store()


def test_a_visual_is_refreshed_from_the_new_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        set_measure(controller, "Qty Total", "SUM(sales[qty])")
        controller.add_visual("bar", "Bars", 0, 0, 300, 200)
        controller.add_field_to_well("X-axis", "region")
        controller.add_field_to_well("Y-axis", "__dax_measure__:Qty Total")
        controller._report_filter_context_cache.clear()
        before = controller.visualSeries("Bars")
        assert [item["label"] for item in before] == ["R0", "R1", "R2"], before
        assert controller.removeStoreColumn(sid, "region") is False  # the visual uses it
        assert "visual 'Bars'" in controller.statusMessage
        assert remove(controller, sid, "amount") is True
        controller._report_filter_context_cache.clear()
        after = controller.visualSeries("Bars")
        assert after == before
        assert controller._store_key_base()[1] == ((sid, derived_name(controller, sid, 1)),)
    finally:
        controller._close_project_store()
