"""Leave the test process without Qt's interpreter-shutdown teardown.

After a long run, PySide destroys the QApplication while QML items from the UI tests are still alive; one of them
re-lays out its text against an input method that is already gone and the process segfaults at exit, which makes
macOS show a "Python quit unexpectedly" window and turns a green run into a non-zero exit code.  The tests have
already finished and reported by then, so exit directly with pytest's own status.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile

import pytest
from PySide6 import QtCore  # noqa: F401  (imported first so PySide's own exit cleanup is registered before ours and runs after it)

# A bare StudioController() reaps stale project stores in the real application-data folder.  Switch that off for the
# whole test session (set at import so every worker of a parallel run has it too).  Tests that want the reaping pass
# app_data_dir or remove the variable with monkeypatch.delenv.
os.environ["ANALYTICS_STUDIO_NO_REAP"] = "1"
# The user's saved settings (recent sources) are never written by a test, nor by an app a test starts.  This file is
# for module and class fixtures; each test gets a store of its own from _own_settings_store.
_settings_dir = tempfile.mkdtemp(prefix="as-test-settings-")
os.environ["ANALYTICS_STUDIO_SETTINGS_FILE"] = os.path.join(_settings_dir, "settings.ini")

_status: dict[str, int | None] = {"code": None}


@pytest.fixture(autouse=True)
def _close_modal_windows_left_open():
    """Close application-modal windows a test left open, so the next test in the same worker starts clean.

    While an application-modal window is shown, Qt drops every mouse event sent to any other window. Many Power Query
    tests open the operation dialog (application modal) and never close it; a later test that clicks in its own window
    (for example the KPI cross-filter click) then sees no reaction. This runs after each test's own fixtures.
    """
    yield
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    app = QCoreApplication.instance()
    # A bare QCoreApplication (some model tests use one) has no widgets and no modal stack; QApplication.activeModalWidget()
    # then segfaults, so only ask the widget API when a real QApplication exists.
    if not isinstance(app, QGuiApplication):
        return
    # hide(), never close(): close() runs closeEvent, and an edited Advanced Editor then opens its "Discard changes?"
    # box, which blocks this teardown for ever. hide() runs no close handler and drops the window from the modal stack.
    for _ in range(10):
        app.processEvents()
        modal = (QApplication.activeModalWidget() if isinstance(app, QApplication) else None) or QGuiApplication.modalWindow()
        if modal is None:
            break
        modal.hide()


@pytest.fixture(autouse=True, scope="class")
def _restore_app_font():
    """Restore QGuiApplication's font after any test class that mutates it (e.g. ImportLifecycleTests)."""
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QFont, QGuiApplication

    app = QCoreApplication.instance()
    saved_font = QFont(app.font()) if isinstance(app, QGuiApplication) else None
    yield
    app = QCoreApplication.instance()
    if saved_font is not None and isinstance(app, QGuiApplication) and app.font() != saved_font:
        app.setFont(saved_font)


@pytest.fixture(autouse=True)
def _app_data_in_test_tmp(tmp_path, monkeypatch):
    """Keep a bare StudioController's stores (store-tmp/<uuid>) inside this test's tmp_path.

    Without this, a controller with no app_data_dir writes to the user's Application Support folder during tests.
    A controller given an app_data_dir keeps it; the real application still uses the Qt application-data folder.
    """
    from analytics_studio.controller import StudioController

    scratch = str(tmp_path / "app_data")
    original = StudioController._effective_app_data_dir

    def effective_app_data_dir(self) -> str:
        if self._app_data_dir is not None:
            return original(self)
        return scratch

    monkeypatch.setattr(StudioController, "_effective_app_data_dir", effective_app_data_dir)


@pytest.fixture(autouse=True)
def _own_settings_store(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("ANALYTICS_STUDIO_SETTINGS_FILE", str(tmp_path_factory.mktemp("settings") / "settings.ini"))


def pytest_configure(config) -> None:
    """Name what a test leaves behind (LEAK_CHECK=strict|record|off; strict by default). See tests/leak_check.py."""
    from tests import leak_check

    if not config.pluginmanager.is_registered(leak_check):
        config.pluginmanager.register(leak_check, "tests.leak_check")


def pytest_sessionfinish(session, exitstatus) -> None:
    _status["code"] = int(exitstatus)
    shutil.rmtree(_settings_dir, ignore_errors=True)


def _leave_without_qt_teardown() -> None:
    code = _status["code"]
    if code is None:  # pytest never finished a session (collection error, interrupted import): normal shutdown
        return
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def _hook_qt_font_setup() -> None:
    if not sys.platform.startswith("linux"):
        return
    import functools

    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from analytics_studio.fonts import install_bundled_fonts, prepare_fontconfig

    # FONTCONFIG_FILE is set for the whole Linux test session and inherited by child processes.
    prepare_fontconfig()
    for cls in (QGuiApplication, QApplication):
        orig_init = cls.__init__
        if getattr(orig_init, "_analytics_studio_font_hook", False):
            continue

        @functools.wraps(orig_init)
        def _wrapped_init(self, *args, _orig=orig_init, **kwargs):
            prepare_fontconfig()
            _orig(self, *args, **kwargs)
            install_bundled_fonts()

        _wrapped_init._analytics_studio_font_hook = True
        cls.__init__ = _wrapped_init

    install_bundled_fonts()


_hook_qt_font_setup()

atexit.register(_leave_without_qt_teardown)
