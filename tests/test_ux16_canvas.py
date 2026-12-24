"""UX16.4: canvas rows (OI-314 text box flush before a Format switch or a view switch, and the rows after it).

The real app offscreen with real key and mouse events. Expected values are the typed text itself (plain fact).
Pictures go to UX16_4_PNG_DIR.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import test_ux8_tooltip_pages as ux85
import test_ux16_typing as typing_

PNG_DIR = Path(os.environ.get("UX16_4_PNG_DIR") or Path(tempfile.gettempdir()) / "ux16_4_png")
NONE = Qt.KeyboardModifier.NoModifier


def _shot(win, name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


@pytest.mark.parametrize("switch", ["visualPropertyToggle_show_data_labels", "visualPropertyToggle_show_legend"])
def test_oi314_a_format_switch_while_typing_keeps_the_text(tmp_path: Path, switch: str) -> None:
    controller, win, box = typing_._setup(tmp_path)
    try:
        for tab_name in ("visualTab_format", "formatTabGeneral"):
            tab = next(i for i in ux85._items(win.window.contentItem()) if i.objectName() == tab_name and i.isVisible())
            QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(tab, 0.5, 0.5))
            win.settle(0.4)
        typing_._type_in_box(win, box, typing_.TYPED)
        item = next((i for i in ux85._items(win.window.contentItem()) if i.objectName() == switch and i.isVisible()), None)
        assert item is not None, f"no visible {switch}"
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(item, 0.5, 0.5))
        win.settle(0.6)
        assert typing_._notes(controller).get("text") == typing_.TYPED
        live = typing_._live_box(win)
        assert live is not None and live.property("text") == typing_.TYPED
        _shot(win, f"oi314_{switch.rsplit('_', 1)[-1]}")
    finally:
        win.close()


def test_oi314_a_switch_to_data_view_writes_the_text(tmp_path: Path) -> None:
    controller, win, box = typing_._setup(tmp_path)
    try:
        typing_._type_in_box(win, box, typing_.TYPED)
        controller.setCurrentView("Data")
        win.settle(0.4)
        assert typing_._notes(controller).get("text") == typing_.TYPED
    finally:
        win.close()
