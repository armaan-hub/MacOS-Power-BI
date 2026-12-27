"""UX23.A2: one case per move of the family table through the real window (offscreen): slicer picks, range boxes, the Back
button and the bookmark row are clicked or typed; the card read is the text the window draws. Data and expected values as in
tests/test_ux23_a2_table.py. Pictures go to UX23_A2_PNG_DIR (the app has one light theme, UX1.8: dark and light are the same)."""
from __future__ import annotations

import os
from pathlib import Path

import test_ux8_bookmarks as bm
from test_ux19_a3_large import sweep
from test_ux23_a2_table import _build, _count, _day, _style, numbers  # noqa: F401  (numbers is the fixture)


class _Ui:
    def __init__(self, c, tmp_path: Path) -> None:
        self.c, self.folder = c, Path(os.environ.get("UX23_A2_PNG_DIR") or tmp_path)
        self.win = bm._Win(c)

    def slicer(self, title: str) -> str:
        return str(next(v["id"] for v in self.c._active_page()["visuals"] if v["title"] == title))

    def box(self, name: str, text: str) -> None:
        item = self.win.find(name)
        assert item is not None, f"no visible item {name}"
        self.win.click(name)
        item.setProperty("text", text)
        bm.QTest.keyClick(self.win.window, bm.Qt.Key.Key_Return)
        self.win.settle(0.35)

    def card(self, title: str) -> list[str]:
        sweep.settle(self.win.app, self.c, lambda x: x.visualCardData(title))
        self.win.settle(0.5)
        body = self.win.find("cardVisual_" + title)
        assert body is not None, title
        return [str(i.property("text")) for i in bm._items(body) if i.isVisible() and i.property("text")]

    def shot(self, name: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for palette in ("dark", "light"):
            assert self.win.window.grabWindow().save(str(self.folder / f"a2_{name}_{palette}.png"))


def _place(c, **at) -> None:
    for visual in c._active_page()["visuals"]:
        if visual["title"] in at:
            x, y, width, height = at[visual["title"]]
            visual.update(x=x, y=y, width=width, height=height)


def _pages(app, c, field: str, style: str) -> str:
    def source_slicer():
        sweep.add(c, "slicer", [("Fields", field)], title="s")
        _style(c, "s", style)
        _place(c, r=(20, 20, 420, 300), sc=(20, 340, 420, 160), s=(460, 20, 260, 480))

    target = _build(app, c, source_slicer, lambda: _place(c, t=(20, 20, 420, 160)), keep_all=True)
    c.selectVisual("")
    return target


def test_ui_page_change(numbers, tmp_path):  # noqa: F811
    app, c = numbers[0], numbers[2]
    target = _pages(app, c, "N", "Vertical list")
    assert c.setSlicerSync("s", target, True), c.statusMessage
    ui = _Ui(c, tmp_path)
    try:
        ui.win.click("slicerItem_8")
        c.setActivePage(1)
        assert str(_count(lambda k: k == 8)) in ui.card("t")  # 90
    finally:
        ui.win.close()


def test_ui_drill_keep_all_with_a_between_slicer(numbers, tmp_path):  # noqa: F811
    app, c = numbers[0], numbers[1]
    target = _pages(app, c, "N", "Between")
    ui = _Ui(c, tmp_path)
    try:
        ui.box("slicerFrom_" + ui.slicer("s"), "2")
        ui.box("slicerTo_" + ui.slicer("s"), "3")
        assert c.drillThrough("r", "R0", target), c.statusMessage
        assert str(_count(lambda k: 2 <= k <= 3, "R0")) in ui.card("t")  # 60
    finally:
        ui.win.close()


def test_ui_drill_without_keep_all_to_a_copy(numbers, tmp_path):  # noqa: F811
    app, c = numbers[0], numbers[2]
    target = _pages(app, c, "N", "Tile")
    assert c.setSlicerVisibleOn("s", target, True), c.statusMessage
    c.setActivePage(1)
    c.setDrillThroughKeepAll(False)
    _place(c, s=(460, 20, 260, 480))
    c.setActivePage(0)
    ui = _Ui(c, tmp_path)
    try:
        ui.win.click("slicerTile_8")
        assert c.drillThrough("r", "R0", target), c.statusMessage
        assert str(_count(lambda k: k == 8, "R0")) in ui.card("t")  # 30
        assert c.slicerSettings("s")["selected"] == ["8"]
    finally:
        ui.win.close()


def test_ui_the_back_button_brings_the_picks(numbers, tmp_path):  # noqa: F811
    app, c = numbers[0], numbers[1]
    target = _pages(app, c, "N", "Vertical list")
    assert c.setSlicerVisibleOn("s", target, True), c.statusMessage
    c.setActivePage(1)
    _place(c, s=(460, 20, 260, 480))
    c.setActivePage(0)
    ui = _Ui(c, tmp_path)
    try:
        ui.win.click("slicerItem_8")
        assert c.drillThrough("r", "R0", target), c.statusMessage
        ui.card("t")
        ui.win.click("slicerItem_3")
        assert str(_count(lambda k: k in (8, 3), "R0")) in ui.card("t")  # 60
        ui.shot("target")
        ui.win.click("drillThroughBackButton")
        assert str(_count(lambda k: k in (8, 3))) in ui.card("sc")  # 180
        ui.shot("source_after_back")
    finally:
        ui.win.close()


def test_ui_a_clicked_bookmark_brings_a_date_range(numbers, tmp_path):  # noqa: F811
    app, c = numbers[0], numbers[2]
    _pages(app, c, "D", "Between")
    ui = _Ui(c, tmp_path)
    try:
        ui.box("slicerFrom_" + ui.slicer("s"), _day(2))
        ui.box("slicerTo_" + ui.slicer("s"), _day(3))
        made = c.addBookmark()
        assert c.set_slicer_range("s", "", ""), c.statusMessage
        c.setActivePage(1)
        ui.win.window.runCommand("view.bookmarks")
        ui.win.settle(0.4)
        ui.win.click("bookmarkRow_" + made, fx=0.2)
        assert str(_count(lambda k: 2 <= k <= 3)) in ui.card("sc")  # 180
        c.setActivePage(1)
        assert str(_count()) in ui.card("t")  # 900
    finally:
        ui.win.close()
