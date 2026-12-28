"""Driver commands. Input goes through PySide6.QtTest (real mouse and key events) and runs on the GUI thread.

Every handler has the signature handler(ctx, args, finish). It calls finish(result) or finish(error=...) exactly once,
now or later. Actions reply after the app settles (idle), or as soon as a window opens or closes, which is what lets a
click that opens a modal dialog be answered while the dialog's nested event loop is running.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from analytics_studio.drive import locators


REPO_ROOT = Path(__file__).resolve().parents[2]
CONTROLLER_CALLS = ("add_field_to_well", "set_visual_type", "add_blank_visual")
ACTION_TIMEOUT_S = 30.0
WAIT_TIMEOUT_S = 10.0
IDLE_QUIET_MS = 100  # UX12.1: was 300; the busy sources in server.py make the shorter tail safe
KEY_NAMES = {
    "enter": "Key_Return", "return": "Key_Return", "escape": "Key_Escape", "esc": "Key_Escape", "tab": "Key_Tab",
    "backtab": "Key_Backtab", "backspace": "Key_Backspace", "delete": "Key_Delete", "space": "Key_Space",
    "up": "Key_Up", "down": "Key_Down", "left": "Key_Left", "right": "Key_Right", "home": "Key_Home",
    "end": "Key_End", "pageup": "Key_PageUp", "pagedown": "Key_PageDown",
}
MODIFIER_NAMES = {"ctrl": "ControlModifier", "control": "ControlModifier", "cmd": "ControlModifier",
                  "shift": "ShiftModifier", "alt": "AltModifier", "option": "AltModifier", "meta": "MetaModifier"}
LEVELS = {"debug": 0, "info": 1, "warning": 2, "error": 3, "critical": 4}


# ----------------------------------------------------------------- helpers

def _describe(obj) -> str | None:
    if obj is None:
        return None
    if hasattr(obj, "metaObject"):
        name = obj.metaObject().className()
        extra = obj.objectName()
        text = locators.widget_text(obj) if hasattr(obj, "isWindow") else locators.qml_text(obj)
        return " ".join(part for part in (name, f"name={extra}" if extra else "", f"text={text[:40]!r}" if text else "")
                        if part)
    return str(obj)


def focus_description(ctx) -> str | None:
    from PySide6.QtWidgets import QApplication

    widget = QApplication.focusWidget()
    if widget is not None:
        return _describe(widget)
    for window in ctx.quick_windows():
        item = window.activeFocusItem()
        if item is not None:
            return _describe(item)
    return None


def _button(name: str):
    from PySide6.QtCore import Qt

    table = {"left": Qt.MouseButton.LeftButton, "right": Qt.MouseButton.RightButton,
             "middle": Qt.MouseButton.MiddleButton}
    if name not in table:
        raise ValueError(f"button must be left, right or middle, not {name!r}")
    return table[name]


def _modifiers(names: list[str]):
    from PySide6.QtCore import Qt

    value = Qt.KeyboardModifier.NoModifier
    for name in names:
        if name.casefold() not in MODIFIER_NAMES:
            raise ValueError(f"unknown modifier {name!r}; use ctrl, shift, alt or meta")
        value |= getattr(Qt.KeyboardModifier, MODIFIER_NAMES[name.casefold()])
    return value


def parse_keys(spec: str) -> list[tuple[Any, Any]]:
    """Turn 'Ctrl+A Delete' into [(key, modifiers), ...]. Each space separated part is one key press."""
    from PySide6.QtCore import Qt

    presses = []
    for chord in spec.split():
        *mods, key_name = chord.split("+")
        modifiers = _modifiers(mods)
        lower = key_name.casefold()
        if lower in KEY_NAMES:
            key = getattr(Qt.Key, KEY_NAMES[lower])
        elif len(key_name) == 1 and key_name.isalpha():
            key = getattr(Qt.Key, f"Key_{key_name.upper()}")
        elif len(key_name) == 1 and key_name.isdigit():
            key = getattr(Qt.Key, f"Key_{key_name}")
        elif lower.startswith("f") and lower[1:].isdigit() and 1 <= int(lower[1:]) <= 12:
            key = getattr(Qt.Key, f"Key_F{int(lower[1:])}")
        else:
            raise ValueError(f"unknown key {key_name!r} in {spec!r}")
        presses.append((key, modifiers))
    if not presses:
        raise ValueError("no keys given")
    return presses


# ----------------------------------------------------------------- settle

def perform(ctx, finish: Callable, inject: Callable[[], None], label: str, extra: dict | None = None) -> None:
    """Run one real-input action, then reply when the app is idle, when a window opens or closes, or on timeout."""
    from PySide6.QtCore import QTimer

    ctx._last_busy  # OI-214: a context that records no activity is an error here, not a busy_s of 0.0
    before = ctx.window_ids()
    before_top = ctx.window_ids(popups=False)
    state = {"injected": False, "error": None, "done": False, "started": None}
    deadline = time.monotonic() + ACTION_TIMEOUT_S

    def run_inject() -> None:
        state["started"] = time.monotonic()
        try:
            inject()
        except Exception as exc:
            state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            ctx.touch()
            state["injected"] = True

    poll = QTimer(ctx.app)
    poll.setInterval(40)

    def check() -> None:
        if state["done"]:
            return
        now = ctx.window_ids()
        opened = [now[key] for key in now.keys() - before.keys()]
        closed = [before[key] for key in before.keys() - now.keys()]
        now_top = ctx.window_ids(popups=False)
        new_top = now_top.keys() - before_top.keys()
        timed_out = time.monotonic() > deadline
        idle = ctx.is_idle(IDLE_QUIET_MS)
        if not (new_top or (before_top.keys() - now_top.keys()) or (state["injected"] and idle) or timed_out):
            return
        state["done"] = True
        poll.stop()
        result = {"action": label, "focus": focus_description(ctx), "opened": opened, "closed": closed,
                  "idle": bool(idle and not timed_out and state["injected"]), "via": "ui",
                  # UX12.1: the app's own time, from the injected input to its last activity (the quiet tail is not counted)
                  "busy_s": round(max(0.0, ctx._last_busy - state["started"]), 3) if state["started"] else 0.0}
        if extra:
            result.update(extra)
        if state["error"]:
            finish(result, error=state["error"], ok=False)
        else:
            finish(result)

    poll.timeout.connect(check)
    QTimer.singleShot(0, run_inject)
    poll.start()


def when_idle(ctx, finish: Callable, action: Callable[[], dict], label: str) -> None:
    """Wait for idle (or the action timeout), then run action() and reply with its result."""
    from PySide6.QtCore import QTimer

    deadline = time.monotonic() + ACTION_TIMEOUT_S
    poll = QTimer(ctx.app)
    poll.setInterval(40)

    def check() -> None:
        if not (ctx.is_idle(IDLE_QUIET_MS) or time.monotonic() > deadline):
            return
        poll.stop()
        try:
            result = action()
        except Exception as exc:
            finish(error=f"{type(exc).__name__}: {exc}", ok=False)
            return
        result.setdefault("action", label)
        finish(result)

    poll.timeout.connect(check)
    poll.start()


# ----------------------------------------------------------------- commands

def cmd_snapshot(ctx, args: dict, finish: Callable) -> None:
    from analytics_studio.drive import snapshot as snap

    result = snap.snapshot(scope=args.get("scope"), findings=args.get("findings", True), all=bool(args.get("all")),
                           as_json=bool(args.get("json")), contrast=bool(args.get("contrast", True)))
    finish(result)


def cmd_click(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtTest import QTest

    target = locators.resolve(args["locator"])
    button = _button(args.get("button", "left"))
    modifiers = _modifiers(args.get("modifiers", []))
    extra: dict[str, Any] = {"target": target.label}
    if not locators.is_enabled(target):
        warning = f"{target.label} is disabled; the click reached it but Qt ignores input to a disabled control"
        ctx.logs.add("warning", "driver", warning)
        extra.update(disabled=True, warning=warning)

    point = _offset_point(target, args.get("offset"))
    if args.get("offset") is not None:
        extra["offset"] = [int(args["offset"][0]), int(args["offset"][1])]

    def inject() -> None:
        if args.get("double"):
            QTest.mouseDClick(target.send_to, button, modifiers, point)
        else:
            QTest.mouseClick(target.send_to, button, modifiers, point)
        if target.kind in ("widget", "item") and args.get("button") == "right":  # UX17.1: a row of an item view also gets its context menu
            _post_context_menu(target.send_to, point)

    perform(ctx, finish, inject, "click", extra)


def _post_context_menu(widget, point) -> None:
    """The window system sends a context menu event after a right click; a test click does not (J-D06b: a column header's
    menu waits for that event). Posted, so a menu's own loop does not run inside the injection."""
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QAbstractScrollArea, QApplication

    if isinstance(widget, QAbstractScrollArea):  # a header or grid takes the event on its viewport, as a real click delivers it
        point = widget.viewport().mapFrom(widget, point)
        widget = widget.viewport()
    QApplication.postEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, widget.mapToGlobal(point)))


def _offset_point(target, offset):
    """The point to send input to: the target's default point, or `offset` (x, y) from the target's own top-left corner."""
    from PySide6.QtCore import QPoint

    if offset is None:
        return target.send_point
    if not isinstance(offset, (list, tuple)) or len(offset) != 2:
        raise ValueError(f"offset must be [x, y] in the target's coordinates, not {offset!r}")
    x, y = int(offset[0]), int(offset[1])
    if target.kind in ("widget", "window"):  # the target's own top-left is the origin of send_to
        return QPoint(x, y)
    if target.kind == "qml":  # send_to is the QQuickWindow; the item's top-left is its scene rectangle's
        return QPoint(target.rect.x() + x, target.rect.y() + y)
    raise ValueError(f"offset works on widget, window and QML targets, not on a {target.kind} target")


def cmd_hover(ctx, args: dict, finish: Callable) -> None:
    """Move the mouse over the target (optionally at `offset` x, y in its coordinates) without pressing a button."""
    from PySide6.QtCore import QCoreApplication, QPoint
    from PySide6.QtTest import QTest

    target = locators.resolve(args["locator"])
    point = _offset_point(target, args.get("offset"))

    def inject() -> None:
        # Qt sends no move event when the cursor is already at the point (a hover over a new item would be lost), so the
        # mouse first steps one pixel aside, then onto the point
        QTest.mouseMove(target.send_to, QPoint(point.x() - 1, point.y()))
        QCoreApplication.processEvents()
        QTest.mouseMove(target.send_to, point)
        QCoreApplication.processEvents()

    extra: dict[str, Any] = {"target": target.label}
    if args.get("offset") is not None:
        extra["offset"] = [int(args["offset"][0]), int(args["offset"][1])]
    perform(ctx, finish, inject, "hover", extra)


def cmd_type(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    target = locators.resolve(args["locator"])
    text = str(args["text"])
    clear = bool(args.get("clear"))

    def inject() -> None:
        QTest.mouseClick(target.send_to, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target.send_point)
        if clear:
            QTest.keyClick(target.send_to, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(target.send_to, Qt.Key.Key_Delete)
        if isinstance(target.send_to, QWidget):
            QTest.keyClicks(target.send_to, text)
        else:
            for character in text:
                QTest.keyClick(target.send_to, character)
                QCoreApplication.processEvents()

    perform(ctx, finish, inject, "type", {"target": target.label, "chars": len(text)})


def cmd_key(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    presses = parse_keys(str(args["keys"]))
    on = args.get("on")
    target = locators.resolve(on) if on else None

    def inject() -> None:
        if target is not None:
            if target.kind == "qml":
                target.obj.forceActiveFocus()
            elif target.kind == "widget":
                target.obj.setFocus(Qt.FocusReason.OtherFocusReason)
        receiver = QApplication.focusWidget()
        # UX9.3 B3: a widget the caller named gets the key even when its window is not the active one (the Power Query editor loses
        # activation after a ribbon menu closes: focusWidget() is then None and the key went to the main window)
        if target is not None and target.kind == "widget" and (
            receiver is None or not (receiver is target.obj or target.obj.isAncestorOf(receiver))
        ):
            receiver = target.obj
        if receiver is None:
            receiver = next(iter(ctx.quick_windows()), None)
        if receiver is None:
            raise RuntimeError("no focused widget or window to receive the key")
        # OI-154: a QML Shortcut fires only in the active window, and offscreen nobody activates it
        if receiver in ctx.quick_windows() and not receiver.isActive():
            receiver.requestActivate()
            QCoreApplication.processEvents()
        for key, modifiers in presses:
            QTest.keyClick(receiver, key, modifiers)

    perform(ctx, finish, inject, "key", {"keys": args["keys"], "target": target.label if target else None})


def cmd_drag(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    source = locators.resolve(args["from"])
    destination = locators.resolve(args["to"])

    def inject() -> None:
        start = source.send_point
        global_end = destination.send_to.mapToGlobal(destination.send_point)
        end = source.send_to.mapFromGlobal(global_end)
        left = Qt.MouseButton.LeftButton
        none = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(source.send_to, left, none, start)
        for step in range(1, 6):
            fraction = step / 5
            point = QPoint(round(start.x() + (end.x() - start.x()) * fraction),
                           round(start.y() + (end.y() - start.y()) * fraction))
            QTest.mouseMove(source.send_to, point)
        QTest.mouseRelease(source.send_to, left, none, end)

    perform(ctx, finish, inject, "drag", {"from": source.label, "to": destination.label})


def cmd_scroll(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QPointF, QPoint, Qt
    from PySide6.QtGui import QCursor, QWheelEvent
    from PySide6.QtWidgets import QApplication

    target = locators.resolve(args["locator"])
    dy = int(args.get("dy", -120))
    dx = int(args.get("dx", 0))

    def inject() -> None:
        local = QPointF(target.send_point)
        glob = QPointF(target.send_to.mapToGlobal(target.send_point)) if hasattr(target.send_to, "mapToGlobal") \
            else QPointF(QCursor.pos())
        event = QWheelEvent(local, glob, QPoint(0, 0), QPoint(dx, dy), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(target.send_to, event)

    perform(ctx, finish, inject, "scroll", {"target": target.label, "via": "wheel event (QTest has no wheel)"})


def cmd_shot(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QRect

    path = Path(str(args["path"])).expanduser()
    if not path.is_absolute():
        path = Path(str(args.get("cwd", "."))) / path
    path = path.resolve()
    if path.is_relative_to(REPO_ROOT):
        raise ValueError(f"screenshots may not be written inside the repository: {path}")
    locator = args.get("target")

    def action() -> dict:
        if locator:
            target = locators.resolve(locator)
            if target.kind == "qml":
                image = target.window.grabWindow().copy(QRect(target.rect))
            elif target.kind == "window" and hasattr(target.obj, "grabWindow"):
                image = target.obj.grabWindow()
            elif target.kind == "tab":
                image = target.window.grab(target.rect).toImage()
            else:
                image = target.obj.grab().toImage()
            label = target.label
        else:
            window = ctx.main_window()
            image = window.grabWindow() if hasattr(window, "grabWindow") else window.grab().toImage()
            label = "window"
        if image.isNull() or image.width() == 0:
            raise RuntimeError("the grab is empty; the target is not on screen")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(path), "PNG"):
            raise RuntimeError(f"could not write {path}")
        return {"path": str(path), "width": image.width(), "height": image.height(), "target": label, "via": "grab"}

    when_idle(ctx, finish, action, "shot")


def cmd_wait(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QTimer

    what = args["what"]
    locator = args.get("locator")
    timeout = float(args.get("timeout", WAIT_TIMEOUT_S))
    started_wall = time.time()
    started = time.monotonic()
    loc = locators.parse(locator) if locator and what != "log" else None

    def satisfied() -> bool:
        if what == "idle":
            return ctx.is_idle(IDLE_QUIET_MS)
        if what == "log":
            return any(entry["ts"] >= started_wall and str(locator) in entry["text"] for entry in ctx.logs.entries())
        if loc is None:
            raise ValueError(f"wait {what} needs a locator")
        found = locators.matches(locator, loc)
        if what == "visible":
            return bool(found)
        if what == "enabled":
            return bool(found) and all(t.obj.isEnabled() for t in found)
        if what == "gone":
            return not found
        raise ValueError(f"wait what must be idle, visible, enabled, gone or log, not {what!r}")

    poll = QTimer(ctx.app)
    poll.setInterval(50)

    def check() -> None:
        try:
            done = satisfied()
        except Exception as exc:
            poll.stop()
            finish(error=f"{type(exc).__name__}: {exc}", ok=False)
            return
        if done:
            poll.stop()
            finish({"waited": what, "target": locator, "seconds": round(time.monotonic() - started, 2),
                    "observed": ctx.observed_for_idle() if what == "idle" else None})
        elif time.monotonic() - started > timeout:
            poll.stop()
            finish(error=f"timed out after {timeout:g} s waiting for {what} {locator or ''}".strip(), ok=False,
                   candidates=ctx.observed_for_idle() if what == "idle" else [])

    poll.timeout.connect(check)
    poll.start()


def cmd_logs(ctx, args: dict, finish: Callable) -> None:
    since = args.get("since")
    level = args.get("level")
    minimum = LEVELS.get(level, 0) if level else 0
    rows = [entry for entry in ctx.logs.entries()
            if (since is None or entry["ts"] >= float(since)) and LEVELS.get(entry["level"], 1) >= minimum]
    finish({"entries": rows, "count": len(rows)})


def cmd_files(ctx, args: dict, finish: Callable) -> None:
    paths = [str(p) for p in args.get("paths", [])]
    ctx.file_queue.extend(paths)
    finish({"queued": paths, "waiting": len(ctx.file_queue)})


def cmd_call(ctx, args: dict, finish: Callable) -> None:
    name = args["name"]
    if name not in CONTROLLER_CALLS:
        raise ValueError(f"call allows only {', '.join(CONTROLLER_CALLS)}, not {name!r}")
    call_args = args.get("args") or {}
    method = getattr(ctx.controller, name)
    ctx.logs.add("info", "journey", f"call {name} {call_args} via=controller (not UI)")

    def inject() -> None:
        if isinstance(call_args, dict):
            result = method(**call_args)
        else:
            result = method(*call_args)
        ctx.last_call_result = result

    perform(ctx, finish, inject, f"call {name}", {"via": "controller (not UI)"})


def cmd_stop(ctx, args: dict, finish: Callable) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    finish({"stopping": True})

    def quit_app() -> None:
        for widget in QApplication.topLevelWidgets():
            widget.close()
        for window in ctx.quick_windows():
            window.close()
        QApplication.instance().quit()

    QTimer.singleShot(100, quit_app)


def cmd_trace(ctx, args: dict, finish: Callable) -> None:
    """Counts and seconds since the last `trace` (tools/large_timing.py); {"on": False} without STUDIO_DRIVE_TRACE."""
    from analytics_studio.drive import trace

    finish(trace.take(ctx.main_window()))


def cmd_resize(ctx, args: dict, finish: Callable) -> None:
    """Resize the main window, or the window named by a `window=<title>` locator. Drive mode only."""
    width = int(args["width"])
    height = int(args["height"])
    if width < 100 or height < 100:
        raise ValueError(f"a window cannot be smaller than 100x100 (asked for {width}x{height})")
    locator = args.get("target")

    def action() -> dict:
        if locator:
            target = locators.resolve(locator)
            window, label = target.window, target.label
        else:
            window, label = ctx.main_window(), "main window"
        window.resize(width, height)
        return {"target": label, "width": width, "height": height, "via": "resize"}

    when_idle(ctx, finish, action, "resize")


def cmd_pq_state(ctx, args: dict, finish: Callable) -> None:
    """READ-ONLY (UX17.1): what the open Power Query editor shows: columns with type, preview cells, applied steps, formula bar, count label.

    Changes nothing in the app. Cells are the model's raw values as text (None -> null, errors -> their text); at most `max_rows` rows.
    """
    from PySide6.QtWidgets import QApplication

    max_rows = int(args.get("max_rows") or 200)

    def read() -> dict:
        dialog = None
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() and widget.objectName() == "powerQueryEditorDialog":
                dialog = widget
                break
        if dialog is None:
            return {"open": False}
        model = dialog.preview.model()
        headers = list(getattr(model, "_headers", []))
        types = dict(getattr(model, "_column_types", {}))
        raw_rows = list(getattr(model, "_rows", []))[:max_rows]
        if args.get("full") and dialog.step_list.currentRow() in (-1, dialog.step_list.count() - 1):  # the cached full result (the model holds only its first 100 rows)
            candidate = getattr(dialog, "_preview_candidate", None)
            if candidate is not None and list(candidate.headers) == headers:
                raw_rows = dialog._shown_rows(list(candidate.rows)[:max_rows])
        rows = []
        for record in raw_rows:
            row = []
            for name in headers:
                value = record.get(name, "")
                kind = type(value).__name__
                row.append({"t": kind, "v": None if value is None else str(value)})
            rows.append(row)
        steps = [dialog.step_list.item(i).text() for i in range(dialog.step_list.count())] if dialog.step_list.isVisible() else []
        current = dialog.step_list.currentRow() if dialog.step_list.isVisible() else -1
        return {"open": True, "headers": headers, "types": [types.get(name, "") for name in headers], "rows": rows,
                "row_count": int(model.rowCount()), "steps": steps, "current_step": current,
                "formula": dialog.formula_bar.text(), "formula_visible": bool(dialog.formula_bar_row.isVisible()),
                "count_label": dialog.count_label.text(), "title": dialog.windowTitle(),
                "col_x": [int(dialog.preview.columnViewportPosition(i)) for i in range(len(headers))],
                "col_w": [int(dialog.preview.columnWidth(i)) for i in range(len(headers))],
                "viewport_w": int(dialog.preview.viewport().width()),
                "error_text": dialog.error_label.text() if dialog.error_label.isVisible() else "",
                "steps_visible": bool(dialog.step_list.isVisible()),
                "settings_pane_visible": bool(dialog.settings_steps_pane.isVisible()),
                "preview_visible": bool(dialog.preview.isVisible()),
                "quality_visible": bool(getattr(dialog.preview_header, "_show_quality", False)),
                "profile_visible": bool(getattr(dialog.preview_header, "_show_distribution", False)),
                "queries": [dialog.query_list.item(i).text() for i in range(dialog.query_list.count())],
                "query_name": dialog.query_name_edit.text(),
                "formula_editable": bool(dialog.formula_bar.isEnabled()), "formula_hint": dialog.formula_bar.placeholderText(),
                "selected_columns": list(dialog._selected_preview_columns())}

    when_idle(ctx, finish, read, "pq_state")


COMMANDS: dict[str, Callable[..., None]] = {
    "snapshot": cmd_snapshot, "click": cmd_click, "hover": cmd_hover, "type": cmd_type, "key": cmd_key, "drag": cmd_drag,
    "scroll": cmd_scroll, "shot": cmd_shot, "wait": cmd_wait, "logs": cmd_logs, "files": cmd_files,
    "call": cmd_call, "stop": cmd_stop, "resize": cmd_resize, "trace": cmd_trace, "pq_state": cmd_pq_state,
}
