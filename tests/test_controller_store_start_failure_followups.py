"""Follow-ups of the store-job start failure cleanup (Team-Thinker TASK 43).

A store job whose start fails with an error that is re-raised (a RuntimeError, KeyboardInterrupt or SystemExit)
must, in each of the three places that start one (the first large import, Reload and a column or row command):

* ask the measure cards and visuals that were forgotten for the job to calculate again (the refresh flag is
  cleared and the card shows the same value as before),
* release the job and the modal dialog even when the failure happens before the job starts (the read leases
  being cancelled), so a retry works instead of answering "already running",
* close the empty store a failed first import created.

A progress dialog whose C++ object is already deleted must not make the cleanup raise a second error.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication, QProgressDialog

from analytics_studio.controller import StudioController
from analytics_studio.store.jobs import StoreJob
from tests.store_column_step_support import make_controller, set_measure, wait_for_job, write_csv
from tests.test_controller_store_progress_dialog_cleanup import (
    _assert_dialog_object_released,
    _assert_no_dialog_left,
    made,
    qapp,
)

USED_FIXTURES = (made, qapp)
PLACES = ("import", "reload", "step")
START_FAILURE = "pool could not start the job"
CANCEL_FAILURE = "the read leases could not be cancelled"


def _spec(csv_file: Path) -> dict[str, Any]:
    return {"path": str(csv_file), "kind": "csv", "options": {}}


def _start(controller: StudioController, place: str, csv_file: Path, sid: str) -> Any:
    """Run the command of one of the three places; the return value is what the command answers."""
    if place == "import":
        return controller._import_large(csv_file, _spec(csv_file))
    if place == "reload":
        return controller.reloadLargeTable()
    return controller.removeStoreColumn(sid, "region")


def _controller_for(place: str, tmp_path: Path, async_cards: bool = False) -> tuple[StudioController, Path, str]:
    """A controller ready to run the command of ``place``: an open table for reload and the step, an open but empty
    store (with the request manager the cards use) for the import."""
    if place == "import":
        csv_file = write_csv(tmp_path / "first.csv")
        appdata = tmp_path / "appdata"
        appdata.mkdir(exist_ok=True)
        controller = StudioController()
        controller._store_async = async_cards
        controller._effective_app_data_dir = lambda: str(appdata)  # type: ignore[method-assign]
        return controller, csv_file, ""
    controller, sid = make_controller(tmp_path)
    controller._store_async = async_cards
    return controller, tmp_path / "sales.csv", sid


def _assert_released(controller: StudioController, qapp_: QApplication) -> None:
    assert controller._large_import_job is None
    assert controller._large_import_dialog is None
    assert controller._large_import_binder is None
    assert controller._large_import_project_store is None
    assert controller._project_store is None or controller._project_store.is_commit_pending is False
    _assert_no_dialog_left(qapp_)
    _assert_dialog_object_released(qapp_)


def _wait_for_card(controller: StudioController, name: str, expected: str, timeout: float = 20.0) -> str | None:
    end = time.monotonic() + timeout
    value = controller._measure_values.get(name)
    while time.monotonic() < end:
        QApplication.instance().processEvents()
        value = controller._measure_values.get(name)
        if value == expected:
            return value
        time.sleep(0.01)
    return value


def _failing_start(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    def start(self: StoreJob, pool: Any) -> None:
        raise error

    monkeypatch.setattr(StoreJob, "start", start)


# ------------------------------------------------------------------ 1. the cards come back


@pytest.mark.parametrize("place", ("reload", "step"))
def test_the_measure_cards_calculate_again_after_a_runtime_error_from_start(
    place: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    controller, csv_file, sid = _controller_for(place, tmp_path, async_cards=True)
    try:
        set_measure(controller, "Rows", "COUNTROWS(sales)")
        assert _wait_for_card(controller, "Rows", "7") == "7", "the card never showed the table before the failure"
        with monkeypatch.context() as patch:
            _failing_start(patch, RuntimeError(START_FAILURE))
            with pytest.raises(RuntimeError, match=START_FAILURE):
                _start(controller, place, csv_file, sid)
        _assert_released(controller, qapp)
        assert controller._store_refresh_after_job is False, "the cards were forgotten for a job that never started"
        assert _wait_for_card(controller, "Rows", "7") == "7", (
            f"the card did not calculate again: {controller._measure_values}")
        assert controller._store_state, "no card request was made again"
        statuses = {status for (key, status, _payload) in controller._store_state.values()}
        assert statuses == {"done"}, statuses
    finally:
        controller._store_async = False
        controller._close_project_store()


def test_the_refresh_flag_is_cleared_after_a_runtime_error_from_start_of_a_first_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    """A store that is open (no table yet) with its request manager: the import forgets the requests, the failed
    start must ask again, or the flag stays True until some later job ends."""
    controller, csv_file, _sid = _controller_for("import", tmp_path, async_cards=True)
    try:
        controller._ensure_project_store()
        assert controller._ensure_store_requests() is not None
        with monkeypatch.context() as patch:
            _failing_start(patch, RuntimeError(START_FAILURE))
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller._import_large(csv_file, _spec(csv_file))
        assert controller._store_refresh_after_job is False
        _assert_released(controller, qapp)
    finally:
        controller._store_async = False
        controller._close_project_store()


# ------------------------------------------------------------------ 2. a failure before the job starts


@pytest.mark.parametrize("place", PLACES)
def test_a_runtime_error_from_cancelling_the_read_leases_releases_the_job_and_a_retry_works(
    place: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    controller, csv_file, sid = _controller_for(place, tmp_path)
    try:
        def broken(self: StudioController) -> None:
            raise RuntimeError(CANCEL_FAILURE)

        with monkeypatch.context() as patch:
            patch.setattr(StudioController, "_cancel_store_requests_for_job", broken)
            with pytest.raises(RuntimeError, match=CANCEL_FAILURE):
                _start(controller, place, csv_file, sid)
        _assert_released(controller, qapp)
        assert controller._large_import_is_reload is False
        assert controller._store_column_ctx is None
        # No later command answers "already running": the same command works now.
        assert _start(controller, place, csv_file, sid) is True, controller.statusMessage
        wait_for_job(controller)
        assert controller._large_import_job is None
        if place == "import":
            assert controller._active_store_candidate is not None
            assert controller._active_store_candidate.headers == ["id", "region", "amount", "qty"]
        elif place == "step":
            assert "region" not in controller._active_store_candidate.headers
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 3. KeyboardInterrupt and SystemExit


@pytest.mark.parametrize("error", (KeyboardInterrupt(), SystemExit(3)), ids=("KeyboardInterrupt", "SystemExit"))
@pytest.mark.parametrize("place", PLACES)
def test_keyboard_interrupt_and_system_exit_from_start_re_raise_and_clean_up(
    place: str, error: BaseException, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    made: list[QProgressDialog], qapp: QApplication,
) -> None:
    controller, csv_file, sid = _controller_for(place, tmp_path)
    try:
        with monkeypatch.context() as patch:
            _failing_start(patch, error)
            with pytest.raises(type(error)):
                _start(controller, place, csv_file, sid)
        _assert_released(controller, qapp)
        assert controller._store_column_ctx is None
        assert controller._large_import_is_reload is False
        assert _start(controller, place, csv_file, sid) is True, controller.statusMessage
        wait_for_job(controller)
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 4. the empty store of a failed first import


@pytest.mark.parametrize("failure", ("start", "cancel", "store_error"))
def test_a_failed_first_import_closes_the_empty_store_it_created(
    failure: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    controller, csv_file, _sid = _controller_for("import", tmp_path)
    try:
        assert controller._project_store is None
        with monkeypatch.context() as patch:
            if failure == "start":
                _failing_start(patch, RuntimeError(START_FAILURE))
            elif failure == "store_error":
                from analytics_studio.store.base import StoreError

                _failing_start(patch, StoreError(START_FAILURE))
            else:
                def broken(self: StudioController) -> None:
                    raise RuntimeError(START_FAILURE)

                patch.setattr(StudioController, "_cancel_store_requests_for_job", broken)
            if failure == "store_error":
                assert controller._import_large(csv_file, _spec(csv_file)) is False
                assert controller.statusMessage == START_FAILURE
            else:
                with pytest.raises(RuntimeError, match=START_FAILURE):
                    controller._import_large(csv_file, _spec(csv_file))
        assert controller._project_store is None, "the empty store the failed import created is still open"
        assert controller._large_import_created_store is False
        assert controller._import_large(csv_file, _spec(csv_file)) is True
        wait_for_job(controller)
        assert controller._active_store_candidate is not None
    finally:
        controller._close_project_store()


def test_a_store_that_was_already_open_is_not_closed_by_a_failed_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    controller, csv_file, _sid = _controller_for("import", tmp_path)
    try:
        opened = controller._ensure_project_store()
        with monkeypatch.context() as patch:
            _failing_start(patch, RuntimeError(START_FAILURE))
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller._import_large(csv_file, _spec(csv_file))
        assert controller._project_store is opened and not opened.closed
    finally:
        controller._close_project_store()


# ------------------------------------------------------------------ 5. a dialog that is already deleted


def test_discarding_a_dialog_whose_cpp_object_is_deleted_does_not_raise(qapp: QApplication) -> None:
    dialog = QProgressDialog("x", "Cancel", 0, 0)
    shiboken6.delete(dialog)
    assert not shiboken6.isValid(dialog)
    raised: Exception | None = None
    try:
        StudioController._discard_progress_dialog(dialog)
    except RuntimeError as exc:
        raised = exc
    assert raised is None, f"discarding a deleted dialog raised {raised!r}"
    StudioController._discard_progress_dialog(None)


def test_the_original_error_reaches_the_caller_when_the_dialog_is_already_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog], qapp: QApplication
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        def start(self: StoreJob, pool: Any) -> None:
            for dialog in made:
                if shiboken6.isValid(dialog):
                    shiboken6.delete(dialog)
            raise RuntimeError(START_FAILURE)

        with monkeypatch.context() as patch:
            patch.setattr(StoreJob, "start", start)
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller.removeStoreColumn(sid, "region")
        assert controller._large_import_job is None and controller._large_import_dialog is None
        assert controller.removeStoreColumn(sid, "region") is True
        wait_for_job(controller)
    finally:
        controller._close_project_store()
