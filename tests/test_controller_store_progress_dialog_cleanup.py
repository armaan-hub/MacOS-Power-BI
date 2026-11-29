"""A store job that cannot start must not leave its application-modal progress dialog open.

The dialog blocks every click in the app while it is open. Each test forces the start of the job to fail in a
real controller command and checks that no progress dialog is left visible, that no window is modal, and that
the status text the user reads is the one the failure gives.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest
import shiboken6
from PySide6 import QtWidgets
from PySide6.QtCore import QEvent
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QProgressDialog

from analytics_studio.controller import StudioController
from analytics_studio.store.base import StoreError
from analytics_studio.store.jobs import StoreJob
from analytics_studio.store.session import ProjectStore
from tests.store_column_step_support import (
    FIXTURES,
    make_controller,
    wait_for_job,
    write_csv,
)

qapp, no_blocking_dialogs = FIXTURES

START_FAILURE = "ThreadPool rejected"


def _progress_dialogs() -> list[QProgressDialog]:
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, QProgressDialog)]


@pytest.fixture
def made(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[QProgressDialog]]:
    """Start from a clean window state, so only a dialog made by the test itself can fail it.

    The controller drops its own reference to a dialog whose job never started, and Python may or may not free the
    object at once (it sits in reference cycles with the job). The test keeps every dialog the controller makes
    alive, so the outcome does not depend on when the garbage collector runs.
    """
    made: list[QProgressDialog] = []

    class KeptProgressDialog(QProgressDialog):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(QtWidgets, "QProgressDialog", KeptProgressDialog)
    for widget in _progress_dialogs():
        widget.close()
        widget.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    yield made
    for dialog in made:  # a dialog a broken fix left open must not break the tests after this one
        if shiboken6.isValid(dialog):
            dialog.close()
            dialog.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _settle(qapp: QApplication) -> None:
    """Let the zero-delay timer of a progress dialog fire, as it does in the running app."""
    for _ in range(3):
        qapp.processEvents()


def _assert_no_dialog_left(qapp: QApplication) -> None:
    _settle(qapp)
    visible = [w for w in _progress_dialogs() if w.isVisible()]
    assert visible == [], f"a progress dialog is still open: {[w.windowTitle() for w in visible]}"
    assert QGuiApplication.modalWindow() is None, "a modal window is still open"


def _assert_dialog_object_released(qapp: QApplication) -> None:
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert _progress_dialogs() == [], "the closed progress dialog was not released"


def _show_last_dialog(made: list[QProgressDialog]) -> None:
    made[-1].show()
    assert made[-1].isVisible() and QGuiApplication.modalWindow() == made[-1].windowHandle()


def _failing_start(monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]) -> None:
    """Make the start of every store job fail, with the progress dialog already on screen and modal.

    A dialog that is only constructed shows nothing in isolation; the user sees it once the app shows it, and the
    open modal dialog then blocks every click. The test puts the dialog in that state before the start fails.
    """

    def start(self: StoreJob, pool: Any) -> None:
        _show_last_dialog(made)
        raise StoreError(START_FAILURE)

    monkeypatch.setattr(StoreJob, "start", start)


def _quiet_refresh(controller: StudioController) -> None:
    assert controller._large_import_job is None
    assert controller._large_import_dialog is None
    assert controller._large_import_binder is None


def test_a_failed_start_of_a_first_import_leaves_no_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    made: list[QProgressDialog],
) -> None:
    csv_file = write_csv(tmp_path / "first.csv")
    controller = StudioController()
    _failing_start(monkeypatch, made)
    try:
        assert controller._import_large(csv_file, {"path": str(csv_file), "kind": "csv", "options": {}}) is False
        assert controller.statusMessage == START_FAILURE
        _quiet_refresh(controller)
        _assert_no_dialog_left(qapp)
        _assert_dialog_object_released(qapp)
    finally:
        controller._close_project_store()


def test_a_failed_start_of_a_reload_leaves_no_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    controller, _sid = make_controller(tmp_path)
    try:
        _failing_start(monkeypatch, made)
        assert controller.reloadLargeTable() is False
        assert controller.statusMessage == START_FAILURE
        _quiet_refresh(controller)
        _assert_no_dialog_left(qapp)
        _assert_dialog_object_released(qapp)
    finally:
        controller._close_project_store()


def test_a_failed_start_of_a_column_step_leaves_no_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        _failing_start(monkeypatch, made)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == START_FAILURE
        _quiet_refresh(controller)
        assert controller._project_store.is_commit_pending is False
        _assert_no_dialog_left(qapp)
        _assert_dialog_object_released(qapp)
    finally:
        controller._close_project_store()


def test_a_column_step_that_finds_the_store_busy_leaves_no_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made: list[QProgressDialog]
) -> None:
    controller, sid = make_controller(tmp_path)
    try:

        def busy(self: ProjectStore, timeout: float) -> bool:
            _show_last_dialog(made)
            return False

        monkeypatch.setattr(ProjectStore, "wait_for_readers", busy)
        assert controller.removeStoreColumn(sid, "region") is False
        assert controller.statusMessage == "The large-data store is busy. Try again in a moment."
        _quiet_refresh(controller)
        assert controller._project_store.is_commit_pending is False
        _assert_no_dialog_left(qapp)
        _assert_dialog_object_released(qapp)
    finally:
        controller._close_project_store()


def test_a_normal_job_still_runs_and_ends_with_no_dialog(
    qapp: QApplication, tmp_path: Path, made: list[QProgressDialog]
) -> None:
    controller, sid = make_controller(tmp_path)
    try:
        assert controller.removeStoreColumn(sid, "region") is True
        wait_for_job(controller)
        assert "region" not in controller._active_store_candidate.headers
        _assert_no_dialog_left(qapp)
    finally:
        controller._close_project_store()
