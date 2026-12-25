"""UX10.5: Undo and Redo on the report (one recorder over the whole report dict).

The expected report is the one the test copies itself before and after each change (never asked from the recorder); card
numbers are plain Python on the synthetic rows of test_ux8_bookmarks. PNGs go to UX10_5_PNG_DIR (default: a temp folder).
"""

from __future__ import annotations

import base64
import copy
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMetaObject, QObject, QPoint, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
from test_ux8_bookmarks import FIXTURES, _build_report, _controller, _sales, _visual

PNG_DIR = Path(os.environ.get("UX10_5_PNG_DIR") or Path(tempfile.gettempdir()) / "ux10_5_png")
PICKS = ("slicerPicked", "slicerRange")


def _tick() -> None:
    """One user action ends: the event loop runs, so the recorder's zero-length timer fires."""
    ux6._app().processEvents()


def _doc(controller) -> dict:
    """The report without what is no undo step (active page, slicer picks, chart types written on save)."""
    report = copy.deepcopy(controller._project["report"])
    report.pop("active_page_id", None)
    report.pop("chart_types", None)
    for page in report["pages"]:
        for visual in page.get("visuals", []):
            for key in PICKS:
                visual.pop(key, None)
    return report


def _report_controller(tmp_path: Path):
    controller = _controller(tmp_path)
    _build_report(controller)
    _tick()
    return controller


def _id(controller, title: str) -> str:
    return _visual(controller, title)["id"]


def _table_id(controller) -> str:
    return str(controller._project["model"]["tables"][0]["id"])


def _page_id(controller, index: int) -> str:
    return controller._project["report"]["pages"][index]["id"]


def _select(controller, *titles: str) -> None:
    controller.selectVisual(titles[0])
    for title in titles[1:]:
        controller.toggleVisualSelection(title)


def _sel(title: str, method: str, *args):
    def act(c):
        _select(c, title)
        getattr(c, method)(*args)
    return act


def _grouped(c):
    _select(c, "total", "by product")
    c.group_visuals()


def _bookmarked(c):
    c.addBookmark()


# name -> (setup before the measured change, the change)
KINDS = {
    "add visual": (None, lambda c: c.add_visual("card", "new card", 300, 300, 200, 100)),
    "move": (None, lambda c: c.move_visual(_id(c, "total"), 400, 320)),
    "resize": (None, lambda c: c.resize_visual(_id(c, "total"), 320, 180)),
    "delete": (None, lambda c: c.remove_visual(_id(c, "by product"))),
    "cut": (None, _sel("by product", "cut_selected_visual")),
    "paste": (_sel("total", "copy_selected_visual"), lambda c: c.paste_visual()),
    "add field to well": (None, _sel("total", "add_field_to_well", "Fields", "Units")),
    "remove field from well": (None, _sel("detail", "remove_field_from_well", "Fields", "Product")),
    "format property": (None, _sel("by product", "set_visual_property", "show_legend", True)),
    "title": (None, _sel("by product", "set_visual_property", "title", "renamed chart")),
    "sort": (None, _sel("by product", "set_visual_property", "sort_by", "category")),
    "visual filter": (None, lambda c: c.addVisualFilter("by product", _table_id(c), "Region", "North")),
    "page filter": (None, lambda c: c.addPageFilter(_table_id(c), "Region", "North")),
    "report filter": (None, lambda c: c.addReportFilterRule(_table_id(c), "Region", "equals", "South", "", "", "and")),
    "group": (None, _grouped),
    "ungroup": (_grouped, lambda c: (_select(c, "total"), c.ungroup_visuals())),
    "bring to front": (None, _sel("total", "bring_to_front")),
    "hide in Selection": (None, lambda c: c.setVisualHidden(_id(c, "total"), True)),
    "interactions": (None, lambda c: c.set_visual_interaction("by product", "total", "none")),
    "add page": (None, lambda c: c.add_page()),
    "rename page": (None, lambda c: c.rename_page(_page_id(c, 1), "Third")),
    "delete page": (None, lambda c: c.delete_page(_page_id(c, 1))),
    "duplicate page": (None, lambda c: c.duplicate_page(_page_id(c, 0))),
    "reorder page": (None, lambda c: c.reorder_page(_page_id(c, 0), 1)),
    "theme": (None, lambda c: c.set_report_theme(next(n for n in c._themes if n != "Default"))),
    "add bookmark": (None, _bookmarked),
    "delete bookmark": (_bookmarked, lambda c: c.deleteBookmark(c._project["report"]["bookmarks"][0]["id"])),
    "insert button": (None, lambda c: c.insertReportButton("blank")),
}


@pytest.mark.parametrize("kind", list(KINDS))
def test_every_kind_of_change_can_be_undone_and_redone(tmp_path: Path, kind: str) -> None:
    controller = _report_controller(tmp_path)
    setup, change = KINDS[kind]
    if setup:
        setup(controller)
        _tick()
    before = _doc(controller)
    change(controller)
    _tick()
    after = _doc(controller)
    assert after != before, f"{kind}: the change did nothing: {controller.statusMessage}"
    assert controller.canUndo and not controller.canRedo
    assert controller.undo()
    assert _doc(controller) == before
    assert controller.statusMessage == "Undid the last change"
    assert controller.canRedo
    assert controller.redo()
    assert _doc(controller) == after
    assert controller.statusMessage == "Redid the change"


def test_three_changes_are_undone_in_order_and_a_new_change_empties_redo(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    states = [_doc(controller)]
    for change in (
        lambda: controller.move_visual(_id(controller, "total"), 400, 320),
        lambda: controller.add_page(),
        lambda: controller.rename_page(controller._active_page_id, "New one"),
    ):
        change()
        _tick()
        states.append(_doc(controller))
    for expected in (states[2], states[1], states[0]):
        assert controller.undo()
        assert _doc(controller) == expected
    assert controller.redo()
    assert _doc(controller) == states[1]
    controller.resize_visual(_id(controller, "total"), 320, 180)
    assert not controller.canRedo or controller.redo() is False  # a waiting change is compared first
    assert not controller.canRedo


def test_undo_flushes_a_change_the_event_loop_has_not_seen(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    before = _doc(controller)
    controller.remove_visual(_id(controller, "total"))
    assert controller.undo()  # no processEvents in between
    assert _doc(controller) == before


def test_one_action_is_one_step_and_view_changes_are_none(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    controller.setActivePage(1)
    _tick()
    controller.setActivePage(0)
    _select(controller, "total")
    controller.toggle_cross_filter("region slicer", "North")
    _tick()
    assert not controller.canUndo
    controller.move_visual(_id(controller, "total"), 400, 320)
    controller.resize_visual(_id(controller, "total"), 320, 180)  # same action: no event loop between
    _tick()
    assert controller.undo()
    assert not controller.canUndo


def test_slicer_picks_and_between_ranges_survive_undo(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller.move_visual(_id(controller, "total"), 400, 320)
    _tick()
    controller.toggle_cross_filter("region slicer", "North")
    _tick()
    north = _sales(lambda r: r[0] == "North")
    assert controller.visualCardData("total")["value"] == f"{north:,}"
    assert controller.undo()
    assert controller._cross_filters == {"region slicer": ["North"]}
    assert controller.visualCardData("total")["value"] == f"{north:,}"


def test_undo_goes_to_the_page_of_the_change_and_drops_dead_selection(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    first = controller._active_page_id
    controller.move_visual(_id(controller, "total"), 400, 320)
    _tick()
    controller.setActivePage(1)
    _tick()
    assert controller.undo()
    assert controller._active_page_id == first
    controller.add_visual("card", "new card", 300, 300, 200, 100)
    _tick()
    _select(controller, "new card")
    assert controller.undo()
    assert controller.selectedVisual == "" and controller._selected_visual_ids == []
    controller.add_page()
    _tick()
    assert controller.undo()
    assert controller._active_page_id == first
    assert controller._project["report"]["active_page_id"] == first


def test_model_changes_end_the_lists_but_a_new_measure_does_not(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller.move_visual(_id(controller, "total"), 400, 320)
    _tick()
    assert controller.create_measure("Total units", "SUM(sales[Units])"), controller.statusMessage
    _tick()
    assert controller.canUndo
    assert controller.renameField(_table_id(controller), "Product", "Item"), controller.statusMessage
    _tick()
    assert not controller.canUndo and not controller.canRedo


def test_at_most_50_steps_and_new_project_empties_the_lists(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    for n in range(55):
        controller.move_visual(_id(controller, "total"), 20 + n, 300)
        _tick()
    done = 0
    while controller.undo():
        done += 1
    assert done == 50
    assert _visual(controller, "total")["x"] == 24  # moves 5..54 were undone; move 4 (x = 20 + 4) stays
    controller._replace_with_new_project()
    _tick()
    assert not controller.canUndo and not controller.canRedo


def test_a_saved_project_reopens_the_same_after_undo_and_opens_with_empty_lists(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    before = _doc(controller)
    controller.remove_visual(_id(controller, "by product"))
    _tick()
    assert controller.undo()
    assert controller._save_to(tmp_path / "after.npa")
    saved = json.loads((tmp_path / "after.npa").read_text(encoding="utf-8"))
    assert [[v["title"] for v in p["visuals"]] for p in saved["report"]["pages"]] == [
        [v["title"] for v in p["visuals"]] for p in before["pages"]
    ]
    assert "undo" not in json.dumps(saved).lower()
    assert controller.open_project_path(tmp_path / "after.npa"), controller.statusMessage
    _tick()
    assert not controller.canUndo and not controller.canRedo
    assert _doc(controller)["pages"][0]["visuals"] == before["pages"][0]["visuals"]


def _old_project(tmp_path: Path):
    for name in ("ux95_old_project.npa", "ux95_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    return tmp_path / "ux95_old_project.npa"


def test_a_fix37_project_opens_unchanged_with_nothing_to_undo(tmp_path: Path) -> None:
    path = _old_project(tmp_path)
    saved = json.loads(path.read_text(encoding="utf-8"))["report"]["pages"]
    controller = _controller(tmp_path)
    controller._dirty = False  # no "unsaved changes" box
    assert controller.open_project_path(path), controller.statusMessage
    win = ux6._Window(controller)
    try:
        win.settle(0.8)
        assert not controller.canUndo, "drawing the opened report must not be a step"
        assert [v["title"] for v in controller._project["report"]["pages"][0]["visuals"]] == [v["title"] for v in saved[0]["visuals"]]
    finally:
        win.close()


def test_comparison_is_cheap_on_five_pages_of_twenty_visuals(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    for page in range(5):
        if page:
            controller.add_page()
        for n in range(20):
            controller.add_visual("card", f"card {page} {n}", 20 + 10 * n, 20, 200, 100)
    image = base64.b64encode(os.urandom(300_000)).decode("ascii")
    controller._project["report"]["pages"][0]["visuals"][0]["image_data"] = image
    controller._reset_report_history()
    start = time.perf_counter()
    for _ in range(50):
        controller._record_report_step()
    unchanged = (time.perf_counter() - start) * 1000 / 50
    times = []
    for n in range(20):
        controller._project["report"]["pages"][4]["visuals"][0]["x"] = n
        start = time.perf_counter()
        controller._record_report_step()
        times.append((time.perf_counter() - start) * 1000)
    changed = sorted(times)[len(times) // 2]
    print(f"undo comparison: unchanged {unchanged:.2f} ms, one visual changed {changed:.2f} ms")
    assert unchanged < 5 and changed < 5


# ---- the real window: keys and buttons ----
def _button(win, name: str):
    item = win.find(name)
    assert item is not None, f"no visible item {name}"
    return item


def _chord(win, standard=None, key=None, modifiers=None) -> None:
    if standard is not None:
        combo = QKeySequence.keyBindings(standard)[0][0]
        key, modifiers = combo.key(), combo.keyboardModifiers()
    QTest.keyClick(win.window, key, modifiers)
    # OI-208: the test key events leave Qt believing Ctrl / Shift is still held, and a later test's click then adds to the
    # selection instead of replacing it. A key release with no modifier puts that right.
    QTest.keyRelease(win.window, Qt.Key.Key_Control, Qt.KeyboardModifier.NoModifier)
    win.settle(0.4)


def _shot(win, name: str) -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for palette in ("dark", "light"):
        if palette == "light":
            win.app.setPalette(win.app.style().standardPalette())
        apply_simulated_palette(win.app, palette)
        win.settle(0.4)
        assert win.window.grabWindow().save(str(PNG_DIR / f"ux10_5_{name}_{palette}.png"))


def test_ui_keys_and_buttons_undo_and_redo(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    win = ux6._Window(controller)
    try:
        win.window.resize(1280, 800)
        win.settle(0.5)
        undo, redo = _button(win, "undoButton"), _button(win, "redoButton")
        assert not undo.property("enabled") and undo.property("disabledReason") == "Nothing to undo"
        assert not redo.property("enabled") and redo.property("disabledReason") == "Nothing to redo"
        for button in (undo, redo):
            label = button.property("contentItem")
            assert label.property("truncated") is False and label.width() >= label.implicitWidth()
        _shot(win, "nothing_to_undo")
        before = _doc(controller)
        controller.selectVisual("by product")
        win.settle(0.3)
        win.key(Qt.Key.Key_Delete)
        after = _doc(controller)
        assert after != before and undo.property("enabled")
        _chord(win, QKeySequence.StandardKey.Undo)
        assert _doc(controller) == before and win.find("chartCard_by product") is not None
        assert redo.property("enabled")
        _shot(win, "undone")
        _chord(win, QKeySequence.StandardKey.Redo)
        assert _doc(controller) == after
        _chord(win, QKeySequence.StandardKey.Undo)
        _chord(win, key=Qt.Key.Key_Y, modifiers=Qt.KeyboardModifier.ControlModifier)
        assert _doc(controller) == after
        win.click("undoButton")
        assert _doc(controller) == before
        win.click("redoButton")
        assert _doc(controller) == after
    finally:
        win.close()


def test_ui_no_undo_in_data_or_model_view_in_a_dialog_or_while_typing(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    controller.move_visual(_id(controller, "total"), 400, 320)
    win = ux6._Window(controller)
    try:
        moved = _doc(controller)
        for view in ("Data", "Model"):
            controller.setCurrentView(view)
            win.settle(0.5)
            _chord(win, QKeySequence.StandardKey.Undo)
            assert _doc(controller) == moved, f"Ctrl+Z acted in {view} view"
            assert not _button(win, "undoButton").property("enabled")
        controller.setCurrentView("Report")
        win.settle(0.5)
        dialog = win.window.findChild(QObject, "getDataDialog")
        QMetaObject.invokeMethod(dialog, "open")
        win.settle(0.8)
        assert dialog.property("visible")
        _chord(win, QKeySequence.StandardKey.Undo)
        assert _doc(controller) == moved, "Ctrl+Z acted while a dialog was open"
        QMetaObject.invokeMethod(dialog, "close")
        win.settle(0.8)
        field = win.find("reportFieldSearch")
        assert field is not None, "no text field to type in"
        win.click(field.objectName())
        QTest.keyClick(win.window, "a")
        win.settle(0.3)
        _chord(win, QKeySequence.StandardKey.Undo)
        assert _doc(controller) == moved, "Ctrl+Z in a focused text field undid a report change"
    finally:
        win.close()


# ---- round 2: an unchanged value is no step ----
def _state(controller) -> tuple:
    return _doc(controller), len(controller._history.undo_steps), len(controller._history.redo_steps)


def _steps(controller) -> tuple:
    """A shown default may now be saved (no undo step): only the two lists are compared for a visual property."""
    return _state(controller)[1:]


# OI-165: the keys a no-op may write into the saved report because the shown default is now stored. Every other difference fails.
NEW_DEFAULT_KEYS = {
    "background_color", "background_transparency", "border_color", "border_radius", "color", "data_label_color", "legend_position",
    "show_background", "show_border", "show_gridlines", "show_x_axis", "show_x_title", "show_y_axis", "show_y_title", "slicerSearch",
    "slicerSelectAll", "slicerSelection", "table_totals", "title_align", "title_color", "title_font_size", "tooltip_type",
}


def _saved_report(controller) -> dict:
    """The whole report as the project FILE holds it (picks and the active page are no undo step)."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "noop.npa"
        assert controller._save_to(path), controller.statusMessage
        report = json.loads(path.read_text(encoding="utf-8"))["report"]
    report.pop("active_page_id", None)
    report.pop("chart_types", None)
    for page in report["pages"]:
        for visual in page.get("visuals", []):
            for key in PICKS:
                visual.pop(key, None)
    return report


def _differences(before, after, at: str = "report") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        found = [f"{at}.{key} is gone" for key in before.keys() - after.keys()]
        found += [f"{at}.{key} is new: {after[key]!r}" for key in after.keys() - before.keys() if key not in NEW_DEFAULT_KEYS]
        return found + [d for key in before.keys() & after.keys() for d in _differences(before[key], after[key], f"{at}.{key}")]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [d for i, (a, b) in enumerate(zip(before, after)) for d in _differences(a, b, f"{at}[{i}]")]
    if isinstance(before, str) and isinstance(after, str) and before.startswith("#") and before.lower() == after.lower():
        return []  # the same colour: a re-typed hex value keeps its letters as typed
    return [] if before == after else [f"{at}: {before!r} -> {after!r}"]


def _with_redo(controller) -> None:
    controller.move_visual(_id(controller, "total"), 400, 320)
    _tick()
    assert controller.undo()
    assert controller.canRedo


def test_setting_the_shown_value_again_is_no_step_and_keeps_redo(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    _with_redo(controller)
    for title in ("by product", "region slicer", "detail", "total"):
        _select(controller, title)
        for group in controller.activeVisualPropertyGroups:
            pairs = [(item["key"], item["value"]) for item in group["properties"]]
            if group.get("toggleKey"):
                pairs.append((group["toggleKey"], group["toggleValue"]))
            for key, value in pairs:
                if key.startswith("cf_") or key == "actionTarget" or (key == "tooltip_page" and not value):
                    continue
                before, saved = _steps(controller), _saved_report(controller)
                controller.set_visual_property(key, value)
                _tick()
                assert _steps(controller) == before, f"{title}: {key}={value!r}: {controller.statusMessage}"
                assert _differences(saved, _saved_report(controller)) == [], f"{title}: {key}={value!r}"
    _select(controller, "by product")
    for key, value in (("show_title", True), ("title_font_size", 14), ("background_color", "#FFFFFF"),
                       ("background_color", "#ffffff")):
        before, saved = _steps(controller), _saved_report(controller)
        controller.set_visual_property(key, value)
        _tick()
        assert _steps(controller) == before, key
        assert _differences(saved, _saved_report(controller)) == [], key
    controller.add_page()
    _tick()
    assert controller.undo()
    page = _page_id(controller, 0)
    for name, act in {
        "theme": lambda: controller.set_report_theme("Default"),
        "page name": lambda: controller.rename_page(page, controller._project["report"]["pages"][0]["name"]),
        "page tooltip": lambda: controller.setPageTooltip(False),
        "drill keep all": lambda: controller.setDrillThroughKeepAll(True),
        "shown visual": lambda: controller.setVisualHidden(_id(controller, "total"), False),
        "interaction": lambda: controller.set_visual_interaction("by product", "total", "filter"),
        "same type": lambda: controller.set_visual_type("by product", _visual(controller, "by product")["type"]),
        "clear no filters": lambda: controller.clear_filters(),
    }.items():
        before, saved = _state(controller), _saved_report(controller)
        act()
        _tick()
        assert _state(controller) == before, f"{name}: {controller.statusMessage}"
        assert _differences(saved, _saved_report(controller)) == [], name


def test_focusing_the_format_boxes_in_and_out_is_no_step(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    _with_redo(controller)
    win = ux6._Window(controller)
    try:
        controller.selectVisual("by product")
        win.window.setProperty("activeVisualTab", "format")
        boxes_seen = set()
        for tab in ("Visual", "General"):
            win.window.setProperty("activeFormatSubTab", tab)
            win.settle(0.6)
            names = [i.objectName() for i in ux6._items(win.window.contentItem())
                     if i.objectName().startswith("visualProperty_") and i.isVisible()]
            for name in names:
                before, saved = _steps(controller), _saved_report(controller)
                win.find(name).forceActiveFocus()
                win.settle(0.05)
                assert win.find(name).property("activeFocus"), name
                win.window.contentItem().forceActiveFocus()
                win.settle(0.15)
                assert _steps(controller) == before, f"focus in and out of {name} made a step"
                assert _differences(saved, _saved_report(controller)) == [], name
                boxes_seen.add(name)
        assert len(boxes_seen) >= 10, boxes_seen
        assert controller.canRedo and not controller.canUndo
    finally:
        win.close()


def test_a_no_op_then_undo_then_redo_and_a_pending_change_then_a_no_op(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    start = _saved_report(controller)
    _select(controller, "by product")
    controller.set_visual_property("title_font_size", 18)
    _tick()
    changed = _saved_report(controller)
    assert changed != start
    controller.set_visual_property("title_font_size", 18)  # the no-op
    _tick()
    assert len(controller._history.undo_steps) == 1
    assert controller.undo()
    assert _differences(start, _saved_report(controller)) == []
    assert controller.redo()
    assert _differences(changed, _saved_report(controller)) == []

    controller.set_visual_property("title_font_size", 20)  # pending: the event loop has not seen it
    controller.set_visual_property("title_font_size", 20)  # the no-op
    _tick()
    assert len(controller._history.undo_steps) == 2
    assert controller.undo()
    assert _differences(changed, _saved_report(controller)) == []


# ---- round 2: a visual that comes back has its pick ----
def _picked_north(tmp_path: Path):
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    controller.toggle_cross_filter("region slicer", "North")
    _tick()
    return controller, f"{_sales(lambda r: r[0] == 'North'):,}", f"{_sales(lambda r: True):,}"


def test_a_deleted_slicer_comes_back_with_its_pick(tmp_path: Path) -> None:
    controller, north, everything = _picked_north(tmp_path)
    assert north != everything
    controller.remove_visual(_id(controller, "region slicer"))
    _tick()
    assert controller.visualCardData("total")["value"] == everything
    for _ in range(2):
        assert controller.undo()
        assert controller.slicerSettings("region slicer")["selected"] == ["North"]
        assert controller.visualCardData("total")["value"] == north
        assert controller.redo()
        assert controller._cross_filters == {}
        assert controller.visualCardData("total")["value"] == everything


def test_a_deleted_page_comes_back_with_its_picks(tmp_path: Path) -> None:
    controller, north, everything = _picked_north(tmp_path)
    controller.delete_page(_page_id(controller, 0))
    _tick()
    for _ in range(2):
        assert controller.undo()
        assert controller.slicerSettings("region slicer")["selected"] == ["North"]
        assert controller.visualCardData("total")["value"] == north
        assert controller.redo()
        assert controller._cross_filters == {}
    assert controller.undo()
    assert controller.visualCardData("total")["value"] == north


def test_undo_of_an_added_slicer_and_redo_keeps_the_pick_made_on_it(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller.remove_visual(_id(controller, "region slicer"))
    _tick()
    assert controller.undo()
    controller._reset_report_history()
    controller.remove_visual(_id(controller, "region slicer"))
    _tick()
    assert controller.undo()  # the slicer is back, then gets a pick, then the removal is redone and undone
    controller.toggle_cross_filter("region slicer", "North")
    _tick()
    assert controller.redo()
    assert controller.undo()
    assert controller._cross_filters == {"region slicer": ["North"]}


def test_ui_the_buttons_say_that_the_model_changed(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    win = ux6._Window(controller)
    try:
        undo, redo = _button(win, "undoButton"), _button(win, "redoButton")
        assert undo.property("disabledReason") == "Nothing to undo"
        controller.move_visual(_id(controller, "total"), 400, 320)
        win.settle(0.4)
        assert controller.renameField(_table_id(controller), "Product", "Item"), controller.statusMessage
        win.settle(0.6)
        assert not undo.property("enabled") and undo.property("disabledReason") == "Nothing to undo (the model changed)"
        assert redo.property("disabledReason") == "Nothing to redo (the model changed)"
        controller.move_visual(_id(controller, "total"), 420, 330)
        win.settle(0.4)
        assert undo.property("enabled") and redo.property("disabledReason") == "Nothing to redo"
    finally:
        win.close()


# ---- round 2: real mouse drag, and the chart before / deleted / undone ----
def test_ui_a_mouse_drag_is_one_step(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    win = ux6._Window(controller)
    try:
        before = _doc(controller)
        card = win.find("chartCard_by product")
        start = win._scene_point(card, 0.5, 0.04)  # the header strip moves the visual
        none = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(win.window, Qt.MouseButton.LeftButton, none, start)
        for n in range(1, 9):
            QTest.mouseMove(win.window, start + QPoint(10 * n, 6 * n), 20)
            win.settle(0.05)
        QTest.mouseRelease(win.window, Qt.MouseButton.LeftButton, none, start + QPoint(80, 48))
        win.settle(0.6)
        assert _doc(controller) != before, "the drag did not move the visual"
        assert len(controller._history.undo_steps) == 1
        _chord(win, QKeySequence.StandardKey.Undo)
        assert _doc(controller) == before and not controller.canUndo
    finally:
        win.close()


def test_ui_chart_before_delete_after_delete_and_after_undo(tmp_path: Path) -> None:
    controller = _report_controller(tmp_path)
    controller._reset_report_history()
    win = ux6._Window(controller)
    try:
        win.window.resize(1280, 800)
        win.settle(0.8)
        visual, numbers = _visual(controller, "by product"), controller.visualSeries("by product")
        assert numbers and win.find("chartCard_by product") is not None
        visual = copy.deepcopy(visual)
        _shot(win, "chart_before")
        controller.selectVisual("by product")
        win.settle(0.3)
        win.key(Qt.Key.Key_Delete)
        win.settle(0.6)
        assert win.find("chartCard_by product") is None
        _shot(win, "chart_deleted")
        _chord(win, QKeySequence.StandardKey.Undo)
        win.settle(0.6)
        assert win.find("chartCard_by product") is not None
        assert _visual(controller, "by product") == visual
        assert controller.visualSeries("by product") == numbers
        _shot(win, "chart_undone")
    finally:
        win.close()
