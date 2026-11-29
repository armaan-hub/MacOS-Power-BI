"""E1c-1: the failure paths of "Undo last step". A failure at any point leaves the state just after the step (project,
candidate, grid, measures, tables) untouched, leaves no extra table, clears commit_pending, and a retry works.

Every test runs the real StudioController on a real imported CSV store project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store.base import StoreError
from analytics_studio.store.session import ProjectStore
from tests.store_undo_support import (
    FIXTURES,
    GRID_ROWS,
    HEADERS,
    ROWS,
    derived_name,
    expected_cells,
    full_state,
    keep_columns,
    keep_top,
    make_controller,
    no_blocking_dialogs,
    qapp,
    raw_name,
    remove,
    rename,
    set_measure,
    table_rows,
    tables,
    undo,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


def _corrupt_table(controller: StudioController, table: str) -> None:
    """Make ``table`` lose its first row in the real store (it keeps its columns): the row count no longer matches the record."""
    store = controller._project_store
    headers = list(controller._project["data_sources"][0]["store"].get("derived", {}).get("raw_headers") or HEADERS)
    store.call(lambda s: s.create_table_as_select(
        "scratch_copy",
        f'SELECT * EXCLUDE (__rn), (row_number() OVER (ORDER BY __rn) - 1)::BIGINT AS __rn FROM "{table}" '
        "WHERE __rn > 0 ORDER BY __rn",
        expected_headers=headers))
    store.call(lambda s: s.drop_table(table))
    store.call(lambda s: s.create_table_as_select(table, 'SELECT * FROM "scratch_copy" ORDER BY __rn', expected_headers=headers))
    store.call(lambda s: s.drop_table("scratch_copy"))


def _assert_retry_works(controller: StudioController, sid: str, before_step: dict[str, Any]) -> None:
    assert controller.canUndoStoreStep is True, "the record must survive a failed undo"
    assert controller._project_store.is_commit_pending is False, "commit_pending was left set"
    assert undo(controller, sid) is True, controller.statusMessage
    after = full_state(controller)
    for key in before_step:
        assert after[key] == before_step[key], key


def test_the_previous_table_is_validated_before_the_swap_and_a_bad_one_changes_nothing(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        grid = controller._store_table_model
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.nextPage()
        before_step = full_state(controller)
        assert remove(controller, sid, "region") is True
        after_step = full_state(controller)
        names_before = tables(controller)
        raw = raw_name(controller, sid)
        _corrupt_table(controller, raw)
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            f"Could not undo the last step: Row count differs for table '{raw}': expected 2000, found 1999.")
        assert tables(controller) == names_before, "a table was dropped or left behind"
        assert full_state(controller) == after_step
        assert controller.canUndoStoreStep is True and controller._project_store.is_commit_pending is False
        assert controller._active_store_candidate.headers == ["id", "amount", "qty"]
        assert before_step["project"] != after_step["project"]
    finally:
        controller._close_project_store()


def test_a_missing_column_in_the_previous_table_is_refused_the_same_way(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        after_step = full_state(controller)
        real = ProjectStore.validate_table

        def failing(self: ProjectStore, table: str, headers: Any, physical_types: Any, row_count: int) -> None:
            if table == raw_name(controller, sid):
                raise StoreError(f"Columns differ for table '{table}': expected 4 columns, found 3 columns.")
            real(self, table, headers, physical_types, row_count)

        monkeypatch.setattr(ProjectStore, "validate_table", failing)
        assert undo(controller, sid) is False
        assert controller.statusMessage.startswith("Could not undo the last step: Columns differ for table ")
        assert full_state(controller) == after_step
        monkeypatch.setattr(ProjectStore, "validate_table", real)
        assert undo(controller, sid) is True
    finally:
        controller._close_project_store()


SWAP_FAILURES = ["model_view_fails", "report_fails", "grid_refuses", "publish_fails"]


@pytest.mark.parametrize("failure", SWAP_FAILURES)
def test_a_failure_in_the_swap_leaves_the_state_after_the_step_and_no_orphan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    controller, sid = make_controller(tmp_path, rows=GRID_ROWS)
    try:
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        before_step = full_state(controller)
        assert keep_columns(controller, sid, ["id", "qty"]) is True
        grid = controller._store_table_model
        grid.setColumnFilter("qty", "greater_than", "0")
        grid.nextPage()
        after_step = full_state(controller)
        names_before = tables(controller)
        calls = {"n": 0}

        def once(real: Any, message: str) -> Any:
            def failing(*args: Any, **kwargs: Any) -> Any:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError(message)
                return real(*args, **kwargs)
            return failing

        if failure == "model_view_fails":
            monkeypatch.setattr(controller, "_refresh_model_view", once(controller._refresh_model_view, "the model view broke"))
        elif failure == "report_fails":
            monkeypatch.setattr(controller, "_refresh_report", once(controller._refresh_report, "the report broke"))
        elif failure == "publish_fails":
            monkeypatch.setattr(controller, "_compose_source_warning", once(controller._compose_source_warning, "no warning"))
        else:
            real_replace = grid.replace_data

            def refusing(*args: Any, **kwargs: Any) -> bool:
                calls["n"] += 1
                if calls["n"] == 1:
                    return False
                return real_replace(*args, **kwargs)

            monkeypatch.setattr(grid, "replace_data", refusing)
        assert undo(controller, sid) is False
        assert calls["n"] >= 1, "the failure was injected"
        assert controller.statusMessage == "Could not undo the last step. The table was not changed."
        assert tables(controller) == names_before, "an orphan table or a drop"
        assert full_state(controller) == after_step
        monkeypatch.undo()
        _assert_retry_works(controller, sid, before_step)
        assert tables(controller) == [raw_name(controller, sid)]
    finally:
        controller._close_project_store()


def test_a_table_that_cannot_be_dropped_after_the_undo_does_not_fail_it_and_the_save_reclaims_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from analytics_studio.store.duck_store import DuckStore

    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        real = DuckStore.drop_table
        monkeypatch.setattr(DuckStore, "drop_table", lambda self, name: (_ for _ in ()).throw(StoreError("drop refused")))
        assert undo(controller, sid) is True
        monkeypatch.setattr(DuckStore, "drop_table", real)
        assert controller._active_store_candidate.headers == HEADERS
        assert tables(controller) == sorted([raw_name(controller, sid), derived_name(controller, sid, 1)]), "the leftover table"
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [raw_name(controller, sid)], "the save reclaims what undo could not drop"
    finally:
        controller._close_project_store()


def test_undo_never_drops_a_table_the_restored_project_names(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert rename(controller, sid, "id", "ident") is True
        record_before = controller._store_undo[sid]
        # The record says the undone step made d2; claim d1 too: it is the table the restored project names.
        record_before.tables_to_drop.append(derived_name(controller, sid, 1))
        assert undo(controller, sid) is True
        assert derived_name(controller, sid, 1) in tables(controller), "a table the project names was dropped"
        assert derived_name(controller, sid, 2) not in tables(controller)
        assert table_rows(controller) == expected_cells(HEADERS, ROWS, ["id", "amount", "qty"])
    finally:
        controller._close_project_store()


def test_a_read_that_does_not_end_makes_undo_refuse_busy_and_commit_pending_is_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        after_step = full_state(controller)
        monkeypatch.setattr(StudioController, "_STORE_COLUMN_WAIT_S", 0.2)
        with controller._project_store.read_lease():  # a reader the cancel does not end
            assert undo(controller, sid) is False
            assert controller.statusMessage == "The large-data store is busy. Try again in a moment."
        assert controller._project_store.is_commit_pending is False
        assert full_state(controller) == after_step
        assert undo(controller, sid) is True
    finally:
        controller._close_project_store()


def test_undo_cancels_a_running_card_request_before_it_swaps(tmp_path: Path) -> None:
    """With the asynchronous store requests on (the app's mode), the measure cards are asked again on the restored table."""
    controller, sid = make_controller(tmp_path)
    try:
        controller._store_async = True
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        assert keep_top(controller, sid, 3) is True
        assert undo(controller, sid) is True
        deadline_ok = False
        from PySide6.QtWidgets import QApplication
        import time

        end = time.monotonic() + 20
        while time.monotonic() < end:
            QApplication.instance().processEvents()
            if controller._measure_values.get("Rows") == "7":
                deadline_ok = True
                break
            time.sleep(0.01)
        assert deadline_ok, f"the card did not show the restored table: {controller._measure_values}"
        assert controller._project_store.is_commit_pending is False
    finally:
        controller._store_async = False
        controller._close_project_store()


def test_a_canceled_or_failed_step_does_not_disturb_the_record_of_the_step_before(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert keep_top(controller, sid, 4) is True
        record_object = controller._store_undo[sid]
        assert remove(controller, sid, "nope") is False  # refused: the column does not exist
        assert controller._store_undo[sid] is record_object and controller.canUndoStoreStep is True
        assert undo(controller, sid) is True
        assert controller._active_store_candidate.row_count == 7
    finally:
        controller._close_project_store()
