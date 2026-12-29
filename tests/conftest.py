"""Leave the test process without Qt's interpreter-shutdown teardown.

After a long run, PySide destroys the QApplication while QML items from the UI tests are still alive; one of them
re-lays out its text against an input method that is already gone and the process segfaults at exit, which makes
macOS show a "Python quit unexpectedly" window and turns a green run into a non-zero exit code.  The tests have
already finished and reported by then, so exit directly with pytest's own status.
"""
from __future__ import annotations

import atexit
import faulthandler
import io
import itertools
import json
import os
import resource
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest
from PySide6 import QtCore  # noqa: F401  (imported first so PySide's own exit cleanup is registered before ours and runs after it)

from tests.m_budget_plugin import _lim1_default_budget  # noqa: F401  (autouse: the default M budget on test_m_*.py)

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


@pytest.fixture(autouse=True, scope="module")
def _remove_theme_guard_when_the_file_ends():
    """apply_app_theme installs a guard on the one QApplication that themes it again after a palette change.  Left
    installed, it puts the style sheet on in a later test file, which is then blamed for leaving it (OI-409)."""
    yield
    theme = sys.modules.get("analytics_studio.app_theme")
    guard = theme._guard if theme is not None else None
    if guard is None:
        return
    from PySide6.QtCore import QCoreApplication
    from shiboken6 import delete, isValid

    app = QCoreApplication.instance()
    if app is not None and isValid(guard):
        app.removeEventFilter(guard)
        app.styleHints().colorSchemeChanged.disconnect(guard.on_colour_scheme_changed)
        delete(guard)
    theme._guard = None


# pytest's numbered folders (tmp_path, mktemp) read every earlier folder to pick the next number: two of them per test
# cost minutes over the 25,000 probes of one M file (UX21.B3 OI-435).  A counted folder costs the same for every test.
_folder_numbers = itertools.count()


@pytest.fixture
def _own_folder() -> str:
    folder = os.path.join(_settings_dir, str(next(_folder_numbers)))
    os.mkdir(folder)
    return folder


@pytest.fixture(autouse=True)
def _app_data_in_test_tmp(request, _own_folder, monkeypatch):
    """Keep a bare StudioController's stores (store-tmp/<uuid>) inside this test's folders.

    Without this, a controller with no app_data_dir writes to the user's Application Support folder during tests.
    A controller given an app_data_dir keeps it; the real application still uses the Qt application-data folder.
    A test that uses tmp_path finds them in it; any other test gets them in its own counted folder.
    """
    from analytics_studio.controller import StudioController

    parent = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else _own_folder
    scratch = os.path.join(str(parent), "app_data")
    original = StudioController._effective_app_data_dir

    def effective_app_data_dir(self) -> str:
        if self._app_data_dir is not None:
            return original(self)
        return scratch

    monkeypatch.setattr(StudioController, "_effective_app_data_dir", effective_app_data_dir)


@pytest.fixture(autouse=True)
def _own_settings_store(_own_folder, monkeypatch):
    monkeypatch.setenv("ANALYTICS_STUDIO_SETTINGS_FILE", os.path.join(_own_folder, "settings.ini"))


# ---- the time limit of one test (UX19.A1) ----
# faulthandler waits in its own C thread, so it fires inside a modal message box and inside a Python endless loop: the
# stacks are written to the kept file and the process ends.  Under xdist the test is then reported as failed ("worker
# crashed while running ...") and a new worker goes on.

TEST_LIMIT_S = 120.0
MAX_LIMIT_S = 600.0
SLOW_TESTS = Path(__file__).with_name("slow_tests.txt")
_hang: dict = {"file": None, "deadline": None}


def slow_tests(path: Path = SLOW_TESTS) -> dict[str, tuple[float, float]]:
    """{test id: (measured seconds, own limit)}; one "id | measured | limit" per line, # starts a comment line."""
    listed = {}
    if path.exists():
        for line in path.read_text("utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                test, measured, limit = (part.strip() for part in line.rsplit("|", 2))
                listed[test] = (float(measured), float(limit))
    return listed


# Our hooks run while a test (or a module fixture) may have patched Path, open, os or time: they use only what is
# bound or read here, at import.
_open, _monotonic, _getpid = io.open, time.monotonic, os.getpid
_unlink = os.unlink
_dump_later, _cancel_dump = faulthandler.dump_traceback_later, faulthandler.cancel_dump_traceback_later


def default_limit() -> float:
    return float(os.environ.get("ANALYTICS_STUDIO_TEST_LIMIT") or TEST_LIMIT_S)


def limit_for(nodeid: str) -> float:
    # a whole file may be listed: a class setup runs in whichever of its tests a worker gets first
    found = _LISTED.get(nodeid) or _LISTED.get(nodeid.split("::")[0])
    return found[1] if found else _DEFAULT_LIMIT


def hang_folder() -> Path:
    return Path(os.environ.get("ANALYTICS_STUDIO_HANG_DIR") or os.path.join(tempfile.gettempdir(), "as-test-hangs"))


_LISTED = slow_tests()
_DEFAULT_LIMIT = default_limit()
_HANG_FOLDER = str(hang_folder())
hang_folder().mkdir(parents=True, exist_ok=True)
_WORKER = os.environ.get("PYTEST_XDIST_WORKER", "main")


def _arm(seconds: float) -> None:
    _dump_later(max(seconds, 0.1), exit=True, file=_hang["file"])


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    limit = limit_for(item.nodeid)
    path = f"{_HANG_FOLDER}/hang_{_WORKER}_{_getpid()}.txt"
    start = _monotonic()
    with _open(path, "w", encoding="utf-8") as kept:
        kept.write(f"HUNG TEST (if a stack follows): {item.nodeid} | limit {limit:g} s\n")
        kept.flush()
        _hang["file"], _hang["deadline"] = kept, start + limit
        _arm(limit)
        try:
            return (yield)
        finally:
            _cancel_dump()
            _hang["file"] = _hang["deadline"] = None
            try:
                _unlink(path)  # only a test that never came back leaves its file
            except FileNotFoundError:
                pass


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_make_collect_report(collector):
    """A module that hangs while it is imported (collection) is stopped by the time limit too (OI-410)."""
    if not isinstance(collector, pytest.Module):
        return (yield)
    path = f"{_HANG_FOLDER}/hang_{_WORKER}_{_getpid()}.txt"
    with _open(path, "w", encoding="utf-8") as kept:
        kept.write(f"HUNG TEST (if a stack follows): {collector.nodeid} | limit {_DEFAULT_LIMIT:g} s\n")
        kept.flush()
        _dump_later(_DEFAULT_LIMIT, exit=True, file=kept)
        try:
            return (yield)
        finally:
            _cancel_dump()
            try:
                _unlink(path)
            except FileNotFoundError:
                pass


@pytest.hookimpl(trylast=True)
def pytest_exception_interact(node, call, report) -> None:
    """pytest's own faulthandler plugin cancels every dump_traceback_later when a test fails: arm ours again, so the
    teardown of a failed test cannot hang."""
    if _hang["file"] is not None:
        _arm(_hang["deadline"] - _monotonic())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """A listed slow test that now runs in under half the normal limit fails: it leaves tests/slow_tests.txt."""
    report = (yield)
    # OI-757: a marked xfail that ran was timed like any test; pytest.xfail() stops early and run=False never gets here
    report.xfail_ran = (call.when == "call" and item.get_closest_marker("xfail") is not None
                        and not (call.excinfo and isinstance(call.excinfo.value, pytest.xfail.Exception)))
    listed = _LISTED.get(item.nodeid)
    if listed and call.when == "call" and report.passed and call.duration < _DEFAULT_LIMIT / 2:
        report.outcome = "failed"
        report.longrepr = (f"{item.nodeid} took {call.duration:.0f} s: it no longer needs tests/slow_tests.txt "
                           f"(listed with {listed[0]:g} s). Remove its line.")
    return report


def pytest_configure(config) -> None:
    """Name what a test leaves behind (LEAK_CHECK=strict|record|off; strict by default). See tests/leak_check.py."""
    # LEAK_CHECK=off is an off switch only: nothing is checked and nothing is freed (OI-410).
    from tests import leak_check

    if hasattr(config, "workerinput"):
        os.environ["AS_XDIST_WORKER_PID"] = str(os.getpid())  # see test_parity_ledger (OI-506)
    if not config.pluginmanager.is_registered(leak_check):
        config.pluginmanager.register(leak_check, "tests.leak_check")


_file_seconds: dict[str, float] = {}
_test_seconds: dict[str, float] = {}  # setup + call + teardown: a class setup counts, the limit covers it too
_failed_files: set[str] = set()
_skipped_files: set[str] = set()


def pytest_runtest_logreport(report) -> None:
    name = report.nodeid.split("::")[0]
    _file_seconds[name] = _file_seconds.get(name, 0.0) + report.duration
    if report.skipped and not getattr(report, "xfail_ran", False):
        _skipped_files.add(name)
    else:
        _test_seconds[report.nodeid] = _test_seconds.get(report.nodeid, 0.0) + report.duration
    if report.failed:
        _failed_files.add(name)


def stale_file_lines(session, exitstatus: int) -> list[str]:
    """Listed whole files of which every test ran in under half the normal limit (OI-410). Only a full run of the file can
    say so: with -k, -m, --deselect, --lf, --stepwise, --setup-only, a test id or an early stop nothing is flagged, and
    neither is a file with a skipped test."""
    option = session.config.option
    partial = (option.keyword or option.markexpr or getattr(option, "deselect", None) or getattr(option, "lf", False)
               or getattr(option, "stepwise", False) or getattr(option, "setuponly", False)
               or any("::" in str(arg) for arg in session.config.args))
    if partial or exitstatus not in (0, 1) or session.shouldfail or session.shouldstop:
        return []
    stale = []
    for name, (measured, _limit) in _LISTED.items():
        if "::" in name or name in _failed_files | _skipped_files:
            continue
        seconds = [spent for test, spent in _test_seconds.items() if test.split("::")[0] == name]
        if seconds and max(seconds) < _DEFAULT_LIMIT / 2:
            stale.append(f"FAILED {name} - no test of the file took more than {max(seconds):.0f} s: it no longer needs "
                         f"tests/slow_tests.txt (listed with {measured:g} s). Remove its line.")
    return stale


def _write_stats(path: str) -> None:
    """For the gate's output (UX19.A1): this process's peak memory; the main process also the seconds per test file."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // (1024 * 1024 if sys.platform == "darwin" else 1024)
    rows = [{"worker": worker or "main", "peak_rss_mb": peak}]
    if not worker:
        rows.append({"files": _file_seconds})
    with open(path, "a", encoding="utf-8") as out:
        out.write("".join(json.dumps(row) + "\n" for row in rows))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    """Every other session-finish hook runs inside this one, so a hang there has a time limit too (OI-410)."""
    path = f"{_HANG_FOLDER}/hang_{_WORKER}_{_getpid()}.txt"
    with _open(path, "w", encoding="utf-8") as kept:
        kept.write(f"HUNG TEST (if a stack follows): session finish | limit {_DEFAULT_LIMIT:g} s\n")
        kept.flush()
        _dump_later(_DEFAULT_LIMIT, exit=True, file=kept)
        try:
            stale = [] if hasattr(session.config, "workerinput") else stale_file_lines(session, int(session.exitstatus))
            if stale:
                print("\n" + "\n".join(stale), flush=True)
                session.exitstatus = 1
            _status["code"] = int(session.exitstatus)
            result = yield
            if os.environ.get("ANALYTICS_STUDIO_STATS"):
                _write_stats(os.environ["ANALYTICS_STUDIO_STATS"])
            shutil.rmtree(_settings_dir, ignore_errors=True)
            for made in Path(tempfile.gettempdir()).glob(f"as-parity-replay-*-{os.getpid()}.*"):  # by this run's children
                made.unlink(missing_ok=True)
            return result
        finally:
            _cancel_dump()
            try:
                _unlink(path)
            except FileNotFoundError:
                pass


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
