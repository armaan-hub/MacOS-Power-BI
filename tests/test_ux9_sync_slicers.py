"""UX9.6: View > Sync slicers (a slicer's `sync` page list; a pick on one page filters the synced pages).

Expected figures are plain Python on the synthetic rows below, never asked from the app. PNGs (dark and light) go to UX9_6_PNG_DIR
(default: the test's own temp folder), never into the repo. Old-project fixture: tests/fixtures/ux85_old_project.npa was written by fix37 code
(before any `sync` key existed). Power BI behaviour (paste prompt, sync groups) is not measured here: NEEDS-PBI-CHECK in the report.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

PNG_DIR = os.environ.get("UX9_6_PNG_DIR")  # for a reviewer; else each test uses its own folder (OI-461)
FIXTURES = Path(__file__).resolve().parent / "fixtures"
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"

# Region, Product, Units, Sales
ROWS = [
    ("North", "A", 2, 10), ("North", "B", 3, 7), ("South", "A", 1, 5), ("South", "B", 4, 8), ("East", "A", 2, 3),
    ("East", "B", 5, 9), ("West", "A", 6, 12), ("West", "B", 1, 1), ("Central", "A", 2, 4),
]


def _sales(keep=lambda row: True) -> int:
    return sum(row[3] for row in ROWS if keep(row))


def _text(number: float) -> str:
    return f"{number:,}"


ALL = _text(_sales())
EAST = _text(_sales(lambda r: r[0] == "East"))
WEST = _text(_sales(lambda r: r[0] == "West"))


def _controller(tmp_path: Path) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Region,Product,Units,Sales\n" + "".join(",".join(str(v) for v in row) + "\n" for row in ROWS), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _build(controller: StudioController) -> tuple[str, str]:
    """Page 1 "Overview": Region slicer "region slicer" and card "total" (Sales). Page 2 "Other": card "other total" (Sales).
    Page 3 "Third": card "third total" (Sales). Page 1 is active at the end. Returns (page 2 id, page 3 id)."""
    controller.add_visual("slicer", "region slicer", 20, 20, 180, 200)
    controller.add_field_to_well("Fields", "Region")
    controller.add_visual("card", "total", 220, 20, 200, 110)
    controller.add_field_to_well("Fields", "Sales")
    ids = []
    for name, card in (("Other", "other total"), ("Third", "third total")):
        controller.add_page()
        controller.rename_page(controller._active_page_id, name)
        controller.add_visual("card", card, 20, 20, 200, 120)
        controller.add_field_to_well("Fields", "Sales")
        ids.append(str(controller._active_page_id))
    controller.setActivePage(0)
    return ids[0], ids[1]


def _page(controller: StudioController, index: int) -> dict:
    return controller._project["report"]["pages"][index]


def _slicers(page: dict) -> list[dict]:
    return [v for v in page["visuals"] if v["type"] == "slicer"]


def _picked(controller: StudioController, title: str) -> list[str]:
    return sorted(i["label"] for i in controller.slicerItems(title, "") if i["selected"])


def _card(controller: StudioController, title: str) -> str:
    return controller.visualCardData(title)["value"]


# ---- Part A: the model and the filter ----------------------------------------------------------------------------------
def test_a_nothing_is_synced_by_default_and_a_pick_stays_on_its_page(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build(controller)
    assert all("sync" not in v and "slicerPicked" not in v for page in controller._project["report"]["pages"] for v in page["visuals"])
    controller.toggle_cross_filter("region slicer", "East")
    assert _card(controller, "total") == EAST
    controller.setActivePage(1)
    assert _card(controller, "other total") == ALL, "an unsynced slicer filters its own page only"
    assert all("sync" not in v for page in controller._project["report"]["pages"] for v in page["visuals"])


def test_a_sync_on_page_two_filters_it_without_a_copy(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)
    p1 = str(_page(controller, 0)["id"])
    assert controller.setSlicerSync("region slicer", p2, True)
    assert _slicers(_page(controller, 0))[0]["sync"] == [p1, p2]
    controller.toggle_cross_filter("region slicer", "East")
    assert _card(controller, "total") == EAST
    controller.setActivePage(1)
    assert _card(controller, "other total") == EAST, "page 2 has no slicer: the page 1 pick filters it"
    assert _slicers(_page(controller, 1)) == [], "Visible is off: no copy"
    controller.setActivePage(2)
    assert _card(controller, "third total") == ALL, "page 3 is not synced"
    controller.setActivePage(0)
    assert _picked(controller, "region slicer") == ["East"], "the pick is still there when page 1 is shown again"
    assert _card(controller, "total") == EAST


def test_a_visible_puts_a_copy_with_the_same_pick_and_a_change_there_updates_page_one(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)
    controller.setSlicerSync("region slicer", p2, True)
    controller.toggle_cross_filter("region slicer", "East")
    assert controller.setSlicerVisibleOn("region slicer", p2, True)
    copy = _slicers(_page(controller, 1))
    assert len(copy) == 1 and copy[0]["sync"] == _slicers(_page(controller, 0))[0]["sync"]
    assert copy[0]["fields"] == _slicers(_page(controller, 0))[0]["fields"] and copy[0]["id"] != _slicers(_page(controller, 0))[0]["id"]
    controller.setActivePage(1)
    title = copy[0]["title"]
    assert _picked(controller, title) == ["East"] and _card(controller, "other total") == EAST
    controller.toggle_cross_filter(title, "East")  # off
    controller.toggle_cross_filter(title, "West")
    assert _card(controller, "other total") == WEST
    controller.setActivePage(0)
    assert _picked(controller, "region slicer") == ["West"] and _card(controller, "total") == WEST


def test_a_unticking_visible_removes_the_copy_and_keeps_the_sync(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)
    controller.setSlicerSync("region slicer", p2, True)
    controller.toggle_cross_filter("region slicer", "West")
    controller.setSlicerVisibleOn("region slicer", p2, True)
    assert controller.setSlicerVisibleOn("region slicer", p2, False)
    assert _slicers(_page(controller, 1)) == []
    assert len(_slicers(_page(controller, 0))[0]["sync"]) == 2, "the sync stays"
    controller.setActivePage(1)
    assert _card(controller, "other total") == WEST, "the page is still filtered by the synced slicer"


def test_a_ticking_visible_on_an_unsynced_page_syncs_it_too(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _p2, p3 = _build(controller)
    assert controller.setSlicerVisibleOn("region slicer", p3, True)
    assert p3 in _slicers(_page(controller, 0))[0]["sync"] and len(_slicers(_page(controller, 2))) == 1


def test_a_unsync_a_page_and_the_last_one_ends_the_group(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, p3 = _build(controller)
    p1 = str(_page(controller, 0)["id"])
    controller.setSlicerSync("region slicer", p2, True)
    controller.setSlicerSync("region slicer", p3, True)
    assert _slicers(_page(controller, 0))[0]["sync"] == [p1, p2, p3]
    controller.toggle_cross_filter("region slicer", "East")
    controller.setSlicerSync("region slicer", p2, False)
    controller.setActivePage(1)
    assert _card(controller, "other total") == ALL
    controller.setActivePage(2)
    assert _card(controller, "third total") == EAST
    controller.setActivePage(0)
    controller.setSlicerSync("region slicer", p3, False)
    assert "sync" not in _slicers(_page(controller, 0))[0], "no group is left: the file is as if it was never synced"


def test_a_save_and_reopen_keep_the_sync_the_copy_and_the_picks(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, p3 = _build(controller)
    controller.setSlicerSync("region slicer", p2, True)
    controller.setSlicerSync("region slicer", p3, True)
    controller.setSlicerVisibleOn("region slicer", p2, True)
    controller.toggle_cross_filter("region slicer", "East")
    out = tmp_path / "s.npa"
    assert controller._save_to(out)
    saved = json.loads(out.read_text(encoding="utf-8"))["report"]["pages"]
    assert [bool(v.get("sync")) for p in saved for v in p["visuals"] if v["type"] == "slicer"] == [True, True]
    reopened = StudioController(ux6._app(), QSettings(str(tmp_path / "u2.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    assert _picked(reopened, "region slicer") == ["East"] and _card(reopened, "total") == EAST
    reopened.setActivePage(1)
    assert _card(reopened, "other total") == EAST and _picked(reopened, _slicers(_page(reopened, 1))[0]["title"]) == ["East"]
    reopened.setActivePage(2)
    assert _card(reopened, "third total") == EAST, "page 3 has no copy and still takes the pick after reopening"


def test_a_a_bookmark_captures_a_synced_slicer_once_and_apply_hands_it_to_the_group(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)
    controller.setSlicerSync("region slicer", p2, True)
    controller.toggle_cross_filter("region slicer", "East")
    bookmark_id = controller.addBookmark()
    bookmark = controller._bookmark(bookmark_id)
    visual_id = str(_slicers(_page(controller, 0))[0]["id"])
    assert bookmark["cross_filters"] == {visual_id: ["East"]}, "once, on its own page"
    controller.toggle_cross_filter("region slicer", "East")
    controller.toggle_cross_filter("region slicer", "West")
    controller.setActivePage(1)
    assert _card(controller, "other total") == WEST
    assert controller.applyBookmark(bookmark_id)
    assert _picked(controller, "region slicer") == ["East"]
    controller.setActivePage(1)
    assert _card(controller, "other total") == EAST, "the applied bookmark's pick reached the synced page"


def test_a_pasting_a_synced_slicer_gives_an_unsynced_one(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)
    controller.setSlicerSync("region slicer", p2, True)
    controller.selectVisual("region slicer")
    controller.copy_selected_visual()
    controller.paste_visual()
    pasted = [v for v in _slicers(_page(controller, 0)) if v["title"] != "region slicer"]
    assert len(pasted) == 1 and "sync" not in pasted[0]


def test_a_the_own_page_and_unknown_pages_are_not_sync_targets(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build(controller)
    assert controller.setSlicerSync("region slicer", str(_page(controller, 0)["id"]), True) is False
    assert controller.setSlicerSync("region slicer", "no-such-page", True) is False
    assert controller.setSlicerVisibleOn("region slicer", "no-such-page", True) is False


def test_a_the_pane_rows_follow_the_selected_slicer(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, p3 = _build(controller)
    assert controller.syncSlicersPane == {"title": "", "rows": []}
    controller.selectVisual("total")
    assert controller.syncSlicersPane["title"] == ""
    controller.selectVisual("region slicer")
    rows = controller.syncSlicersPane["rows"]
    assert [(r["pageName"], r["sync"], r["visible"], r["own"]) for r in rows] == [
        ("Overview", False, True, True), ("Other", False, False, False), ("Third", False, False, False)]
    controller.setSlicerSync("region slicer", p2, True)
    controller.setSlicerVisibleOn("region slicer", p2, True)
    rows = controller.syncSlicersPane["rows"]
    assert [(r["pageName"], r["sync"], r["visible"]) for r in rows] == [
        ("Overview", True, True), ("Other", True, True), ("Third", False, False)]


def test_a_an_old_project_opens_unsynced_and_saves_no_sync_key(tmp_path: Path) -> None:
    for name in ("ux85_old_project.npa", "ux85_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux85_old_project.npa").read_text(encoding="utf-8"))
    assert all("sync" not in v for page in saved["report"]["pages"] for v in page["visuals"])
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux85_old_project.npa"), controller.statusMessage
    want = {r: float(sum(row[3] for row in ROWS if row[0] == r)) for r in sorted({row[0] for row in ROWS})}
    assert {row["label"]: float(row["value"]) for row in controller.visualSeries("by region")} == want
    assert controller._synced_slicer_filters() == []
    assert controller._save_to(tmp_path / "again.npa")
    again = json.loads((tmp_path / "again.npa").read_text(encoding="utf-8"))
    assert all("sync" not in v for page in again["report"]["pages"] for v in page["visuals"])


# ---- Part B: the Sync slicers pane in the real window (offscreen), real mouse -----------------------------------------------
import test_ux8_bookmarks as bm  # noqa: E402  (the real-window helper: _Win)


def _png(folder: Path, name: str, palette: str) -> Path:
    return Path(PNG_DIR or folder) / f"ux9_6_{name}_{palette}.png"


def _shot_both(win, folder: Path, name: str) -> None:
    """One picture; the app has one light theme (UX1.8), so the dark and light PNGs are the same picture: both are saved."""
    _png(folder, name, "dark").parent.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        assert win.window.grabWindow().save(str(_png(folder, name, palette)))


def _byte_equal(folder: Path, name: str) -> bool:
    return _png(folder, name, "dark").read_bytes() == _png(folder, name, "light").read_bytes()


def test_b_the_ribbon_button_is_enabled_and_opens_the_pane_next_to_the_other_two(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build(controller)
    win = bm._Win(controller)
    try:
        assert win.window.commandAvailable("view.syncSlicers")
        win.window.runCommand("view.syncSlicers")
        win.settle(0.4)
        assert win.find("syncSlicersPane") is not None and win.find("sidePaneTabs") is None, "one pane: no tabs"
        assert "Select a slicer" in win.find("syncSlicerTitle").property("text")
        win.window.runCommand("view.bookmarks")
        win.window.runCommand("view.selection")
        win.settle(0.4)
        for key in ("bookmarks", "selection", "sync"):
            assert win.find("sidePaneTab_" + key) is not None, key
        win.click("sidePaneTab_sync")
        assert win.find("syncSlicersPane") is not None and win.find("selectionPane") is None and win.find("bookmarksPane") is None
        win.click("closeSyncPaneButton")
        assert win.find("syncSlicersPane") is None and win.find("sidePaneTab_sync") is None
        assert win.find("selectionPane") is not None or win.find("bookmarksPane") is not None
    finally:
        win.close()


def test_b_ticks_with_real_clicks_sync_a_page_and_put_a_copy_on_it(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, p3 = _build(controller)
    win = bm._Win(controller)
    try:
        win.window.runCommand("view.syncSlicers")
        controller.selectVisual("region slicer")
        win.settle(0.4)
        assert win.find("syncPageName_" + p2).property("text") == "Other" and win.find("syncPageName_" + p3).property("text") == "Third"
        assert win.find("syncTick_" + p2).property("checked") is False and win.find("syncVisibleTick_" + p2).property("checked") is False
        assert win.find("syncTick_" + _page(controller, 0)["id"]).property("enabled") is False, "own page row is fixed"
        _shot_both(win, tmp_path, "pane_nothing_synced")
        win.click("syncTick_" + p2)
        assert win.find("syncTick_" + p2).property("checked") is True and win.find("syncVisibleTick_" + p2).property("checked") is False
        assert len(_slicers(_page(controller, 1))) == 0
        controller.toggle_cross_filter("region slicer", "East")
        win.settle(0.3)
        _shot_both(win, tmp_path, "pane_page_two_synced_east")
        controller.setActivePage(1)
        win.settle(0.4)
        assert _card(controller, "other total") == EAST
        _shot_both(win, tmp_path, "page_two_filtered_without_a_copy")
        controller.setActivePage(0)
        controller.selectVisual("region slicer")
        win.settle(0.4)
        win.click("syncVisibleTick_" + p2)
        assert len(_slicers(_page(controller, 1))) == 1 and win.find("syncVisibleTick_" + p2).property("checked") is True
        win.click("syncTick_" + p3)
        assert _slicers(_page(controller, 0))[0]["sync"] == [str(_page(controller, i)["id"]) for i in range(3)]
        _shot_both(win, tmp_path, "pane_two_pages_synced_copy_on_page_two")
        win.click("syncVisibleTick_" + p2)  # off: the copy goes, the sync stays
        assert len(_slicers(_page(controller, 1))) == 0 and win.find("syncTick_" + p2).property("checked") is True
        assert _byte_equal(tmp_path, "pane_nothing_synced") and _byte_equal(tmp_path, "pane_two_pages_synced_copy_on_page_two")
    finally:
        win.close()


def _overlap(a: dict, b: dict) -> bool:
    return not (a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"] or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"])


def test_b_the_copy_is_placed_apart_from_the_visuals_of_its_page(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    p2, _p3 = _build(controller)  # page 2's card sits at 20, 20: exactly where the slicer is on page 1
    controller.setSlicerVisibleOn("region slicer", p2, True)
    page = _page(controller, 1)
    copy = _slicers(page)[0]
    card = next(v for v in page["visuals"] if v["type"] == "card")
    assert not _overlap(copy, card), (copy["x"], copy["y"], card["x"], card["y"])
    assert (copy["width"], copy["height"]) == (180, 200)
    controller.setSlicerVisibleOn("region slicer", p2, False)
    controller.setSlicerVisibleOn("region slicer", str(_page(controller, 2)["id"]), True)  # page 3: its card sits there too
    third = _page(controller, 2)
    assert not _overlap(_slicers(third)[0], next(v for v in third["visuals"] if v["type"] == "card"))
