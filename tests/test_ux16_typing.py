"""UX16.1: typing in a canvas text box (OI-288) and the canvas shortcuts while a text editor has the focus.

The real app offscreen with real key and mouse events. Expected values are the typed text itself (plain fact).
Pictures go to UX16_1_PNG_DIR.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

import test_ux6_analytics as ux6
import test_ux8_tooltip_pages as ux85
from analytics_studio.controller import StudioController
from test_ux10_report_canvas import _column, _controller

PNG_DIR = Path(os.environ.get("UX16_1_PNG_DIR") or Path(tempfile.gettempdir()) / "ux16_1_png")
TYPED = "Quarterly total, East 2026"
NONE = Qt.KeyboardModifier.NoModifier
CMD = Qt.KeyboardModifier.ControlModifier  # Qt maps Cmd on macOS and Ctrl elsewhere to ControlModifier


def _shot(win: "ux85._Win", name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


def _setup(tmp_path: Path):
    controller = _controller(tmp_path, [("North", "Gadget", 3), ("South", "Widget", 5), ("East", "Gadget", 7)])
    _column(controller, "by region")
    controller.add_visual("text_box", "Notes", 500, 20, 300, 140)
    controller.selectVisual("Notes")
    win = ux85._Win(controller)
    box = next(i for i in ux85._items(win.window.contentItem()) if i.objectName().startswith("reportTextInput_") and i.isVisible())
    return controller, win, box


def _click_into(win, box) -> None:
    QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(box, 0.5, 0.5))
    win.settle(0.3)


def _live_box(win):
    """The box as it is now (a rebuilt visual would be a new item)."""
    return next((i for i in ux85._items(win.window.contentItem()) if i.objectName().startswith("reportTextInput_") and i.isVisible()), None)


def _titles(controller) -> list[str]:
    return [v["title"] for v in controller.activeVisualObjects]


def _saved_text(controller, tmp_path: Path, name: str = "typed.npa") -> str:
    assert controller._save_to(tmp_path / name), controller.statusMessage
    report = json.loads((tmp_path / name).read_text(encoding="utf-8"))["report"]
    return next(v.get("text") for p in report["pages"] for v in p["visuals"] if v.get("type") == "text_box")


def test_typing_into_a_new_text_box_keeps_every_key_and_the_focus(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)  # replace the starting "Type here..." text
        win.settle(0.1)
        for n, char in enumerate(TYPED, start=1):
            QTest.keyClick(win.window, char)
            win.settle(0.05)
            live = _live_box(win)
            assert live is not None and live.property("activeFocus"), f"the focus is gone after key {n} ({char!r})"
            assert live.property("text") == TYPED[:n], f"after key {n}: {live.property('text')!r}"
        assert len(TYPED) == 26  # the brief says 25; the text has 26 characters
        assert _live_box(win).property("text") == TYPED
        assert _titles(controller) == ["by region", "Notes"]
        _shot(win, "typed_every_key")
    finally:
        win.close()


def test_backspace_and_delete_in_the_box_edit_text_and_never_remove_the_visual(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        for char in TYPED:
            QTest.keyClick(win.window, char)
        win.settle(0.2)
        QTest.keyClick(win.window, Qt.Key.Key_Backspace)
        win.settle(0.2)
        assert _live_box(win).property("text") == TYPED[:-1] and _live_box(win).property("activeFocus")
        QTest.keyClick(win.window, Qt.Key.Key_Left)
        QTest.keyClick(win.window, Qt.Key.Key_Delete)  # removes the character after the cursor: the last one
        win.settle(0.2)
        assert _live_box(win).property("text") == TYPED[:-2]
        assert _titles(controller) == ["by region", "Notes"]
        _shot(win, "backspace_delete")
    finally:
        win.close()


def test_cmd_a_in_the_box_selects_its_text_and_not_the_visuals(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        for char in "abc":
            QTest.keyClick(win.window, char)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        win.settle(0.2)
        live = _live_box(win)
        assert live.property("selectedText") == live.property("text"), live.property("selectedText")
        assert list(controller.selectedVisualIds) == [next(v["id"] for v in controller.activeVisualObjects if v["title"] == "Notes")]
        QTest.keyClick(win.window, "k")
        assert _live_box(win).property("text") == "k"
        assert _titles(controller) == ["by region", "Notes"]
    finally:
        win.close()


@pytest.mark.parametrize("combo", ["cut", "copy", "paste"])
def test_cut_copy_paste_keys_in_the_box_are_the_boxs_own(tmp_path: Path, combo: str) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        for char in "abc":
            QTest.keyClick(win.window, char)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        key = {"cut": Qt.Key.Key_X, "copy": Qt.Key.Key_C, "paste": Qt.Key.Key_V}[combo]
        QTest.keyClick(win.window, key, CMD)
        win.settle(0.3)
        assert _titles(controller) == ["by region", "Notes"], f"{combo} acted on the visual: {_titles(controller)}"
        if combo == "cut":
            assert _live_box(win).property("text") == ""
        else:
            assert _live_box(win).property("text") == "abc"
    finally:
        win.close()


def test_arrow_keys_in_the_box_move_the_cursor_not_the_visual(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        before = {v["title"]: (v["x"], v["y"]) for v in controller.activeVisualObjects}
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            QTest.keyClick(win.window, key)
        win.settle(0.2)
        assert {v["title"]: (v["x"], v["y"]) for v in controller.activeVisualObjects} == before
    finally:
        win.close()


def test_the_text_is_kept_when_the_box_loses_the_focus_and_after_save(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        for char in TYPED:
            QTest.keyClick(win.window, char)
        win.settle(0.2)
        # click away: on the other visual
        other = win.find("chartCard_by region")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(other, 0.5, 0.04))
        win.settle(0.6)
        notes = next(v for v in controller.activeVisualObjects if v["title"] == "Notes")
        assert notes["text"] == TYPED, notes
        assert _live_box(win).property("text") == TYPED
        assert _saved_text(controller, tmp_path) == TYPED
        _shot(win, "typed_then_click_away")
    finally:
        win.close()


def test_save_while_the_box_still_has_the_focus_keeps_the_text(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        target = tmp_path / "cmd_s.npa"
        assert controller._save_to(target), controller.statusMessage
        controller._project_path = target
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        for char in TYPED:
            QTest.keyClick(win.window, char)
        win.settle(0.2)
        assert _live_box(win).property("activeFocus")
        QTest.keyClick(win.window, Qt.Key.Key_S, CMD)  # a shortcut of the window, the focus is still in the box
        win.settle(0.5)
        report = json.loads(target.read_text(encoding="utf-8"))["report"]
        assert next(v.get("text") for p in report["pages"] for v in p["visuals"] if v.get("type") == "text_box") == TYPED
    finally:
        win.close()


def test_undo_after_typing_removes_the_text_before_the_visual(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _click_into(win, box)
        QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
        for char in TYPED:
            QTest.keyClick(win.window, char)
        win.settle(0.2)
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(win.find("chartCard_by region"), 0.5, 0.04))
        win.settle(0.6)
        assert next(v for v in controller.activeVisualObjects if v["title"] == "Notes")["text"] == TYPED
        win.click("undoButton")
        win.settle(0.4)
        assert _titles(controller) == ["by region", "Notes"], "Undo removed the visual before the text"
        assert next(v for v in controller.activeVisualObjects if v["title"] == "Notes").get("text") != TYPED
        win.click("redoButton")
        assert next(v for v in controller.activeVisualObjects if v["title"] == "Notes")["text"] == TYPED
    finally:
        win.close()


def test_a_text_box_saved_by_the_fix37_code_opens_with_the_same_text() -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "ux16_text_box_fix37.npa"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    boxes = [v for p in data["report"]["pages"] for v in p["visuals"] if v.get("type") == "text_box"]
    assert [b["text"] for b in boxes] == [TYPED]
    import tempfile as _tf

    with _tf.TemporaryDirectory() as tmp:
        controller = StudioController(ux6._app(), QSettings(str(Path(tmp) / "u.ini"), QSettings.Format.IniFormat))
        warned: list[str] = []  # the fixture's table file is not on this machine: the app warns, the test records it
        with mock.patch.object(QMessageBox, "warning", lambda *a, **k: warned.append(str(a[2:]))):
            assert controller.open_project_path(fixture), controller.statusMessage
        win = ux85._Win(controller)
        try:
            assert _live_box(win).property("text") == TYPED
            assert [v["text"] for v in controller.activeVisualObjects if v["type"] == "text_box"] == [TYPED]
        finally:
            win.close()


# ---- UX16.1 round 2: every path that ends the editing without a focus-out commits first -------------------------------

def _type_in_box(win, box, text: str) -> None:
    _click_into(win, box)
    QTest.keyClick(win.window, Qt.Key.Key_A, CMD)
    for char in text:
        QTest.keyClick(win.window, char)
    win.settle(0.2)
    live = _live_box(win)
    assert live.property("activeFocus") and live.property("text") == text


def _box_text_in_model(controller, page_index: int = 0) -> str:
    page = controller._project["report"]["pages"][page_index]
    return next(v.get("text") for v in page["visuals"] if v.get("type") == "text_box")


def test_a_page_tab_click_while_typing_keeps_the_text(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        controller.add_page()
        controller.setActivePage(0)
        win.settle(0.4)
        box = _live_box(win)
        _type_in_box(win, box, TYPED)
        tab = win.find("reportPageTab_Page 2")
        assert tab is not None, "no second page tab"
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(tab))
        win.settle(0.5)
        assert controller._active_page_id == controller._project["report"]["pages"][1]["id"]
        tab1 = win.find("reportPageTab_Overview")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(tab1))
        win.settle(0.5)
        assert _box_text_in_model(controller) == TYPED
        assert _live_box(win).property("text") == TYPED
        _shot(win, "typed_then_page_tab")
    finally:
        win.close()


@pytest.mark.parametrize("path", ["add_page", "duplicate_page", "delete_page", "save_as_save", "confirm_close"])
def test_page_and_history_commands_commit_the_box_first(tmp_path: Path, path: str) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        if path in ("delete_page", "duplicate_page"):
            controller.add_page()
            controller.setActivePage(0)
            win.settle(0.4)
            box = _live_box(win)
        _type_in_box(win, box, TYPED)
        first_id = controller._project["report"]["pages"][0]["id"]
        with mock.patch.object(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard):
            if path == "add_page":
                controller.add_page()
            elif path == "duplicate_page":
                controller.duplicate_page(first_id)
            elif path == "delete_page":
                controller.delete_page(controller._project["report"]["pages"][1]["id"])
            elif path == "save_as_save":
                assert controller._save_to(tmp_path / "x.npa")
            else:
                controller.confirmClose()
        win.settle(0.3)
        first = next(p for p in controller._project["report"]["pages"] if p["id"] == first_id)
        assert next(v.get("text") for v in first["visuals"] if v.get("type") == "text_box") == TYPED
    finally:
        win.close()


@pytest.mark.parametrize("how", ["cmd_q", "window_close"])
def test_quit_and_window_close_commit_the_box_before_the_unsaved_check(tmp_path: Path, how: str) -> None:
    controller, win, box = _setup(tmp_path)
    target = tmp_path / f"{how}.npa"
    asked: list[str] = []
    try:
        assert controller._save_to(target), controller.statusMessage
        controller._project_path = target
        controller._dirty = False  # nothing changed yet: the typing alone must make the app ask
        _type_in_box(win, box, TYPED)

        def _question(*args, **kwargs):
            asked.append(_box_text_in_model(controller))  # what the model holds at the moment the app asks
            return QMessageBox.StandardButton.Save

        quit_calls: list[int] = []
        with mock.patch.object(QMessageBox, "question", _question), mock.patch(
            "analytics_studio.controller.QApplication.quit", lambda *a, **k: quit_calls.append(1)
        ):
            if how == "cmd_q":
                # the offscreen platform has no key bound to StandardKey.Quit (macOS: Cmd+Q): bind the app's own quit shortcut
                # to the Qt Cmd/Ctrl+Q key here, then press the key; the handler that runs is the app's own
                shortcut = win.popup("quitShortcut")
                assert shortcut is not None
                shortcut.setProperty("sequences", ["Ctrl+Q"])
                QTest.keyClick(win.window, Qt.Key.Key_Q, CMD)
                win.settle(0.5)
            else:
                win.window.close()
                win.settle(0.5)
        assert asked == [TYPED], f"the app did not ask, or asked before the text was written: {asked}"
        report = json.loads(target.read_text(encoding="utf-8"))["report"]
        assert next(v.get("text") for p in report["pages"] for v in p["visuals"] if v.get("type") == "text_box") == TYPED
    finally:
        win.close()
def test_two_text_boxes_the_first_keeps_its_text_when_the_second_is_clicked(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        controller.add_visual("text_box", "Notes B", 500, 200, 300, 140)
        win.settle(0.5)
        boxes = [i for i in ux85._items(win.window.contentItem()) if i.objectName().startswith("reportTextInput_") and i.isVisible()]
        assert len(boxes) == 2, boxes
        first, second = sorted(boxes, key=lambda i: win.point(i).y())
        second_name = second.objectName()
        _type_in_box(win, first, "first box text")
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(second, 0.5, 0.5))
        win.settle(0.4)
        texts = {v["title"]: v.get("text") for v in controller._active_page()["visuals"] if v.get("type") == "text_box"}
        second = next(i for i in ux85._items(win.window.contentItem()) if i.objectName() == second_name and i.isVisible())
        focus_after_first_click = bool(second.property("activeFocus"))
        assert texts["Notes"] == "first box text", texts
        QTest.keyClick(win.window, "D")
        win.settle(0.3)
        live_second = next(i for i in ux85._items(win.window.contentItem()) if i.objectName() == second_name and i.isVisible())
        assert focus_after_first_click, "the first click on the second box only selected it (no focus)"
        assert "D" in live_second.property("text"), live_second.property("text")
    finally:
        win.close()


def _drag(win, start, dx: int, dy: int) -> None:
    QTest.mousePress(win.window, Qt.MouseButton.LeftButton, NONE, start)
    for step in range(1, 9):
        QTest.mouseMove(win.window, start + QPoint(dx * step // 8, dy * step // 8), 20)
        win.settle(0.05)
    QTest.mouseRelease(win.window, Qt.MouseButton.LeftButton, NONE, start + QPoint(dx, dy))
    win.settle(0.6)


def _notes(controller) -> dict:
    return next(v for v in controller._active_page()["visuals"] if v.get("title") == "Notes")


@pytest.mark.parametrize("how", ["resize", "move"])
def test_resizing_or_dragging_the_box_while_typing_keeps_the_text(tmp_path: Path, how: str) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        _type_in_box(win, box, TYPED)
        visual_id = str(_notes(controller)["id"])
        before = {key: _notes(controller)[key] for key in ("x", "y", "width", "height")}
        if how == "resize":
            handle = win.find(f"visualResizeHandle_{visual_id}")
            assert handle is not None and handle.isVisible()
            _drag(win, win.point(handle, 0.5, 0.5), 60, 40)
        else:
            outline = win.find(f"reportTextBox_{visual_id}")
            _drag(win, win.point(outline, 0.5, 0.0) + QPoint(0, 2), 60, 80)  # the 4 px margin around the text
        after = {key: _notes(controller)[key] for key in before}
        assert after != before, f"the {how} did not happen"
        assert _box_text_in_model(controller) == TYPED
        assert _live_box(win).property("text") == TYPED
        _shot(win, f"typed_then_{how}")
    finally:
        win.close()


def test_the_ribbon_text_box_button_while_typing_keeps_the_text(tmp_path: Path, capfd, caplog) -> None:
    from PySide6.QtCore import qInstallMessageHandler

    messages: list[str] = []
    controller, win, box = _setup(tmp_path)
    previous = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
    try:
        _type_in_box(win, box, TYPED)
        button = next((i for i in ux85._items(win.window.contentItem())
                       if i.isVisible() and i.property("commandId") == "insert.textBox"), None)
        assert button is not None, "no visible ribbon Text box button"
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, NONE, win.point(button, 0.5, 0.5))
        win.settle(0.8)
        assert len([v for v in controller._active_page()["visuals"] if v.get("type") == "text_box"]) == 2
        assert _notes(controller).get("text") == TYPED
        assert not [m for m in messages if "ReferenceError" in m], messages
        assert "ReferenceError" not in capfd.readouterr().err + caplog.text
        controller.undo()  # the new box is a step of its own: the text stays
        win.settle(0.5)
        assert [v.get("text") for v in controller._active_page()["visuals"] if v.get("type") == "text_box"] == [TYPED]
    finally:
        qInstallMessageHandler(previous)
        win.close()


@pytest.mark.parametrize("path", ["add_visual", "resize", "move", "bookmark", "drill_back"])
def test_a_model_change_from_code_commits_the_box_first(tmp_path: Path, path: str) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        bookmark = controller.addBookmark() if path == "bookmark" else None
        _type_in_box(win, box, TYPED)
        visual_id = str(_notes(controller)["id"])
        asked: list[int] = []
        controller.commitTextEditsRequested.connect(lambda: asked.append(1))
        if path == "add_visual":
            controller.add_visual("shape", "rectangle", 10, 10, 100, 100)
        elif path == "resize":
            controller.resize_visual(visual_id, 320, 160)
        elif path == "move":
            controller.move_visual(visual_id, 420, 60)
        elif path == "bookmark":
            controller.applyBookmark(str(controller._project["report"]["bookmarks"][0]["id"]))
        else:
            controller.drillThroughBack()
        win.settle(0.5)
        assert asked, "the box was not asked to write its text"
        assert _notes(controller).get("text") == TYPED
    finally:
        win.close()


def test_an_untouched_box_adds_no_undo_step(tmp_path: Path) -> None:
    controller, win, box = _setup(tmp_path)
    try:
        controller.clearHistory() if hasattr(controller, "clearHistory") else controller._reset_report_history()
        _click_into(win, box)
        controller._flush_text_edits()
        win.settle(0.6)
        assert not controller.canUndo
    finally:
        win.close()
