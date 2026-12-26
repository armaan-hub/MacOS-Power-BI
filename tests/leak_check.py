"""A pytest plugin that names what a test leaves behind (UX18.4).

LEAK_CHECK=strict (default) | record | off.
tests/leak_known.txt names what strict mode lets pass.

After every test: override cursor, active popup, mouse / keyboard grab, application font, os.environ, working folder.
When the worker leaves a test file (after the file's own fixtures): visible top-level widgets and QML windows, running
QTimers that no living object will delete (no parent, or the application itself), Python threads and QThreads, application
settings.  Tests of one file may share a window, so those are leaks only at the file's end.  What exists before a
worker's first test is not a leak.

After each test only the windows and Python threads are noted: finding timers and QThreads means a scan of every object,
too slow to do per test.  They are found by the one scan at the file's end, so their "first seen" is the file's last test.

record: one JSON line per leak into LEAK_REPORT, never fails a test.  The stored settings are one store for every
process, so their writer cannot be named: they are recorded and never fail a test.  strict: the test that is being torn down gets an
error that names the thing and the test that was running when it first appeared.  Both clean up (hide, stop, restore);
a thread cannot be stopped, and the user's saved settings are never written, so those two are only reported once.

Not seen: QTimer.singleShot, QObject.startTimer, and C++ / QML timers that have no Python object.
"""
from __future__ import annotations

import gc
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

# The hooks run while a test (or a module fixture) may have patched these: bound at import (UX19.A1).
_environ, _getcwd, _chdir, _getpid = os.environ, os.getcwd, os.chdir, os.getpid
_os_open, _os_write, _os_close, _open = os.open, os.write, os.close, io.open
_check_output, _threads = subprocess.check_output, threading.enumerate
_TEMP = tempfile.gettempdir()

_SHARED = "shared store: the writer may be another process"
# set by pytest or Qt's font setup for the whole session, not by one test
_IGNORED_ENV = {"PYTEST_CURRENT_TEST", "FONTCONFIG_FILE", "FONTCONFIG_PATH"}
_EVENT_ROUNDS = 3


def _mode() -> str:
    value = _environ.get("LEAK_CHECK", "") or "strict"
    if value not in ("off", "record", "strict"):
        raise pytest.UsageError(f"LEAK_CHECK must be off, record or strict, not {value!r}")
    return value


KNOWN = Path(__file__).with_name("leak_known.txt")


def known_leaks(path: Path = KNOWN) -> dict[tuple[str, str], str]:
    """{(test file, kind): reason}; one "file | kind | reason" per line, # starts a comment line."""
    known = {}
    for line in path.read_text("utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            file, kind, reason = (part.strip() for part in line.split("|", 2))
            if not reason:
                raise ValueError(f"no reason for {file} {kind} in {path.name}")
            known[file, kind] = reason
    return known


_KNOWN_LEAKS = known_leaks()


def _apps():
    """(QGuiApplication or None, QApplication or None).  A plain QCoreApplication has no widgets: asking it crashes."""
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    app = QCoreApplication.instance()
    return (app if isinstance(app, QGuiApplication) else None), (app if isinstance(app, QApplication) else None)


# ---- process values: environment, folder, font ----

def _cwd() -> str | None:
    try:
        return _getcwd()
    except FileNotFoundError:
        return None


def _values() -> dict:
    """{(kind, name): value} of what is compared after every test."""
    values = {("environ", key): value for key, value in _environ.items() if key not in _IGNORED_ENV}
    values["cwd", "working folder"] = _cwd()
    gui, _ = _apps()
    if gui is not None:
        values["font", "application font"] = gui.font().toString()
    return values


def _restore(key: tuple[str, str], value) -> None:
    kind, name = key
    if kind == "environ":
        if value is None:
            _environ.pop(name, None)
        else:
            _environ[name] = value
    elif kind == "cwd" and value is not None:
        _chdir(value)
    elif kind == "font" and value is not None:
        from PySide6.QtGui import QFont

        font = QFont()
        font.fromString(value)
        _apps()[0].setFont(font)


# ---- application settings ----

def _settings() -> dict:
    from PySide6.QtCore import QSettings

    stored = QSettings("Analytics Studio", "Analytics Studio")  # the user's own store (recent sources)
    stored.setFallbacksEnabled(False)
    stored.sync()
    values = {f"stored {key}": repr(stored.value(key)) for key in stored.allKeys()}
    gui, widgets = _apps()
    if gui is not None:
        values["applicationName"] = gui.applicationName()
        values["organizationName"] = gui.organizationName()
        values["quitOnLastWindowClosed"] = gui.quitOnLastWindowClosed()
    if widgets is not None:
        values["styleSheet"] = widgets.styleSheet()
    return values


def _restore_setting(name: str, value) -> None:
    gui, widgets = _apps()
    if gui is None or value is None:
        return
    if name == "applicationName":
        gui.setApplicationName(value)
    elif name == "organizationName":
        gui.setOrganizationName(value)
    elif name == "quitOnLastWindowClosed":
        gui.setQuitOnLastWindowClosed(value)
    elif name == "styleSheet" and widgets is not None:
        widgets.setStyleSheet(value)


# ---- living things: windows, timers, threads ----

def _class_of(thing) -> str:
    cls = type(thing)
    return f"{cls.__module__}.{cls.__qualname__}"


def _named(class_name: str, *names: str) -> str:
    return " | ".join([class_name, *[name for name in names if name]])


def _things(timers: bool = True) -> dict:
    """{key: (kind, name, made_by, object)} of every window, timer and thread that is up now."""
    from PySide6.QtCore import QCoreApplication, QThread, QTimer
    from shiboken6 import getCppPointer, isValid

    found = {}
    gui, widgets = _apps()
    if widgets is not None:
        for widget in widgets.topLevelWidgets():
            if widget.isVisible():
                name = _named(widget.metaObject().className(), widget.objectName(), widget.windowTitle())
                found["window", getCppPointer(widget)[0]] = ("window", name, _class_of(widget), widget)
    if gui is not None:
        for window in gui.topLevelWindows():
            class_name = window.metaObject().className()
            if window.isVisible() and class_name != "QWidgetWindow":  # that one is the back of a widget listed above
                name = _named(class_name, window.objectName(), window.title())
                found["window", getCppPointer(window)[0]] = ("window", name, _class_of(window), window)
    for thread in _threads():
        if thread.is_alive() and not isinstance(thread, (threading._DummyThread, threading._MainThread)):
            found["thread", id(thread)] = ("thread", _named(type(thread).__name__, thread.name), _class_of(thread), thread)
    app = QCoreApplication.instance()
    if app is None or not timers:
        return found
    for thing in gc.get_objects():
        if not issubclass(type(thing), (QTimer, QThread)) or not isValid(thing):
            continue
        if isinstance(thing, QTimer):
            parent = thing.parent()
            if thing.isActive() and (parent is None or parent is app):
                name = _named(thing.metaObject().className(), f"{thing.interval()} ms", thing.objectName())
                found["timer", getCppPointer(thing)[0]] = ("timer", name, _class_of(thing), thing)
        elif thing.isRunning() and thing is not app.thread():
            name = _named(thing.metaObject().className(), thing.objectName())
            found["qthread", getCppPointer(thing)[0]] = ("qthread", name, _class_of(thing), thing)
    return found


def _run_events() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    app = QCoreApplication.instance()
    if app is not None:
        for _ in range(_EVENT_ROUNDS):
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()


# ---- a test file frees what it built (UX19.A1) ----
# A StudioController connects lambdas to its own signals, a cycle through C++ that Python's collector cannot see: every
# controller of every test stayed alive with what it holds, and each new window paid for all of them (app.setStyle
# walks every widget).  Deleting the Qt object breaks the cycle.

def _built() -> tuple[list, list, list]:
    """(QML engines, top-level widgets, StudioControllers) that Python created and that are still alive."""
    from shiboken6 import createdByPython, getCppPointer, isValid

    qml = getattr(sys.modules.get("PySide6.QtQml"), "QQmlEngine", None)
    controller = getattr(sys.modules.get("analytics_studio.controller"), "StudioController", None)
    engines, controllers = [], []
    for thing in gc.get_objects():
        kind = type(thing)
        if qml is not None and issubclass(kind, qml):
            found = engines
        elif controller is not None and issubclass(kind, controller):
            found = controllers
        else:
            continue
        if isValid(thing) and createdByPython(thing):
            found.append(thing)
    gui, widgets = _apps()
    if qml is not None and gui is not None:
        # the app's own engine belongs to the QApplication: no Python object is left to find it by
        known = {getCppPointer(e)[0] for e in engines}
        engines += [c for c in gui.children() if isinstance(c, qml) and getCppPointer(c)[0] not in known]
    tops = [w for w in widgets.topLevelWidgets() if w.parent() is None and createdByPython(w)] if widgets else []
    return engines, tops, controllers


def free_built_since(before: set[int]) -> None:
    """Delete what is new since `before` (C++ addresses): engines first (their QML reads the controller), then widgets."""
    from shiboken6 import delete, getCppPointer, isValid

    if _apps()[0] is None:
        return
    gc.collect()
    engines, tops, controllers = _built()
    for thing in [*engines, *tops]:
        if isValid(thing) and getCppPointer(thing)[0] not in before:
            delete(thing)
    _run_events()
    gui = _apps()[0]
    for window in gui.topLevelWindows():  # a QML window whose engine is already gone is owned by nobody
        if window.inherits("QQuickWindow") and window.parent() is None and getCppPointer(window)[0] not in before:
            window.deleteLater()
    window = None
    _run_events()
    for controller in controllers:
        if isValid(controller) and getCppPointer(controller)[0] not in before:
            # a store that cannot be stopped keeps its controller: deleting it under a running query would crash
            if controller.shutdown_store(timeout=5.0):
                delete(controller)
                controller.__dict__.clear()  # test closures may keep the empty wrapper: it must not keep the project
    controllers = engines = tops = None
    gc.collect()


def built_ids() -> set[int]:
    """The C++ addresses of what is up (a Python wrapper's id() is not stable)."""
    from shiboken6 import getCppPointer

    gui = _apps()[0]
    if gui is None:
        return set()
    things = [thing for group in _built() for thing in group] + gui.topLevelWindows()
    return {getCppPointer(thing)[0] for thing in things}


_before_file_built: dict = {"path": None, "ids": set()}


# ---- what a worker keeps (UX19.A1): record mode only, read-only ----

def memory_counts() -> dict:
    """Worker memory and the living things that hold it, at the end of a test file."""
    from PySide6.QtCore import QThread
    from shiboken6 import isValid

    controller = getattr(sys.modules.get("analytics_studio.controller"), "StudioController", None)
    store = getattr(sys.modules.get("analytics_studio.store.session"), "ProjectStore", None)
    try:
        rss = int(_check_output(["ps", "-o", "rss=", "-p", str(_getpid())])) // 1024
    except Exception:  # record mode only: subprocess itself uses names a module fixture may have patched
        rss = -1
    counts = {"rss_mb": rss, "controllers": 0, "open_stores": 0, "qthreads": 0, "widgets": 0}
    for thing in gc.get_objects():
        kind = type(thing)
        if controller is not None and issubclass(kind, controller):
            counts["controllers"] += isValid(thing)
        elif store is not None and issubclass(kind, store):
            counts["open_stores"] += not thing.closed
        elif issubclass(kind, QThread) and isValid(thing):
            counts["qthreads"] += 1
    _, widgets = _apps()
    if widgets is not None:
        counts["widgets"] = len(widgets.topLevelWidgets())
    gui, _ = _apps()
    if gui is not None:
        counts["windows"] = len(gui.topLevelWindows())
    return counts


def _record_memory(item) -> None:
    report = _environ.get("LEAK_MEMORY")
    if not report or _mode() != "record":
        return
    gc.collect()
    line = json.dumps({"file": item.nodeid.split("::")[0], "worker": _environ.get("PYTEST_XDIST_WORKER", "main"),
                       **memory_counts()})
    with _open(report, "a", encoding="utf-8") as out:
        out.write(line + "\n")


class _Watch:
    """One per worker process."""

    def __init__(self) -> None:
        self.file = None
        self.before_test: dict = {}
        self.before_file: dict = {}
        self.settings_before: dict = {}
        self.allowed: set = set()  # windows, timers and threads that are not (or no longer) leaks
        self.first_seen: dict = {}  # key -> nodeid of the test that was running when it first appeared
        self.started = False

    def before(self, item) -> None:
        if not self.started:
            self.started = True
            self.allowed = set(_things())
            self.settings_before = _settings()
        self.before_test = _values()
        if item.path != self.file:
            self.file = item.path
            self.before_file = dict(self.before_test)

    def absorb(self, before: dict, scope: str) -> None:
        """A fixture wider than one test may change a value; its own teardown, later, has to restore it."""
        after = _values()
        for key in set(before) | set(after):
            if before.get(key) != after.get(key):
                self.before_test[key] = after.get(key)
                if scope in ("session", "package"):
                    self.before_file[key] = after.get(key)

    def after_test(self, item) -> list[tuple]:
        leaks = []
        gui, widgets = _apps()
        if gui is not None:
            cursor = gui.overrideCursor()
            if cursor is not None:
                leaks.append(("cursor", cursor.shape().name, "", item.nodeid))
                while gui.overrideCursor() is not None:
                    gui.restoreOverrideCursor()
        if widgets is not None:
            popup = widgets.activePopupWidget()
            if popup is not None:
                name = _named(popup.metaObject().className(), popup.objectName())
                leaks.append(("popup", name, _class_of(popup), item.nodeid))
                popup.hide()
            from PySide6.QtWidgets import QWidget

            for kind, grabber, release in (("mouse grab", QWidget.mouseGrabber, QWidget.releaseMouse),
                                           ("keyboard grab", QWidget.keyboardGrabber, QWidget.releaseKeyboard)):
                widget = grabber()
                if widget is not None:
                    name = _named(widget.metaObject().className(), widget.objectName())
                    leaks.append((kind, name, _class_of(widget), item.nodeid))
                    release(widget)
        values = _values()
        for key in set(values) | set(self.before_test):
            now, was = values.get(key), self.before_test.get(key)
            # equal to the value before the file = a class or module fixture restored it
            if now == was or now == self.before_file.get(key) or (key[0] == "font" and was is None):
                continue
            leaks.append((key[0], key[1], "", item.nodeid))
            _restore(key, was)
        return leaks

    def note(self, item) -> None:
        for key in _things(timers=False):
            if key not in self.allowed:
                self.first_seen.setdefault(key, item.nodeid)

    def after_file(self, item) -> list[tuple]:
        _run_events()
        leaks = []
        things = _things()
        if set(things) - self.allowed:
            things = None  # it holds the objects
            gc.collect()  # a running timer that nothing refers to is deleted here and was not a leak
            things = _things()
        for key, (kind, name, made_by, thing) in things.items():
            if key in self.allowed:
                continue
            leaks.append((kind, name, made_by, self.first_seen.get(key, item.nodeid)))
            if kind == "window":
                thing.hide()
            elif kind == "timer":
                thing.stop()
            else:
                self.allowed.add(key)
        self.first_seen.clear()
        # a module-wide value that no fixture teardown restored
        values = _values()
        for key in set(values) | set(self.before_file):
            now, was = values.get(key), self.before_file.get(key)
            if now != was and not (key[0] == "font" and was is None):
                leaks.append((key[0], key[1], "", item.nodeid))
                _restore(key, was)
        settings = _settings()
        for name in sorted(set(settings) | set(self.settings_before)):
            now, was = settings.get(name), self.settings_before.get(name)
            if now == was or (was is None and not name.startswith("stored ")):  # no application existed yet
                continue
            # every process shares the stored settings, so another worker or the real app may be the writer
            made_by = _SHARED if name.startswith("stored ") else ""
            leaks.append(("settings", name, made_by, item.nodeid))
            _restore_setting(name, was)
        self.settings_before = _settings()
        return leaks


_watch = _Watch()


def _report(item, leaks: list) -> list[str]:
    worker = _environ.get("PYTEST_XDIST_WORKER", "main")
    lines = []
    for kind, name, made_by, test in leaks:
        lines.append(json.dumps({"test": test, "left_at": item.nodeid, "file": test.split("::")[0], "worker": worker,
                                 "kind": kind, "name": name, "made_by": made_by}))
    if lines and _mode() == "record":
        path = _environ.get("LEAK_REPORT") or f"{_TEMP}/leak_report.jsonl"
        # one O_APPEND write, so that the lines of several workers do not mix
        handle = _os_open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            _os_write(handle, ("\n".join(lines) + "\n").encode("utf-8"))
        finally:
            _os_close(handle)
    known = _KNOWN_LEAKS
    return [f"{kind} left behind: {name} (first seen in {test})" for kind, name, made_by, test in leaks
            if made_by != _SHARED and (test.split("::")[0], kind) not in known]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    if item.path != _before_file_built["path"]:
        _before_file_built.update(path=item.path, ids=built_ids())
    if _mode() != "off":
        _watch.before(item)
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef, request):
    if _mode() == "off" or fixturedef.scope == "function" or not _watch.started:
        return (yield)
    before = _values()
    try:
        return (yield)
    finally:
        _watch.absorb(before, fixturedef.scope)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    """Outermost wrapper: the code after `yield` runs when every fixture finalizer of this test has run."""
    result = yield
    last = nextitem is None or nextitem.path != item.path
    messages = []
    if _mode() != "off" and _watch.started:
        leaks = _watch.after_test(item)
        if last:
            leaks += _watch.after_file(item)  # names (and hides) what is left, before it is deleted below
        else:
            _watch.note(item)
        messages = _report(item, leaks)
    if last:
        free_built_since(_before_file_built["ids"])
        _before_file_built["path"] = None
        _record_memory(item)
    if messages and _mode() == "strict":
        pytest.fail("\n".join(messages), pytrace=False)
    return result
