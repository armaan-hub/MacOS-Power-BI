"""E1c-1 fix 1: a second move of the same column must not undo work done between the two moves, a page switch must not
block undo, the refusal after a save tells the truth, and the guards that earlier tests did not pin.

Every test runs the real StudioController on a real imported CSV store project.
"""

from __future__ import annotations

import gc
import threading
import weakref
from pathlib import Path
from typing import Any

import pytest

from analytics_studio.controller import StudioController
from analytics_studio.store.base import StoreError
from tests.store_undo_support import (
    FIXTURES,
    HEADERS,
    UNDO_NONE,
    derived_name,
    full_state,
    make_controller,
    move,
    no_blocking_dialogs,
    qapp,
    raw_name,
    record,
    reopen,
    remove,
    rename,
    set_measure,
    tables,
    undo,
)

USED_FIXTURES = (FIXTURES, qapp, no_blocking_dialogs)


# ------------------------------------------------------------------ finding 1: work between two moves is never lost


def _change_between(controller: StudioController, change: str) -> None:
    if change == "measure":
        set_measure(controller, "M1", "SUM(sales[amount])")
    elif change == "visual":
        controller.add_visual("card", "A card", 10, 10, 200, 100)
    elif change == "filter":
        assert controller.addPageFilter(controller._project["model"]["tables"][0]["id"], "qty", "1") is True
    elif change == "calculated column":
        controller._project["model"]["tables"][0]["calculated_columns"] = [{"name": "X", "expression": "sales[qty] + 1"}]
    else:
        raise AssertionError(change)


@pytest.mark.parametrize("change", ["measure", "visual", "filter", "calculated column"])
def test_work_done_between_two_moves_of_a_column_survives_the_undo_of_the_second_move(tmp_path: Path, change: str) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        _change_between(controller, change)
        before_second = full_state(controller)
        before_tables = tables(controller)
        steps_before_second = [dict(s) for s in record(controller)["derived"]["steps"]]
        assert move(controller, sid, "amount", "left") is True
        assert len(record(controller)["derived"]["steps"]) == 1, "the second move still replaces the step of the first"
        assert controller.canUndoStoreStep is True
        assert "2 moves in a row" not in controller.undoStoreStepLabel, "work between the moves ends the run"

        assert undo(controller, sid) is True, controller.statusMessage
        assert controller.statusMessage == "Undid the last step: Moved column 'amount' left."
        restored = full_state(controller)
        for key in before_second:
            assert restored[key] == before_second[key], key
        assert [dict(s) for s in record(controller)["derived"]["steps"]] == steps_before_second
        assert tables(controller) == before_tables, "the table of the second move was left behind"
        if change == "measure":
            assert "M1" in {m["name"] for m in controller._project["model"]["measures"]}
        # One level: the first move can no longer be undone once the second move was undone.
        assert controller.canUndoStoreStep is False
        assert undo(controller, sid) is False
        assert controller.statusMessage == UNDO_NONE
        assert full_state(controller) == restored
    finally:
        controller._close_project_store()


def test_work_between_two_moves_survives_save_and_reopen_after_the_undo(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        set_measure(controller, "M1", "SUM(sales[amount])")
        assert move(controller, sid, "amount", "left") is True
        assert undo(controller, sid) is True
        project_path = tmp_path / "p.npa"
        assert controller._save_to(project_path) is True
        names = {m["name"] for m in controller._project["model"]["measures"]}
        assert "M1" in names
        assert controller._active_store_candidate.headers == ["id", "amount", "region", "qty"]
        controller._close_project_store()
        reopened = reopen(project_path)
        try:
            assert reopened._active_store_candidate.headers == ["id", "amount", "region", "qty"]
            assert "M1" in {m["name"] for m in reopened._project["model"]["measures"]}
            assert len(reopened._project["data_sources"][0]["store"]["derived"]["steps"]) == 1
        finally:
            reopened._close_project_store()
    finally:
        controller._close_project_store()


def test_a_plain_run_of_moves_with_nothing_between_still_collapses(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        before = full_state(controller)
        for direction in ("left", "left", "right"):
            assert move(controller, sid, "amount", direction) is True
        assert controller.undoStoreStepLabel == "Undo last step: Moved column 'amount' (3 moves in a row)"
        assert undo(controller, sid) is True
        restored = full_state(controller)
        for key in before:
            assert restored[key] == before[key], key
    finally:
        controller._close_project_store()


def test_a_change_to_the_project_between_moves_blocks_the_collapse_even_when_it_is_changed_back(tmp_path: Path) -> None:
    """A change and its reversal leave the project equal: that run may still collapse (nothing was lost)."""
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        _change_between(controller, "measure")
        controller._project["model"]["measures"].pop()
        assert move(controller, sid, "amount", "left") is True
        assert "2 moves in a row" in controller.undoStoreStepLabel
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 2: a page switch does not block undo


def test_switching_the_page_does_not_block_undo_and_undo_does_not_switch_back(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        controller.add_page()
        pages = controller._project["report"]["pages"]
        assert len(pages) == 2
        controller.setActivePage(0)
        assert remove(controller, sid, "region") is True
        controller.setActivePage(1)
        assert controller._project["report"]["active_page_id"] == pages[1]["id"]
        assert controller.canUndoStoreStep is True
        assert undo(controller, sid) is True, controller.statusMessage
        assert controller._active_page_id == pages[1]["id"]
        assert controller._project["report"]["active_page_id"] == pages[1]["id"], "undo switched the page back"
        assert controller._active_store_candidate.headers == HEADERS
    finally:
        controller._close_project_store()


def test_adding_a_page_after_the_step_still_refuses_undo_and_names_the_pages(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        controller.add_page()
        state = full_state(controller)
        assert undo(controller, sid) is False
        assert "first change: report.pages" in controller.statusMessage, controller.statusMessage
        assert full_state(controller) == state
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 3: the refusal after a save tells the truth


def test_the_refusal_after_a_save_of_the_first_step_says_the_earlier_table_still_exists(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        raw = raw_name(controller, sid)
        assert raw in tables(controller), "the raw table of the first step is kept by the save"
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            "Cannot undo the last step: the project was saved after it. The table before it still exists, "
            "but undo works only until the next save. Importing the table again starts over and clears all steps.")
    finally:
        controller._close_project_store()


def test_the_refusal_after_a_save_of_a_later_step_says_the_earlier_table_can_be_removed(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert rename(controller, sid, "id", "ident") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        assert derived_name(controller, sid, 1) not in tables(controller), "the save removed the table before the last step"
        assert undo(controller, sid) is False
        assert controller.statusMessage == (
            "Cannot undo the last step: the project was saved after it, and a save can remove the table before it. "
            "Importing the table again starts over and clears all steps.")
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 4a: no read lease starts during validate and swap


def _lease_attempt(project_store: Any) -> list[str]:
    """Try to start a read lease from another thread; returns what happened (the exception type name or "granted")."""
    outcome: list[str] = []

    def run() -> None:
        try:
            with project_store.read_lease():
                outcome.append("granted")
        except StoreError as exc:
            outcome.append(type(exc).__name__)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()
    return outcome


def test_no_new_read_lease_can_start_while_undo_validates_and_swaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.session import ProjectStore

    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        seen: dict[str, Any] = {}
        real_validate = ProjectStore.validate_table
        real_replace = controller._store_table_model.replace_data

        def validate(self: Any, *args: Any, **kwargs: Any) -> None:
            seen["validate_pending"] = self.is_commit_pending
            seen["validate_lease"] = _lease_attempt(self)
            return real_validate(self, *args, **kwargs)

        def replace(*args: Any, **kwargs: Any) -> Any:
            seen.setdefault("swap_pending", controller._project_store.is_commit_pending)
            seen.setdefault("swap_lease", _lease_attempt(controller._project_store))
            return real_replace(*args, **kwargs)

        monkeypatch.setattr(ProjectStore, "validate_table", validate)
        monkeypatch.setattr(controller._store_table_model, "replace_data", replace)
        assert undo(controller, sid) is True, controller.statusMessage
        assert seen["validate_pending"] is True and seen["swap_pending"] is True
        assert seen["validate_lease"] == ["StoreBusyError"], seen
        assert seen["swap_lease"] == ["StoreBusyError"], seen
        assert controller._project_store.is_commit_pending is False
        assert _lease_attempt(controller._project_store) == ["granted"], "readers may run again after the undo"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 4b: a save lets go of the held objects


def test_a_save_releases_the_held_project_and_candidate_of_the_record(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        held = controller._store_undo[sid]
        before = weakref.ref(held.before_candidate)
        assert held.before_project is not None and held.after_project is not None
        assert controller._save_to(tmp_path / "p.npa") is True
        for name in ("before_project", "before_candidate", "after_project", "after_candidate", "grid_view"):
            assert getattr(held, name) is None, name
        assert held.tables_to_drop == []
        del held
        assert rename(controller, sid, "id", "ident") is True  # a new step: the old record is replaced
        gc.collect()
        assert before() is None, "the candidate of the step before the save is still held"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 4c: the state signal after an undo


def test_state_changed_fires_after_a_successful_undo_and_not_after_a_refused_one(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        fired: list[int] = []
        controller.stateChanged.connect(lambda: fired.append(1))
        assert undo(controller, sid) is True
        assert len(fired) >= 1, "no stateChanged after a successful undo"
        count = len(fired)
        assert undo(controller, sid) is False  # nothing to undo any more
        assert len(fired) == count, "a refused undo changed nothing and must not announce a change"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 4d: no collapse into a record from before a save


def test_a_move_after_a_save_starts_its_own_record_and_undo_goes_back_to_the_saved_table(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        assert controller._save_to(tmp_path / "p.npa") is True
        saved_state = full_state(controller)
        saved_tables = tables(controller)
        assert move(controller, sid, "amount", "left") is True
        assert controller.undoStoreStepLabel == "Undo last step: Moved column 'amount' left", controller.undoStoreStepLabel
        assert undo(controller, sid) is True, controller.statusMessage
        restored = full_state(controller)
        for key in saved_state:
            assert restored[key] == saved_state[key], key
        assert tables(controller) == saved_tables
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("stale", ["saved", "saves"])
def test_a_record_that_is_marked_saved_or_has_an_old_save_count_never_takes_a_collapsed_move(tmp_path: Path, stale: str) -> None:
    """Each guard alone: the record is made stale by hand (the real save sets both), a second move must not join it."""
    controller, sid = make_controller(tmp_path)
    try:
        assert move(controller, sid, "amount", "left") is True
        held = controller._store_undo[sid]
        if stale == "saved":
            held.saved = True
        else:
            held.saves -= 1
        assert move(controller, sid, "amount", "left") is True
        fresh = controller._store_undo[sid]
        assert fresh is not held and fresh.run_length == 1
        assert fresh.step_text == "Moved column 'amount' left"
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ finding 4e: the drop waits for readers that started during the refresh


def test_the_undone_table_is_dropped_even_when_a_reader_started_during_the_refresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.session import ProjectStore

    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        project_store = controller._project_store
        go = threading.Event()
        started = threading.Event()
        done = threading.Event()
        real_refresh = controller._refresh_report
        real_wait = ProjectStore.wait_for_readers
        state = {"armed": False}

        def reader() -> None:
            with project_store.read_lease():
                started.set()
                go.wait(20)
            done.set()

        def refresh(*args: Any, **kwargs: Any) -> Any:
            result = real_refresh(*args, **kwargs)
            if not state["armed"]:
                state["armed"] = True
                threading.Thread(target=reader, daemon=True).start()
                assert started.wait(10)
            return result

        def wait_for_readers(self: Any, *args: Any, **kwargs: Any) -> bool:
            if state["armed"]:
                go.set()  # the reader ends when the undo asks it to (waits for it)
            return real_wait(self, *args, **kwargs)

        monkeypatch.setattr(controller, "_refresh_report", refresh)
        monkeypatch.setattr(ProjectStore, "wait_for_readers", wait_for_readers)
        assert undo(controller, sid) is True, controller.statusMessage
        assert done.wait(10)
        assert tables(controller) == [raw_name(controller, sid)], "the undone table was left behind"
        assert controller.statusMessage == "Undid the last step: Removed column 'region'."
    finally:
        go.set()
        controller._close_project_store()


# ------------------------------------------------------------------ finding 5: a failed drop is said in the status text


def test_a_failed_drop_after_the_undo_is_named_in_the_status_and_the_undo_stays_successful(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from analytics_studio.store.duck_store import DuckStore

    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        monkeypatch.setattr(DuckStore, "drop_table", lambda self, name: (_ for _ in ()).throw(StoreError("drop refused")))
        assert undo(controller, sid) is True
        assert controller.statusMessage == (
            "Undid the last step: Removed column 'region'. (a leftover table will be removed at the next save)")
        assert controller._active_store_candidate.headers == HEADERS
        monkeypatch.undo()
        assert controller._save_to(tmp_path / "p.npa") is True
        assert tables(controller) == [raw_name(controller, sid)]
    finally:
        controller._close_project_store()


def test_a_clean_undo_has_no_leftover_note(tmp_path: Path) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert remove(controller, sid, "region") is True
        assert undo(controller, sid) is True
        assert controller.statusMessage == "Undid the last step: Removed column 'region'."
    finally:
        controller._close_project_store()
