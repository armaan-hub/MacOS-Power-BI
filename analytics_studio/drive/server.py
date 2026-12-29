"""Local socket server that lets another process drive the running Studio app (drive mode only).

Protocol: one JSON object per line. Request {"id": n, "cmd": "...", ...args}; reply {"id": n, "ok": bool,
"result": ..., "error": "...", "candidates": [...], "new_logs": [...]}. Commands run on the GUI thread, one at a time,
and are still answered while a modal dialog's nested event loop is running.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from collections import deque
from typing import Any

from analytics_studio.drive import actions, trace, watch
from analytics_studio.drive.locators import LocatorError

NEW_LOG_LIMIT = 100
BLOCKED_GAP_S = 0.1  # UX12.1: ticks are 20 ms apart; a longer gap means the window thread was blocked
DEBOUNCE_QML = ("tooltipDelay", "validateTimer")  # QML one-shot timers longer than the quiet tail, by objectName
DEBOUNCE_WIDGET = ("_evaluation_timer", "_file_refresh_timer")  # the same on the open modal dialog (M editor, folder import)
QT_LEVELS = {"QtDebugMsg": "debug", "QtInfoMsg": "info", "QtWarningMsg": "warning", "QtCriticalMsg": "error",
             "QtFatalMsg": "critical"}


# commands that only read the window AND reply inside the handler: that time is the driver's own, not the app's
# (`shot` and `pq_state` reply after an idle wait, so they are not timed)
DRIVER_READS = frozenset({"snapshot", "logs"})


class LogBuffer:
    """Every Qt, QML, Python and uncaught-exception message, with a timestamp and a level."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: list[dict[str, Any]] = []
        self._seq = 0
        self._sent = 0

    def add(self, level: str, source: str, text: str, **extra: Any) -> None:
        with self._lock:
            self._seq += 1
            row = {"seq": self._seq, "ts": time.time(), "level": level, "source": source, "text": str(text)[:2000]}
            row.update(extra)
            self._rows.append(row)
            if len(self._rows) > 20000:
                del self._rows[:5000]

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._rows)

    def take_new(self) -> list[dict[str, Any]]:
        with self._lock:
            fresh = [row for row in self._rows if row["seq"] > self._sent]
            if fresh:
                self._sent = fresh[-1]["seq"]
            return fresh[-NEW_LOG_LIMIT:]


class _LogHandler(logging.Handler):
    def __init__(self, buffer: LogBuffer) -> None:
        super().__init__(level=logging.WARNING)
        self._buffer = buffer

    def emit(self, record: logging.LogRecord) -> None:
        self._buffer.add(record.levelname.lower(), "python", f"{record.name}: {record.getMessage()}")


def quick_popups(window) -> list[Any]:
    """Visible dialogs and menus drawn inside a QML window (they sit under the window's overlay item)."""
    popups: list[Any] = []
    for child in window.contentItem().childItems():
        if child.metaObject().className() == "QQuickOverlay":
            popups.extend(item for item in child.childItems() if item.isVisible())
    return popups


class DriveServer:
    def __init__(self, app, window, controller, socket_name: str | None) -> None:
        from PySide6.QtCore import QCoreApplication, QTimer
        from PySide6.QtNetwork import QLocalServer

        self.app = app
        self.window = window
        self.controller = controller
        self.logs = LogBuffer()
        self.file_queue: list[str] = []
        self.last_call_result = None
        self._last_busy = time.monotonic()
        self._last_tick = time.monotonic()
        self._current: object | None = None
        self._queue: deque = deque()
        self._buffers: dict[int, bytearray] = {}
        self._sockets: dict[int, Any] = {}
        self._keep: list[Any] = []
        self._pools = self._find_pools()
        self._install_logging()

        name = socket_name or f"studio-drive-{os.getpid()}"
        QLocalServer.removeServer(name)
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(name):
            raise RuntimeError(f"drive socket {name!r} could not listen: {self.server.errorString()}")
        self.server.newConnection.connect(self._on_connection)
        self.full_name = self.server.fullServerName()
        watch.remove_at_exit(self.full_name)

        self._install_activity_filter()
        self._busy_timer = QTimer(app)
        self._busy_timer.setInterval(20)
        self._busy_timer.timeout.connect(self._tick_busy)
        self._busy_timer.start()
        self._keep.append(self._busy_timer)
        if trace.enabled():
            controller.stateChanged.connect(lambda: trace.count("state_changed"))
        QCoreApplication.instance().aboutToQuit.connect(self._close)

    def _install_activity_filter(self) -> None:
        from PySide6.QtCore import QEvent, QObject

        from PySide6.QtWidgets import QAbstractItemView, QApplication, QComboBox

        owner = self

        class ActivityFilter(QObject):
            def eventFilter(self, watched, event) -> bool:
                kind = event.type()
                if kind != QEvent.Type.Timer:
                    owner._last_busy = time.monotonic()
                if (kind == QEvent.Type.KeyPress and isinstance(watched, (QAbstractItemView, QComboBox))
                        and event.text().isprintable() and event.text()):  # OI-214: Return and arrows type nothing
                    # type-ahead (QAbstractItemView.keyboardSearch, QComboBox key search) appends a key to the search text until
                    # keyboardInputInterval has passed since the previous key; the next pick must not start inside that window
                    owner._typeahead_until = time.monotonic() + QApplication.keyboardInputInterval() / 1000.0
                return False

        self._keep.append(ActivityFilter())
        self.app.installEventFilter(self._keep[-1])

    # ------------------------------------------------------------ logging
    def _install_logging(self) -> None:
        from PySide6.QtCore import qInstallMessageHandler

        buffer = self.logs

        def qt_handler(msg_type, context, message):
            name = getattr(msg_type, "name", str(msg_type))
            buffer.add(QT_LEVELS.get(name, "info"), "qt", message)
            if previous is not None:
                previous(msg_type, context, message)
            else:
                sys.stderr.write(f"{message}\n")

        previous = qInstallMessageHandler(qt_handler)
        self._keep.append(qt_handler)

        previous_hook = sys.excepthook

        def excepthook(exc_type, exc_value, exc_tb):
            buffer.add("error", "python", f"uncaught {exc_type.__name__}: {exc_value}")
            previous_hook(exc_type, exc_value, exc_tb)

        sys.excepthook = excepthook

        logging.getLogger().addHandler(_LogHandler(buffer))

        from PySide6.QtQml import QQmlEngine

        context = QQmlEngine.contextForObject(self.window)
        if context is None:
            return

        def qml_warnings(errors) -> None:
            for error in errors:
                buffer.add("warning", "qml", error.toString())

        context.engine().warnings.connect(qml_warnings)
        self._keep.append(qml_warnings)

    def _find_pools(self) -> list[Any]:
        from PySide6.QtCore import QThreadPool

        pools = [QThreadPool.globalInstance()]
        requests = getattr(self.controller, "_store_requests", None)
        pool = getattr(requests, "_pool", None)
        if pool is not None:
            pools.append(pool)
        return pools

    # ------------------------------------------------------------ idle
    def _tick_busy(self) -> None:
        now = time.monotonic()
        busy = now - self._last_tick > BLOCKED_GAP_S  # the thread was blocked until just now
        self._last_tick = now
        busy = busy or bool(getattr(self.controller, "reportBusy", False))
        busy = busy or bool(getattr(self.controller, "storeCalculating", 0))  # queued or running large-table requests
        busy = busy or any(pool.activeThreadCount() for pool in self._pools)
        busy = busy or self._debounce_pending()
        if busy:
            self._last_busy = time.monotonic()

    def _debounce_pending(self) -> bool:
        """A one-shot UI delay that will change the screen (the hover tooltip, the M editor's preview) is still running."""
        window = getattr(self, "window", None)
        if window is not None:
            if not hasattr(self, "_debounces"):
                from PySide6.QtCore import QObject

                self._debounces = [t for t in (window.findChild(QObject, name) for name in DEBOUNCE_QML) if t is not None]
            if any(timer.property("running") for timer in self._debounces):
                return True
        app = getattr(self, "app", None)
        if app is None or not hasattr(app, "activeModalWidget"):
            return False
        dialog = app.activeModalWidget()
        for name in DEBOUNCE_WIDGET:
            timer = getattr(dialog, name, None)
            if timer is not None and timer.isActive():
                return True
        return False

    def touch(self) -> None:
        self._last_busy = time.monotonic()

    def is_idle(self, quiet_ms: int) -> bool:
        if time.monotonic() - self._last_tick > BLOCKED_GAP_S:
            return False  # blocked, and the tick that would say so has not run yet
        if time.monotonic() < getattr(self, "_typeahead_until", 0.0):
            return False  # a type-ahead search string is still open: another key would join it
        return time.monotonic() - self._last_busy >= quiet_ms / 1000.0

    def observed_for_idle(self) -> list[str]:
        return [
            "Qt events delivered to any object (application event filter; timer events excluded)",
            "controller.reportBusy and controller.storeCalculating (large-table requests)",
            "the keyboardInputInterval after a key press in a list, tree, table or combo box (type-ahead search text)",
            f"a gap over {BLOCKED_GAP_S:g} s between ticks (blocked window thread); tooltip, formula bar check, M preview and folder file list delays",
            "QThreadPool.globalInstance() activeThreadCount (controller store jobs)",
            "measure route-request pool (controller._store_requests._pool), when present",
            "NOT observed: DuckDB/ProjectStore internal threads, other QTimer-only delays, native file dialogs",
        ]

    # ------------------------------------------------------------ windows (used by actions)
    def quick_windows(self) -> list[Any]:
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuick import QQuickWindow

        return [w for w in QGuiApplication.topLevelWindows() if isinstance(w, QQuickWindow) and w.isVisible()]

    def window_ids(self, popups: bool = True) -> dict[int, str]:
        from PySide6.QtWidgets import QApplication

        found: dict[int, str] = {}
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible():
                found[id(widget)] = f"{widget.metaObject().className()} '{widget.windowTitle()}'"
        for window in self.quick_windows():
            found[id(window)] = f"QQuickWindow '{window.title()}'"
            if popups:
                for popup in quick_popups(window):
                    found[id(popup)] = f"{popup.metaObject().className()}#{popup.objectName()}"
        return found

    def main_window(self):
        if self.window is not None and self.window.isVisible():
            return self.window
        windows = self.quick_windows()
        if windows:
            return windows[0]
        from PySide6.QtWidgets import QApplication

        return QApplication.activeWindow()

    # ------------------------------------------------------------ socket
    def _on_connection(self) -> None:
        sock = self.server.nextPendingConnection()
        key = id(sock)
        self._sockets[key] = sock
        self._buffers[key] = bytearray()
        sock.readyRead.connect(lambda: self._on_ready(key))
        sock.disconnected.connect(lambda: self._drop(key))

    def _drop(self, key: int) -> None:
        self._sockets.pop(key, None)
        self._buffers.pop(key, None)

    def _on_ready(self, key: int) -> None:
        sock = self._sockets.get(key)
        if sock is None:
            return
        buffer = self._buffers[key]
        buffer.extend(bytes(sock.readAll()))
        while b"\n" in buffer:
            line, _, rest = bytes(buffer).partition(b"\n")
            buffer[:] = rest
            if line.strip():
                self._queue.append((key, line))
        self._pump()

    def _pump(self) -> None:
        while self._current is None and self._queue:
            key, line = self._queue.popleft()
            self._run(key, line)

    def _run(self, key: int, line: bytes) -> None:
        try:
            request = json.loads(line.decode("utf-8"))
        except ValueError as exc:
            self._send(key, {"id": None, "ok": False, "error": f"bad JSON: {exc}"})
            return
        rid = request.get("id")
        cmd = request.get("cmd")
        token = object()
        started = time.monotonic()  # the server has the line: waiting for the window thread is over and not counted
        sent = request.get("sent")  # the client's time.time(): how long the line waited for the window thread
        waited = round(max(0.0, time.time() - sent), 3) if isinstance(sent, float) else None
        in_handler = [True]
        self._current = token
        limit = request.get("timeout")
        watch.request_began(token, float(limit) if isinstance(limit, (int, float)) else 0.0)  # OI-756: not idle
        finished = [False]

        def finish(result: Any = None, error: str | None = None, ok: bool | None = None,
                   candidates: list[str] | None = None) -> None:
            if finished[0]:
                return
            finished[0] = True
            watch.request_ended(token)
            if self._current is token:
                self._current = None
            reply: dict[str, Any] = {"id": rid, "ok": (error is None) if ok is None else bool(ok),
                                     "result": result, "error": error}
            if candidates:
                reply["candidates"] = candidates
            if waited is not None:
                reply["wait_s"] = waited
            if cmd in DRIVER_READS and in_handler[0]:  # a command that acts or waits is the app's time (UX21.B3 OI-234)
                reply["driver_s"] = round(time.monotonic() - started, 3)
            self._send(key, reply)
            self._pump()

        handler = actions.COMMANDS.get(cmd)
        if handler is None:
            finish(error=f"unknown command {cmd!r}; use one of {', '.join(sorted(actions.COMMANDS))}")
            return
        try:
            handler(self, request, finish)
        except LocatorError as exc:
            finish(error=str(exc), candidates=exc.candidates, ok=False)
        except Exception as exc:
            finish(error=f"{type(exc).__name__}: {exc}", ok=False)
        finally:
            in_handler[0] = False

    def _send(self, key: int, reply: dict[str, Any]) -> None:
        reply["new_logs"] = self.logs.take_new()
        sock = self._sockets.get(key)
        if sock is None:
            return
        sock.write((json.dumps(reply, default=str) + "\n").encode("utf-8"))
        sock.flush()

    def _close(self) -> None:
        self.server.close()


# ------------------------------------------------------------ file dialogs (drive mode only)

def _install_file_dialog_shims(driver: DriveServer) -> list[Any]:
    from unittest.mock import patch

    from PySide6.QtWidgets import QFileDialog

    def answer(name: str, args: tuple, empty: Any) -> Any:
        caption = str(args[1]) if len(args) > 1 and isinstance(args[1], str) else ""
        if driver.file_queue:
            value = driver.file_queue.pop(0)
            driver.logs.add("info", "dialog", f"{name} {caption!r} answered with {value!r} (no native dialog)",
                            via="drive file queue")
            return value
        driver.logs.add("warning", "dialog", f"{name} {caption!r} cancelled: no file queued", via="drive file queue")
        return empty

    def open_names(*args, **kwargs):
        value = answer("getOpenFileNames", args, "")
        return ([value] if value else []), ""

    patches = [
        patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (answer("getOpenFileName", a, ""), "")),
        patch.object(QFileDialog, "getOpenFileNames", open_names),
        patch.object(QFileDialog, "getSaveFileName", lambda *a, **k: (answer("getSaveFileName", a, ""), "")),
        patch.object(QFileDialog, "getExistingDirectory", lambda *a, **k: answer("getExistingDirectory", a, "")),
    ]
    for item in patches:
        item.start()
    return patches


def _name_message_boxes(app):
    """Name the buttons of every message box the app shows (Qt's static QMessageBox calls create them unnamed)."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QMessageBox, QPushButton

    class _Namer(QObject):
        def eventFilter(self, watched, event):
            if isinstance(watched, QMessageBox) and event.type() == QEvent.Type.Polish:
                for button in watched.findChildren(QPushButton):
                    if not button.objectName():
                        label = button.text().replace("&", "").strip()
                        button.setObjectName(f"messageBoxButton_{label}")
            return False

    namer = _Namer()
    app.installEventFilter(namer)
    return namer


def _qml_dialog_watcher(driver: DriveServer):
    from PySide6.QtCore import QMetaObject, QObject, QTimer, QUrl
    from PySide6.QtQuick import QQuickItem

    def find_open() -> list[QObject]:
        """Visible QML file dialogs among the window's non-visual children (items are not searched)."""
        found: list[QObject] = []
        stack = [driver.window]
        while stack:
            for child in stack.pop().children():
                if isinstance(child, QQuickItem):
                    continue
                name = child.metaObject().className()
                if ("FileDialog" in name or "FolderDialog" in name) and child.property("visible"):
                    found.append(child)
                stack.append(child)
        return found

    def tick() -> None:
        if not driver.file_queue:
            return
        for dialog in find_open():
            is_folder = "FolderDialog" in dialog.metaObject().className()
            value = driver.file_queue.pop(0)
            if is_folder:
                dialog.setProperty("selectedFolder", QUrl.fromLocalFile(value))
            else:
                dialog.setProperty("selectedFile", QUrl.fromLocalFile(value))
            driver.logs.add("info", "dialog", f"QML dialog answered with {value!r} (no native dialog)",
                            via="drive file queue")
            QMetaObject.invokeMethod(dialog, "accept")

    timer = QTimer(driver.app)
    timer.setInterval(200)
    timer.timeout.connect(tick)
    timer.start()
    return timer


_DRIVER: DriveServer | None = None


def start_driver(app, window, controller, socket_name: str | None) -> DriveServer:
    """Start the driver on the running app, install the file-dialog answers, and print the ready line."""
    global _DRIVER
    driver = DriveServer(app, window, controller, socket_name)
    driver._keep.append(_install_file_dialog_shims(driver))
    driver._keep.append(_qml_dialog_watcher(driver))
    driver._keep.append(_name_message_boxes(app))
    _DRIVER = driver
    print(f"DRIVE READY {driver.full_name}", flush=True)
    return driver
