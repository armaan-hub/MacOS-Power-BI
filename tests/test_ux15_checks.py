"""UX15.1: checks that did not check."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QWidget  # noqa: E402

from analytics_studio.drive import actions, server  # noqa: E402
from tests.test_ux12_marks import FLAT, QML  # noqa: E402

SHOTS = Path(os.environ.get("UX15_SHOT_DIR") or Path(__file__).resolve().parents[2] / "ux15_shots" / "ux15_1_png")


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def driver_ctx():
    qt = app()
    ctx = SimpleNamespace(app=qt, window_ids=lambda popups=True: {}, quick_windows=lambda: [], _last_busy=time.monotonic(),
                          _last_tick=time.monotonic(), _keep=[])
    ctx.touch = lambda: setattr(ctx, "_last_busy", time.monotonic())
    ctx.is_idle = lambda quiet_ms: (time.monotonic() >= getattr(ctx, "_typeahead_until", 0.0)
                                    and time.monotonic() - ctx._last_busy >= quiet_ms / 1000)
    return ctx


def performed(ctx, inject) -> dict:
    got: list[dict] = []
    actions.perform(ctx, lambda result, **kwargs: got.append(result), inject, "key")
    deadline = time.monotonic() + 10
    while not got and time.monotonic() < deadline:
        ctx.app.processEvents()
        time.sleep(0.005)
    assert got, "no reply"
    return got[0]


def test_a_context_that_records_no_activity_is_an_error_not_a_busy_time_of_zero():
    ctx = driver_ctx()
    del ctx._last_busy
    with pytest.raises(AttributeError):
        actions.perform(ctx, lambda result, **kwargs: None, lambda: None, "click")


@pytest.mark.parametrize("key,text,opens", [
    (Qt.Key.Key_A, "a", True), (Qt.Key.Key_Return, "\r", False), (Qt.Key.Key_Down, "", False), (Qt.Key.Key_Left, "", False),
])
def test_only_a_key_that_types_a_character_opens_the_type_ahead_wait(key, text, opens):
    qt, owner = app(), SimpleNamespace(app=app(), _keep=[], _last_busy=0.0, _typeahead_until=0.0)
    server.DriveServer._install_activity_filter(owner)
    combo = QComboBox()
    try:
        qt.sendEvent(combo, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text))
        assert (owner._typeahead_until > time.monotonic()) is opens
    finally:
        qt.removeEventFilter(owner._keep[-1])


def test_a_stray_repaint_during_the_type_ahead_wait_adds_to_busy_s():
    """OI-214 (d), measured: the activity filter counts a paint as activity, so a repaint 0.3 s into the wait is in busy_s."""
    ctx = driver_ctx()
    widget = QWidget()
    widget.resize(100, 100)
    widget.show()
    server.DriveServer._install_activity_filter(ctx)
    try:
        def busy(repaint: bool) -> float:
            def inject() -> None:
                ctx._typeahead_until = time.monotonic() + 0.4
                if repaint:
                    QTimer.singleShot(300, widget.update)

            for _ in range(20):
                ctx.app.processEvents()
                time.sleep(0.005)
            return performed(ctx, inject)["busy_s"]

        quiet, stray = busy(False), busy(True)
        print(f"[measured] busy_s without a stray repaint {quiet:.3f} s, with one at +0.3 s {stray:.3f} s")
        assert quiet < 0.1 and 0.28 <= stray < 0.45
    finally:
        ctx.app.removeEventFilter(ctx._keep[-1])
        widget.close()


def test_a_marker_or_line_piece_at_no_real_point_is_not_a_mark():
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlExpression
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest

    app()
    view = QQuickView()
    view.setSource(QUrl.fromLocalFile(str(QML / "ChartCard.qml")))
    card = view.rootObject()
    card.setProperty("width", 640)
    card.setProperty("height", 400)
    card.setProperty("chartType", "line")
    card.setProperty("series", FLAT)
    view.show()
    QTest.qWait(300)

    def marks(call: str) -> int:
        before = int(card.property("lastMarkCount"))
        expression = QQmlExpression(view.rootContext(), card, call)
        expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return int(card.property("lastMarkCount")) - before

    try:
        assert marks("noteDot(10, 10, 3)") == 1 and marks("noteDot(10, NaN, 3)") == 0
        assert marks("noteLine(0, 5, 10, 5, 2.5)") == 1
        assert marks("noteLine(0, 5, 0, 5, 2.5)") == 0 and marks("noteLine(0, NaN, 10, 5, 2.5)") == 0
    finally:
        view.close()
        view.deleteLater()
