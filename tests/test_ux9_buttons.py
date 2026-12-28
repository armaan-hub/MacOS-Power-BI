"""UX9.5: report buttons (Back, Bookmark, Blank / Page navigation) and the Page / Bookmark navigators.

Expected figures are plain Python on the synthetic rows of test_ux8_bookmarks, never asked from the app. Pictures (dark and light; the app has
one light theme since UX1.8, so both are the same picture) go to UX9_5_PNG_DIR, never into the repo. Old-project fixture:
tests/fixtures/ux95_old_project.npa was written by fix37 code (a button with a Web URL, before any actionType or navigator existed).
Power BI behaviour is not measured here (NEEDS-PBI-CHECK lines are in the task report).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
import test_ux7_drill_through as ux7
import test_ux8_bookmarks as ux8
from analytics_studio import report_buttons
from analytics_studio.controller import StudioController
from analytics_studio.project import ProjectFileError

PNG_DIR = Path(os.environ.get("UX9_5_PNG_DIR") or Path(tempfile.gettempdir()) / f"ux9_5_png_{os.getpid()}")
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROWS = ux8.ROWS


def _west_total() -> str:
    return ux8._text(ux8._sales(lambda r: r[0] == "West"))


def _east_total() -> str:
    return ux8._text(ux8._sales(lambda r: r[0] == "East"))


def _card(controller: StudioController) -> str:
    return str(controller.visualCardData("total")["value"])


def _east_west_report(tmp_path: Path) -> tuple[StudioController, str, str]:
    """ux8's report (page "Overview": Region slicer, Sales card "total"; page "Other") plus the bookmarks "East" and "West"."""
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    east = controller.addBookmark()
    assert controller.renameBookmark(east, "East")
    controller.toggle_cross_filter("region slicer", "East")
    controller.toggle_cross_filter("region slicer", "West")
    west = controller.addBookmark()
    assert controller.renameBookmark(west, "West")
    controller.toggle_cross_filter("region slicer", "West")
    return controller, east, west


def _by_id(controller: StudioController, visual_id: str) -> dict:
    return next(v for page in controller._project["report"]["pages"] for v in page["visuals"] if v["id"] == visual_id)


def _page_names(controller: StudioController) -> list[str]:
    return [str(p["name"]) for p in controller._project["report"]["pages"]]


# ---- Part A: buttons -----------------------------------------------------------------------------------------------------
def test_a_insert_back_bookmark_blank_save_their_keys_and_blank_has_no_action(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    back = _by_id(controller, controller.insertReportButton("back"))
    bookmark = _by_id(controller, controller.insertReportButton("bookmark"))
    blank = _by_id(controller, controller.insertReportButton("blank"))
    assert controller.insertReportButton("arrow") == ""
    assert (back["type"], back["actionType"], back["text"]) == ("button", "back", "Back")
    assert (bookmark["type"], bookmark["actionType"], bookmark["text"]) == ("button", "bookmark", "Bookmark")
    assert blank["type"] == "button" and "actionType" not in blank and "text" not in blank
    assert len({back["title"], bookmark["title"], blank["title"]}) == 3
    controller.selectVisual(blank["title"])
    assert controller.runButtonAction(blank["id"]) is False
    assert "no action" in controller.statusMessage


def test_a_the_action_card_has_type_target_and_text_and_none_clears_the_action(tmp_path: Path) -> None:
    controller, _east, _west = _east_west_report(tmp_path)
    button = _by_id(controller, controller.insertReportButton("blank"))
    controller.selectVisual(button["title"])

    def card() -> dict:
        return next(g for g in controller.activeVisualPropertyGroups if g["name"] == "Action")  # type: ignore[attr-defined]

    props = {p["key"]: p for p in card()["properties"]}
    assert list(props) == ["actionType", "text"] and props["actionType"]["value"] == "None"
    assert props["actionType"]["options"] == ["None", "Back", "Bookmark", "Page navigation", "Web URL"]
    controller.set_visual_property("actionType", "Bookmark")
    props = {p["key"]: p for p in card()["properties"]}
    assert list(props) == ["actionType", "actionTarget", "text"] and props["actionTarget"]["label"] == "Bookmark"
    assert props["actionTarget"]["options"] == ["East", "West"] and props["actionTarget"]["value"] == ""
    controller.set_visual_property("actionTarget", "West")
    assert button["actionTargetId"] == controller.bookmarks[1]["id"] and button["actionTargetName"] == "West"
    controller.set_visual_property("actionType", "Page navigation")
    props = {p["key"]: p for p in card()["properties"]}
    assert props["actionTarget"]["label"] == "Page" and props["actionTarget"]["options"] == ["Overview", "Other"]
    assert "actionTargetId" not in button, "a new type starts without a target"
    controller.set_visual_property("actionTarget", "Other")
    assert button["actionTargetName"] == "Other"
    controller.set_visual_property("actionTarget", "No such page")
    assert button["actionTargetName"] == "Other", "a name that is not a page of this report is refused"
    controller.set_visual_property("actionType", "None")
    assert not {"actionType", "actionTargetId", "actionTargetName", "actionUrl"} & set(button)
    controller.set_visual_property("actionType", "Maybe")
    assert "actionType" not in button


def test_a_bookmark_button_applies_the_bookmark_and_the_card_is_the_plain_python_sum(tmp_path: Path) -> None:
    controller, east, west = _east_west_report(tmp_path)
    assert _card(controller) == ux8._text(ux8._sales())
    button = _by_id(controller, controller.insertReportButton("bookmark"))
    controller.selectVisual(button["title"])
    assert controller.runButtonAction(button["id"]) is False and "no bookmark chosen" in controller.statusMessage
    controller.set_visual_property("actionTarget", "West")
    assert controller.runButtonAction(button["id"])
    assert _card(controller) == _west_total() and controller.currentBookmarkId == west
    controller.selectVisual(button["title"])  # applying a bookmark leaves nothing selected
    controller.set_visual_property("actionTarget", "East")
    assert controller.runButtonAction(button["id"])
    assert _card(controller) == _east_total() and controller.currentBookmarkId == east


def test_a_a_page_button_shows_the_page_and_a_deleted_page_or_bookmark_does_nothing_and_is_named(tmp_path: Path) -> None:
    controller, _east, west = _east_west_report(tmp_path)
    page_button = _by_id(controller, controller.insertReportButton("blank"))
    controller.selectVisual(page_button["title"])
    controller.set_visual_property("actionType", "Page navigation")
    assert controller.runButtonAction(page_button["id"]) is False and "no page chosen" in controller.statusMessage
    controller.set_visual_property("actionTarget", "Other")
    other_id = page_button["actionTargetId"]
    assert controller.runButtonAction(page_button["id"])
    assert controller._active_page_id == other_id and controller.activePageIndex == 1
    # the target page is deleted: the button (kept on page 1) does nothing and the status bar names the page
    controller.setActivePage(0)
    controller.delete_page(other_id)
    assert _page_names(controller) == ["Overview"]
    assert controller.runButtonAction(page_button["id"]) is False
    assert "'Other'" in controller.statusMessage and controller.activePageIndex == 0
    controller.selectVisual(page_button["title"])
    group = next(g for g in controller.activeVisualPropertyGroups if g["name"] == "Action")  # type: ignore[attr-defined]
    assert next(p for p in group["properties"] if p["key"] == "actionTarget")["value"] == "Other (deleted)"
    bookmark_button = _by_id(controller, controller.insertReportButton("bookmark"))
    controller.selectVisual(bookmark_button["title"])
    controller.set_visual_property("actionTarget", "West")
    assert controller.deleteBookmark(west)
    before = _card(controller)
    assert controller.runButtonAction(bookmark_button["id"]) is False
    assert "'West'" in controller.statusMessage and _card(controller) == before


def test_a_back_returns_to_the_drill_through_source_page_or_the_previous_page(tmp_path: Path) -> None:
    controller = ux7._controller(tmp_path)
    detail_id = ux7._build_report(controller)
    assert controller.drillThrough("by region", "North", detail_id)
    assert controller.drillThroughActive and ux7._card_total(controller) == ux7._text(ux7._sales(lambda r: r[0] == "North"))
    back = _by_id(controller, controller.insertReportButton("back"))  # on the drill-through page
    assert controller.runButtonAction(back["id"])
    assert not controller.drillThroughActive and controller.activePageIndex == 0, "the drill-through Back returns to the source page"


def test_a_back_with_no_drill_through_returns_to_the_page_viewed_before(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    controller.add_page()
    controller.rename_page(controller._active_page_id, "Third")
    controller.setActivePage(0)
    controller.setActivePage(2)  # Overview -> Third
    back = _by_id(controller, controller.insertReportButton("back"))
    assert controller.runButtonAction(back["id"]) and controller.activePageIndex == 0, "the page viewed before, not the page before in the order"
    controller.setActivePage(1)  # Overview -> Other
    other_back = _by_id(controller, controller.insertReportButton("back"))
    controller.setActivePage(2)  # Other -> Third, so the page viewed before is Other
    controller.setActivePage(1)  # Third -> Other, previous page = Third
    controller.delete_page(controller._project["report"]["pages"][2]["id"])  # the page viewed before is gone
    assert controller.runButtonAction(other_back["id"]) and controller.activePageIndex == 0, "no history left: the page before in the order"


def test_a_back_on_a_page_with_nothing_before_it_does_nothing_and_says_so(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    controller.delete_page(controller._project["report"]["pages"][1]["id"])  # one page left
    back = _by_id(controller, controller.insertReportButton("back"))
    assert controller.runButtonAction(back["id"]) is False
    assert controller.activePageIndex == 0 and "no previous page" in controller.statusMessage


def test_a_the_old_web_url_button_still_runs_by_ctrl_click_action(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    visual_id = controller.add_visual("button", "Open site", 10, 10, 130, 36)
    controller.selectVisual("Open site")
    controller.set_visual_property("actionUrl", "https://example.com/report")
    assert report_buttons.action_type(_by_id(controller, visual_id)) == "url"
    opened: list[str] = []
    import analytics_studio.controller as module

    original = module._open_external_url
    module._open_external_url = lambda url: opened.append(url.toString()) or True  # type: ignore[assignment]
    try:
        assert controller.runButtonAction(visual_id)
    finally:
        module._open_external_url = original  # type: ignore[assignment]
    assert opened == ["https://example.com/report"]


# ---- Part B: navigators ----------------------------------------------------------------------------------------------------
def test_b_page_navigator_lists_pages_not_hidden_not_tooltip_in_order_and_follows_edits(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    nav_id = controller.insertNavigator("page")
    assert _by_id(controller, nav_id)["type"] == "navigator" and _by_id(controller, nav_id)["navigatorKind"] == "page"
    assert [(i["name"], i["current"]) for i in controller.navigatorPageItems] == [("Overview", True), ("Other", False)]
    controller.add_page()
    third = controller._active_page_id
    controller.rename_page(third, "Third")
    controller.setActivePage(0)
    assert [i["name"] for i in controller.navigatorPageItems] == ["Overview", "Other", "Third"]
    controller.hide_page(third, True)
    assert [i["name"] for i in controller.navigatorPageItems] == ["Overview", "Other"], "a hidden page is not listed"
    controller.hide_page(third, False)
    controller.setActivePage(2)
    controller.setPageTooltip(True)
    controller.setActivePage(0)
    assert [i["name"] for i in controller.navigatorPageItems] == ["Overview", "Other"], "a tooltip page is not listed"
    controller.setActivePage(2)
    controller.setPageTooltip(False)
    controller.setActivePage(0)
    controller.rename_page(controller._project["report"]["pages"][1]["id"], "Renamed")
    assert [i["name"] for i in controller.navigatorPageItems] == ["Overview", "Renamed", "Third"]
    assert controller.runNavigatorItem("page", controller.navigatorPageItems[2]["id"])
    assert controller.activePageIndex == 2 and [i["current"] for i in controller.navigatorPageItems] == [False, False, True]
    controller.delete_page(controller._project["report"]["pages"][2]["id"])
    assert [i["name"] for i in controller.navigatorPageItems] == ["Overview", "Renamed"]
    assert controller.runNavigatorItem("page", "no-such-page") is False


def test_b_bookmark_navigator_lists_bookmarks_in_order_marks_the_current_one_and_runs_them(tmp_path: Path) -> None:
    controller, east, west = _east_west_report(tmp_path)
    nav_id = controller.insertNavigator("bookmark")
    assert _by_id(controller, nav_id)["navigatorKind"] == "bookmark"
    assert [(i["name"], i["current"]) for i in controller.navigatorBookmarkItems] == [("East", False), ("West", False)]
    assert controller.runNavigatorItem("bookmark", west)
    assert _card(controller) == _west_total()
    assert [i["current"] for i in controller.navigatorBookmarkItems] == [False, True]
    assert controller.runNavigatorItem("bookmark", east)
    assert _card(controller) == _east_total() and [i["current"] for i in controller.navigatorBookmarkItems] == [True, False]
    third = controller.addBookmark()
    assert [i["name"] for i in controller.navigatorBookmarkItems] == ["East", "West", "Bookmark 1"]
    assert controller.renameBookmark(third, "Everything")
    assert [i["name"] for i in controller.navigatorBookmarkItems][-1] == "Everything"
    assert controller.deleteBookmark(west)
    assert [i["name"] for i in controller.navigatorBookmarkItems] == ["East", "Everything"]
    assert controller.runNavigatorItem("bookmark", west) is False and "no longer exists" in controller.statusMessage
    controller.setActivePage(1)
    assert not any(i["current"] for i in controller.navigatorBookmarkItems), "leaving the page ends 'current'"
    assert controller.insertNavigator("table") == ""


def test_b_a_navigator_has_no_wells_and_is_not_a_chart(tmp_path: Path) -> None:
    controller = ux8._controller(tmp_path)
    ux8._build_report(controller)
    nav_id = controller.insertNavigator("page")
    controller.selectVisual(_by_id(controller, nav_id)["title"])
    assert controller.activeVisualWells == []  # type: ignore[attr-defined]


# ---- save, reopen, old projects, validation ---------------------------------------------------------------------------------
def test_c_buttons_and_navigators_survive_save_and_reopen_and_still_work(tmp_path: Path) -> None:
    controller, _east, west = _east_west_report(tmp_path)
    button = _by_id(controller, controller.insertReportButton("bookmark"))
    controller.selectVisual(button["title"])
    controller.set_visual_property("actionTarget", "West")
    page_nav = controller.insertNavigator("page")
    bookmark_nav = controller.insertNavigator("bookmark")
    path = tmp_path / "buttons.npa"
    assert controller._save_to(path)
    reopened = StudioController(ux6._app(), QSettings(str(tmp_path / "u2.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(path), reopened.statusMessage
    assert _by_id(reopened, button["id"])["actionTargetId"] == west
    assert _by_id(reopened, page_nav)["navigatorKind"] == "page" and _by_id(reopened, bookmark_nav)["navigatorKind"] == "bookmark"
    assert reopened.runButtonAction(button["id"]) and _card(reopened) == _west_total()
    assert reopened.runNavigatorItem("page", reopened.navigatorPageItems[0]["id"])
    assert reopened.runNavigatorItem("bookmark", west) and _card(reopened) == _west_total()


def test_c_an_old_project_with_a_web_url_button_opens_unchanged_and_saving_adds_no_new_key(tmp_path: Path) -> None:
    for name in ("ux95_old_project.npa", "ux95_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux95_old_project.npa").read_text(encoding="utf-8"))
    old_visuals = saved["report"]["pages"][0]["visuals"]
    assert [v["type"] for v in old_visuals] == ["card", "button", "text_box"]  # written by fix37 code
    assert all(not {"actionType", "navigatorKind", "actionTargetId"} & set(v) for v in old_visuals)
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux95_old_project.npa"), controller.statusMessage
    assert controller.visualCardData("total")["value"] == "30"  # 10 + 5 + 3 + 12
    button = next(v for v in controller.activeVisualObjects if v["type"] == "button")
    assert report_buttons.action_type(button) == "url" and button["actionUrl"] == "https://example.com/report"
    controller.selectVisual(button["title"])
    group = next(g for g in controller.activeVisualPropertyGroups if g["name"] == "Action")  # type: ignore[attr-defined]
    assert {p["key"]: p["value"] for p in group["properties"]} == {"actionType": "Web URL", "actionUrl": "https://example.com/report", "text": "Visit"}
    assert controller._save_to(tmp_path / "again.npa")
    again = json.loads((tmp_path / "again.npa").read_text(encoding="utf-8"))["report"]["pages"][0]["visuals"]
    assert [v["type"] for v in again] == ["card", "button", "text_box"]
    assert all(not {"actionType", "navigatorKind", "actionTargetId"} & set(v) for v in again), "saving adds nothing"


def test_c_validation_refuses_a_bad_action_type_and_a_navigator_without_a_kind() -> None:
    assert report_buttons.validate_visual({"type": "button", "actionType": "page", "actionTargetId": "p1"}) == ""
    assert report_buttons.validate_visual({"type": "button"}) == ""
    assert "actionType" in report_buttons.validate_visual({"type": "button", "actionType": "teleport"})
    assert "actionTargetId" in report_buttons.validate_visual({"type": "button", "actionTargetId": 5})
    assert report_buttons.validate_visual({"type": "navigator", "navigatorKind": "page"}) == ""
    assert "navigatorKind" in report_buttons.validate_visual({"type": "navigator"})
    assert "navigatorKind" in report_buttons.validate_visual({"type": "navigator", "navigatorKind": "tab"})
    assert report_buttons.validate_visual({"type": "card", "navigatorKind": "tab"}) == ""


def test_c_a_saved_project_with_a_bad_button_key_is_refused_on_open(tmp_path: Path) -> None:
    controller, _e, _w = _east_west_report(tmp_path)
    controller.insertNavigator("page")
    path = tmp_path / "bad.npa"
    assert controller._save_to(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    next(v for v in saved["report"]["pages"][0]["visuals"] if v["type"] == "navigator")["navigatorKind"] = "tab"
    path.write_text(json.dumps(saved), encoding="utf-8")
    from analytics_studio.project import load_project  # open_project_path would show a modal error box: the loader is what refuses

    with pytest.raises(ProjectFileError, match="navigatorKind"):
        load_project(path)


# ---- the real window (offscreen), real Ctrl+click -----------------------------------------------------------------------------
def _ctrl_click(win: "ux8._Win", name: str) -> None:
    item = win.find(name)
    assert item is not None, f"no visible item {name}"
    QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, win.point(item))
    win.settle(0.4)


def _shot(win: "ux8._Win", name: str) -> None:
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        assert win.window.grabWindow().save(str(PNG_DIR / f"ux9_5_{name}_{palette}.png"))


def test_ui_the_insert_buttons_menu_enables_back_bookmark_blank_and_the_navigators() -> None:
    qml = (Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "RibbonPopupMenu.qml").read_text(encoding="utf-8")
    block = qml[qml.index('menuType === "buttons"'):qml.index("return []")]
    rows = {line.split('label: "')[1].split('"')[0]: ("enabled: false" in line) for line in block.splitlines() if 'label: "' in line}
    assert rows == {
        "Left arrow": True, "Right arrow": True, "Reset": True, "Back": False, "Information": True, "Help": True, "Bookmark": False,
        "Blank": False, "Apply all slicers": True, "Clear all slicers": True, "Navigator": False,
    }
    assert "Report button objects are not available" in block, "the entries that are still not built keep their reason"


def test_ui_the_open_insert_buttons_menu_shows_the_enabled_and_disabled_entries_with_their_reasons(tmp_path: Path) -> None:
    controller = ux7._controller(tmp_path)
    win = ux8._Win(controller)
    try:
        win.click("ribbonTab_Insert")
        win.click("ribbonCommand_insert.buttons")
        entries = {
            "Left arrow": "button.leftArrow", "Right arrow": "button.rightArrow", "Reset": "button.reset", "Back": "button.back",
            "Information": "button.information", "Help": "button.help", "Bookmark": "button.bookmark", "Blank": "button.blank",
            "Apply all slicers": "button.applySlicers", "Clear all slicers": "button.clearSlicers",
        }
        seen: dict[str, tuple[bool, list[str]]] = {}
        for label, action in entries.items():
            item = win.find(f"ribbonPopupItem_{action}")
            assert item is not None, f"the open Buttons menu has no entry {label}"
            texts = [str(i.property("text")) for i in ux8._items(item) if i.isVisible() and i.property("text") and "Text" in i.metaObject().className()]
            seen[label] = (bool(item.property("enabled")), texts)
        navigator = win.find("ribbonPopupItem_Navigator")
        assert navigator is not None and bool(navigator.property("enabled"))
        for label in ("Back", "Bookmark", "Blank"):
            assert seen[label][0], f"{label} must be enabled"
        for label in ("Left arrow", "Right arrow", "Reset", "Information", "Help", "Apply all slicers", "Clear all slicers"):
            enabled, texts = seen[label]
            assert not enabled, f"{label} must be disabled"
            assert any("not available in this release" in t for t in texts), f"{label} shows its reason: {texts}"
        _shot(win, "insert_buttons_menu")
    finally:
        win.close()


def test_ui_ctrl_click_runs_a_bookmark_button_a_page_button_a_back_button_and_the_navigators(tmp_path: Path) -> None:
    controller, east, west = _east_west_report(tmp_path)
    controller.selectVisual("")
    win = ux8._Win(controller)
    try:
        # Insert > Buttons entries through the popup action handler of the real window
        win.window.handlePopupAction("button.bookmark", "Bookmark", None)
        win.settle(0.4)
        bookmark_button = next(v for v in controller.activeVisualObjects if v["type"] == "button")
        assert controller.selectedVisual == bookmark_button["title"]
        controller.set_visual_property("actionTarget", "West")
        win.settle(0.4)
        spot = f"reportButtonArea_{bookmark_button['id']}"
        assert win.find(f"reportButton_{bookmark_button['id']}") is not None
        _shot(win, "bookmark_button_before")
        win.click(spot)  # a plain click selects and does not run the action
        assert _card(controller) == ux8._text(ux8._sales()) and controller.selectedVisual == bookmark_button["title"]
        _ctrl_click(win, spot)
        assert _card(controller) == _west_total(), "Ctrl+click applied the West bookmark"
        _shot(win, "bookmark_button_west")
        # Bookmark navigator
        win.window.handlePopupAction("button.bookmarkNavigator", "Bookmark navigator", None)
        win.settle(0.5)
        nav = next(v for v in controller.activeVisualObjects if v["type"] == "navigator")
        assert win.find(f"reportNavigator_{nav['id']}") is not None
        assert win.find("reportNavigatorItem_bookmark_1") is not None and win.find("reportNavigatorItem_bookmark_2") is None
        _ctrl_click(win, "reportNavigatorItemArea_bookmark_0")
        assert _card(controller) == _east_total() and controller.currentBookmarkId == east
        _shot(win, "bookmark_navigator_east")
        _ctrl_click(win, "reportNavigatorItemArea_bookmark_1")
        assert _card(controller) == _west_total() and controller.currentBookmarkId == west
        # Page navigator: Ctrl+click page 2, then a Back button returns
        win.window.handlePopupAction("button.pageNavigator", "Page navigator", None)
        win.settle(0.5)
        controller.selectVisual("")
        assert win.find("reportNavigatorItem_page_1") is not None
        _shot(win, "page_navigator_page1")
        _ctrl_click(win, "reportNavigatorItemArea_page_1")
        assert controller.activePageIndex == 1 and controller._active_page().get("name") == "Other"
        win.window.handlePopupAction("button.back", "Back", None)
        win.settle(0.4)
        back = next(v for v in controller.activeVisualObjects if v["type"] == "button")
        _shot(win, "page2_with_back")
        _ctrl_click(win, f"reportButtonArea_{back['id']}")
        assert controller.activePageIndex == 0
        assert [(i["name"], i["current"]) for i in controller.navigatorPageItems] == [("Overview", True), ("Other", False)]
    finally:
        win.close()


def test_ui_a_back_button_on_a_drill_through_page_returns_to_the_source_page(tmp_path: Path) -> None:
    controller = ux7._controller(tmp_path)
    detail_id = ux7._build_report(controller)
    assert controller.drillThrough("by region", "East", detail_id)
    back_id = controller.insertReportButton("back")
    controller.selectVisual("")
    win = ux8._Win(controller)
    try:
        assert win.find("reportButton_" + back_id) is not None
        assert controller.drillThroughActive
        _shot(win, "drill_back_on_detail")
        _ctrl_click(win, "reportButtonArea_" + back_id)
        assert not controller.drillThroughActive and controller.activePageIndex == 0
        _shot(win, "drill_back_returned")
    finally:
        win.close()
