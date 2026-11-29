"""A store job whose start fails with any error (not only StoreError) must leave no dialog and no job behind.

The failing start here is a RuntimeError, as when the thread pool cannot take the job. The error must still
reach the caller. The application-modal progress dialog must be closed, no job reference may stay (which
would make every later command answer "already running"), the commit flag must be clear, and the same command
must work when the start works again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QProgressDialog

from analytics_studio.controller import StudioController
from analytics_studio.store.jobs import StoreJob
from tests.store_column_step_support import make_controller, wait_for_job, write_csv
from tests.test_controller_store_progress_dialog_cleanup import (
    _assert_dialog_object_released,
    _assert_no_dialog_left,
    _show_last_dialog,
    made,
    qapp,
)

USED_FIXTURES = (made, qapp)
START_FAILURE = "pool could not start the job"


def _failing_start(monkeypatch: pytest.MonkeyPatch, made_dialogs: list[QProgressDialog]) -> None:
    def start(self: StoreJob, pool: Any) -> None:
        _show_last_dialog(made_dialogs)  # the dialog is on screen and modal when the start fails
        raise RuntimeError(START_FAILURE)

    monkeypatch.setattr(StoreJob, "start", start)


def _assert_nothing_left(controller: StudioController, qapp_: QApplication) -> None:
    assert controller._large_import_job is None
    assert controller._large_import_dialog is None
    assert controller._large_import_binder is None
    assert controller._large_import_project_store is None
    _assert_no_dialog_left(qapp_)
    _assert_dialog_object_released(qapp_)


def test_any_error_at_the_start_of_a_first_import_leaves_nothing_and_a_retry_works(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    csv_file = write_csv(tmp_path / "first.csv")
    controller = StudioController()
    spec = {"path": str(csv_file), "kind": "csv", "options": {}}
    try:
        with monkeypatch.context() as patch:
            _failing_start(patch, made)
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller._import_large(csv_file, spec)
        _assert_nothing_left(controller, qapp)
        assert controller._large_import_created_store is False
        assert controller._import_large(csv_file, spec) is True
        wait_for_job(controller)
        assert controller._large_import_job is None
    finally:
        controller._close_project_store()


def test_any_error_at_the_start_of_a_reload_leaves_nothing_and_a_retry_works(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    controller, _sid = make_controller(tmp_path)
    try:
        with monkeypatch.context() as patch:
            _failing_start(patch, made)
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller.reloadLargeTable()
        _assert_nothing_left(controller, qapp)
        assert controller._large_import_is_reload is False
        assert controller.reloadLargeTable() is True
        wait_for_job(controller)
        assert controller._large_import_job is None
    finally:
        controller._close_project_store()


def test_any_error_at_the_start_of_a_column_step_leaves_nothing_and_a_retry_works(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        with monkeypatch.context() as patch:
            _failing_start(patch, made)
            with pytest.raises(RuntimeError, match=START_FAILURE):
                controller.removeStoreColumn(sid, "region")
        _assert_nothing_left(controller, qapp)
        assert controller._store_column_ctx is None
        assert controller._project_store.is_commit_pending is False
        assert controller.removeStoreColumn(sid, "region") is True
        wait_for_job(controller)
        assert "region" not in controller._active_store_candidate.headers
    finally:
        controller._close_project_store()
