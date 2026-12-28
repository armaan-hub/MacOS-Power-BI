"""UX14.3: tables, cards, slicers, buttons and panes (OI-241, 240, 068, 066, 040, 144, 164, 084, 136, UI-024).

The REAL app offscreen; expected values are plain Python on the synthetic rows. PNGs (dark and light) go to
UX14_3_PNG_DIR (default: a temp folder). Old-project fixture: tests/fixtures/ux143_panes_project.npa, written by fix37 code.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import test_ux14_charts as t14  # noqa: E402
from PySide6.QtCore import QObject, QPoint, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

PNG_DIR = Path(os.environ.get("UX14_3_PNG_DIR") or Path(tempfile.gettempdir()) / "ux14_3_png")
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ux143_panes_project.npa"
# Region, Units, Sales
ROWS = [("North", 2, 1250000), ("South", 1, 2500000), ("North", 3, 750000), ("East", 4, 500000)]
REGIONS = sorted({r[0] for r in ROWS})


def _sum(index, region=None):
    return sum(r[index] for r in ROWS if region in (None, r[0]))


def _controller(tmp_path):
    return t14._from_csv(tmp_path, "Region,Units,Sales", ROWS, "sales")


class _Win(t14._Win):
    def shots(self, name):
        t14.PNG_DIR, kept = PNG_DIR, t14.PNG_DIR
        try:
            super().shots(name)
        finally:
            t14.PNG_DIR = kept

    def select(self, title):
        self.controller.selectVisual(title)
        self.settle(0.5)


def _visual(controller, title):
    return next(v for v in controller._active_page()["visuals"] if v["title"] == title)


def _reopen(tmp_path, path):
    controller = t14.ux85.StudioController(t14.ux85.ux6._app(), QSettings(str(tmp_path / "re.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(path)
    return controller


def _old_project(tmp_path):
    """The fix37 project as written, its CSV linked into tmp_path: the saved temp path does not outlive a temp clean-up."""
    csv_path = tmp_path / "sales.csv"
    # The CSV the fixture was written from was never kept: its columns are Region, Amount, with North, South, East in file order.
    csv_path.write_text("Region,Amount\nNorth,20\nSouth,30\nEast,10\n", encoding="utf-8")
    project = json.loads(FIXTURE.read_text(encoding="utf-8"))
    project["data_sources"][0]["path"] = str(csv_path)
    return project


# ---- OI-241 ----
def test_multi_row_card_takes_a_measure_beside_a_column(tmp_path):
    from analytics_studio.controller import _visual_measure_binding

    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    measure = _visual_measure_binding("Total Sales")
    want = [(g, [("Total Sales", f"{_sum(2, g):,}"), ("Units", f"{_sum(1, g):,}")]) for g in REGIONS]
    for title, order in (("first", ["Region", measure, "Units"]), ("last", [measure, "Region", "Units"])):
        t14._add(controller, "multiRowCard", title, 20, 20, 320, 260, *[("Fields", f) for f in order])
        data = controller.visualCardData(title)
        got = [(row["title"], [(c["label"], c["value"]) for c in row["cells"]]) for row in data["rows"]]
        assert got == want, (title, controller.statusMessage, got)
    win = _Win(controller)
    try:
        assert win.find("multiRowValue_first_0_0").property("text") == f"{_sum(2, 'East'):,}"
        win.shots("241_multi_row")
    finally:
        win.close()


# ---- OI-240 ----
def test_table_numbers_read_like_the_matrix(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "table", "t", 20, 20, 360, 240, ("Fields", "Region"), ("Fields", "Sales"))
    t14._add(controller, "matrix", "m", 420, 20, 360, 240, ("Rows", "Region"), ("Values", "Sales"))
    table = {r["values"][0]: r["values"][1] for r in controller.visualTableData("t")["rows"]}
    matrix = {r["values"][0]: r["values"][1] for r in controller.visualMatrixData("m")["rows"]}
    want = {g: f"{_sum(2, g):,}" for g in REGIONS}
    assert table == want and {g: matrix[g] for g in REGIONS} == want
    controller.selectVisual("t")
    controller.set_visual_property("table_totals", True)
    assert controller.visualTableTotals("t")["cells"][1] == f"{_sum(2):,}"
    win = _Win(controller)
    try:
        win.shots("240_table_numbers")
    finally:
        win.close()


def test_a_table_with_a_measure_keeps_the_separators_beside_it(tmp_path):
    from analytics_studio.controller import _visual_measure_binding

    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    t14._add(controller, "table", "t", 20, 20, 420, 260, ("Fields", "Region"), ("Fields", "Sales"),
             ("Fields", _visual_measure_binding("Total Sales")))
    got = [r["values"] for r in controller.visualTableData("t")["rows"]]
    sums: dict = {}  # OI-707: one row per region, the number column summed
    for row in ROWS:
        sums[row[0]] = sums.get(row[0], 0) + row[2]
    want = [[g, f"{v:,}", f"{v:,}"] for g, v in sums.items()]
    assert got == want, controller.statusMessage


# ---- OI-068 ----
def test_header_sort_is_saved_and_the_old_project_opens_unsorted(tmp_path):
    copy = tmp_path / "old.npa"
    copy.write_text(json.dumps(_old_project(tmp_path)), encoding="utf-8")
    old = _reopen(tmp_path, copy)
    assert [r["values"][0] for r in old.visualTableData("bars")["rows"]] == ["North", "South", "East"]
    old.toggleVisualTableSort("bars", "Amount")
    old.toggleVisualTableSort("bars", "Amount")
    saved = tmp_path / "sorted.npa"
    assert old._save_to(saved)
    again = _reopen(tmp_path, saved)
    data = again.visualTableData("bars")
    assert [r["values"][0] for r in data["rows"]] == ["South", "North", "East"]
    assert (data["sort_column"], data["sort_direction"]) == ("Amount", "desc")


def test_a_header_sort_is_one_undo_step(tmp_path):  # OI-269 (was: no step)
    controller = _controller(tmp_path)
    t14._add(controller, "table", "t", 20, 20, 360, 240, ("Fields", "Region"), ("Fields", "Sales"))
    controller._record_report_step()
    steps = len(controller._history.undo_steps)
    controller.toggleVisualTableSort("t", "Region")
    controller._record_report_step()
    assert len(controller._history.undo_steps) == steps + 1
    controller.selectVisual("t")
    controller.set_visual_property("title", "renamed")
    controller._record_report_step()
    assert controller.undo()
    assert [r["values"][0] for r in controller.visualTableData("t")["rows"]] == sorted(REGIONS, key=str.casefold)  # the rename is undone, the sort stays


def test_a_chart_offers_value_fields_only_and_a_table_header_sorts_text_by_text(tmp_path):
    rows = [("Central", 30, 1), ("West", 10, 2), ("East", 20, 3), ("North", 5, 4), ("West", 1, 5)]
    controller = t14._from_csv(tmp_path, "Name,Value,Other", rows)
    t14._add(controller, "column", "c", 20, 20, 420, 300, ("X-axis", "Name"), ("Y-axis", "Value"))
    assert controller.visualSortFields("c") == []  # as on fix37: one value field, no text column
    t14._add(controller, "column", "two", 460, 20, 420, 300, ("X-axis", "Name"), ("Y-axis", "Value"), ("Y-axis", "Other"))
    assert controller.visualSortFields("two") == ["Value", "Other"]
    t14._add(controller, "table", "t", 20, 340, 420, 300, ("Fields", "Name"), ("Fields", "Value"))
    names = {r[0] for r in rows}
    for want in (sorted(names, key=str.casefold), sorted(names, key=str.casefold, reverse=True)):
        controller.toggleVisualTableSort("t", "Name")
        assert [r["values"][0] for r in controller.visualTableData("t")["rows"]] == want
    controller.selectVisual("c")
    controller.set_visual_sort({"sort_order": "desc", "sort_by": "value"})
    win = _Win(controller)
    try:
        win.select("c")
        QTest.mouseMove(win.window, QPoint(5, 890), delay=20)
        win.settle(0.4)
        win.click("visualHeader_more")
        items = {i.objectName(): i for i in win.popup_items("visualHeader_menu") if i.objectName().startswith("visualHeader_")}
        marked = items["visualHeader_sortDesc"]
        assert marked.property("checked") is True
        assert str(marked.property("markColor").name()) == "#0c5a52", "the active sort has no theme mark"
        win.shots("068_more_menu")
    finally:
        win.close()


def test_the_topmost_of_two_overlapping_visuals_gets_the_hover_header(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "table", "under", 40, 80, 360, 240, ("Fields", "Region"))
    t14._add(controller, "table", "over", 60, 100, 360, 240, ("Fields", "Sales"))
    top = _visual(controller, "over")["id"]
    controller.selectVisual("")
    win = _Win(controller)
    try:
        item = win.find("chartCanvas_over") or win.find("tableCard_over")
        assert item is not None
        QTest.mouseMove(win.window, QPoint(5, 890), delay=20)
        win.settle(0.3)
        QTest.mouseMove(win.window, win.point(item), delay=30)
        win.settle(0.6)
        assert str(win.window.property("hoveredVisualId")) == str(top)
    finally:
        win.close()


# ---- OI-066 ----
def test_a_chosen_bar_colour_is_kept_and_the_default_still_darkens(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "table", "t", 20, 20, 360, 240, ("Fields", "Region"), ("Fields", "Sales"))
    controller.selectVisual("t")
    for key, value in (("cf_field", "Sales"), ("cf_databars", True), ("cf_background", True),
                       ("cf_background_min_color", "#888888"), ("cf_background_max_color", "#888888")):
        controller.set_visual_property(key, value)

    def colours():
        return {r["formats"][1]["bar_color"].upper() for r in controller.visualTableData("t")["rows"]}

    assert "#118DFF" not in colours()  # the untouched default is darkened against a grey cell
    controller.set_visual_property("cf_databars_positive_color", "#118DFF")
    assert colours() == {"#118DFF"}
    saved = tmp_path / "chosen.npa"
    assert controller._save_to(saved)
    again = _reopen(tmp_path, saved)
    assert {r["formats"][1]["bar_color"].upper() for r in again.visualTableData("t")["rows"]} == {"#118DFF"}


def test_an_old_default_bar_colour_off_white_still_darkens(tmp_path):
    def contrast(first, second):
        def light(colour):
            parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        high, low = sorted((light(first), light(second)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    project = _old_project(tmp_path)  # fix37's project: #118DFF saved with no "chosen" mark
    rules = project["report"]["pages"][0]["visuals"][0]["conditional_formats"]["Amount"]
    rules["background"] = {"min_color": "#888888", "max_color": "#888888"}
    copy = tmp_path / "old.npa"
    copy.write_text(json.dumps(project))
    old = _reopen(tmp_path, copy)
    assert contrast("#118DFF", "#888888") < 3  # the plain colour does not read on this cell
    shown = {r["formats"][1]["bar_color"] for r in old.visualTableData("bars")["rows"]}
    assert shown and all(c.upper() != "#118DFF" and contrast(c, "#888888") >= 3 for c in shown), shown


# ---- OI-040 ----
def test_the_slicer_gridlines_switch_knob_is_inside_its_track(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "slicer", "s", 20, 20, 220, 260, ("Fields", "Region"))
    win = _Win(controller)
    try:
        win.select("s")
        _open_format_pane(win)
        switch = win.find("formatCardToggle_Gridlines")
        assert switch is not None, "no Gridlines switch in the slicer Format pane"
        track = switch.property("indicator")
        knob = max((c for c in track.childItems() if c.isVisible()), key=lambda c: c.height())
        for item in (knob, track):
            left = item.mapToItem(switch, QPointF(0, 0))
            assert left.x() >= -0.5 and left.x() + item.width() <= switch.width() + 0.5, (left.x(), item.width(), switch.width())
        at = knob.mapToItem(track, QPointF(0, 0))
        inset = float(track.property("padding") or 0)  # a PaddedRectangle paints only inside its padding
        assert at.x() >= -0.5 and at.x() + knob.width() <= track.width() + 0.5, (at.x(), knob.width(), track.width())
        assert at.y() >= inset - 0.5 and at.y() + knob.height() <= track.height() - inset + 0.5, (
            "the knob is larger than the painted track", knob.height(), track.height() - 2 * inset)
        win.shots("040_switch")
    finally:
        win.close()


def _open_format_pane(win):
    win.click("visualTab_format")
    win.settle(0.6)


# ---- OI-164 (b) ----
def test_no_undo_step_for_nothing_changed(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "card", "k", 20, 20, 200, 120, ("Fields", "Sales"))
    t14._add(controller, "column", "c", 300, 20, 360, 240, ("X-axis", "Region"), ("Y-axis", "Sales"))
    controller._record_report_step()
    steps = len(controller._history.undo_steps)
    controller.selectVisual("k")
    controller.set_visual_property("show_title", True)
    controller._record_report_step()
    assert len(controller._history.undo_steps) == steps, "a key that is not in the card's pane added a step"
    controller.selectVisual("c")
    drawn = controller.visualSeries("c")
    assert [p["value"] for p in drawn] == sorted((float(_sum(2, g)) for g in REGIONS), reverse=True)
    controller.set_visual_sort({"sort_order": "desc", "sort_by": "value"})  # the order it already draws
    controller._record_report_step()
    assert len(controller._history.undo_steps) == steps, "choosing the order already drawn added a step"
    controller.set_visual_sort({"sort_order": "asc", "sort_by": "value"})
    controller._record_report_step()
    assert len(controller._history.undo_steps) == steps + 1


# ---- OI-084 ----
def test_back_from_drill_through_clears_the_status_bar(tmp_path):
    controller = _controller(tmp_path)
    t14._add(controller, "column", "c", 20, 20, 360, 240, ("X-axis", "Region"), ("Y-axis", "Sales"))
    controller.add_page()
    controller.setActivePage(1)
    name = controller._active_page_id
    assert controller.addDrillThroughField("Region"), controller.statusMessage
    controller.setActivePage(0)
    assert controller.drillThrough("c", "North", name), controller.statusMessage
    assert controller.statusMessage.startswith("Drill through to ")
    assert controller.drillThroughBack()
    assert "Drill through to" not in controller.statusMessage


# ---- OI-136 ----
def _two_bookmarks(controller):
    first, second = controller.addBookmark(), controller.addBookmark()
    assert controller.renameBookmark(first, "View") and controller.renameBookmark(second, "View")
    visual_id = controller.insertReportButton("bookmark")
    title = next(v["title"] for v in controller._active_page()["visuals"] if v["id"] == visual_id)
    controller.selectVisual(title)
    return first, second, visual_id, title


def _target(controller, title):
    card = controller._button_action_group(_visual(controller, title))
    return next(p for p in card["properties"] if p["key"] == "actionTarget")


def test_two_bookmarks_with_the_same_name_keep_the_chosen_one(tmp_path):
    controller = _controller(tmp_path)
    first, second, visual_id, title = _two_bookmarks(controller)
    options = _target(controller, title)["options"]
    assert len(set(options)) == 2, options
    controller.set_visual_property("actionTarget", options[1])
    assert _visual(controller, title)["actionTargetId"] == second
    assert _target(controller, title)["value"] == options[1]
    saved = tmp_path / "two.npa"
    assert controller._save_to(saved)
    again = _reopen(tmp_path, saved)
    again.selectVisual(title)
    assert _target(again, title)["value"] == options[1]
    again.selectVisual(title)
    again.set_visual_property("actionTarget", options[0])
    assert _visual(again, title)["actionTargetId"] == first


def test_the_disabled_button_reason_is_shown_whole(tmp_path):
    controller = _controller(tmp_path)
    win = _Win(controller)
    try:
        menu = win.popup("ribbonPopupMenu")
        menu.setProperty("menuType", "buttons")
        menu.metaObject().invokeMethod(menu, "open")
        win.settle(0.6)
        cut = []
        for item in win.popup_items("ribbonPopupMenu"):
            if item.property("truncated") is True and item.isVisible():
                cut.append(item.property("text"))
        win.shots("136_buttons_menu")
        assert not cut, cut
    finally:
        win.close()


def test_blank_button_with_page_navigation_by_ctrl_click_after_reopen(tmp_path):
    controller = _controller(tmp_path)
    controller.add_page()
    other = controller._active_page()["name"]
    controller.setActivePage(0)
    visual_id = controller.insertReportButton("blank")
    title = next(v["title"] for v in controller._active_page()["visuals"] if v["id"] == visual_id)
    controller.selectVisual(title)
    controller.set_visual_property("actionType", "Page navigation")
    controller.set_visual_property("actionTarget", other)
    saved = tmp_path / "nav.npa"
    assert controller._save_to(saved)
    again = _reopen(tmp_path, saved)
    again.selectVisual("")
    win = _Win(again)
    try:
        item = next(i for i in t14.ux85._items(win.window.contentItem())
                    if i.isVisible() and str(i.objectName()).startswith("reportButton") and i.width() > 0)
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, win.point(item))
        win.settle(0.6)
        assert again._active_page()["name"] == other, (item.objectName(), again.statusMessage)
    finally:
        win.close()


def test_the_loader_refuses_an_unknown_visual_type(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: shown.append(str(args[2])))
    controller = _controller(tmp_path)
    t14._add(controller, "card", "k", 20, 20, 200, 120, ("Fields", "Sales"))
    saved = tmp_path / "k.npa"
    assert controller._save_to(saved)
    text = saved.read_text(encoding="utf-8")
    bad = tmp_path / "bad.npa"
    bad.write_text(text.replace('"card"', '"holoCube"'), encoding="utf-8")
    fresh = t14.ux85.StudioController(t14.ux85.ux6._app(), QSettings(str(tmp_path / "f.ini"), QSettings.Format.IniFormat))
    assert not fresh.open_project_path(bad)
    assert shown and "holoCube" in shown[0], (shown, fresh.statusMessage)


# ---- UI-024 ----
def test_menu_bar_text_is_the_body_size(tmp_path):
    controller = _controller(tmp_path)
    win = _Win(controller)
    try:
        bar = win.window.findChild(QObject, "inWindowMenuBar")
        texts = [i for i in t14.ux85._items(bar) if i.property("text") in ("View", "Format", "Help", "&View", "&Format", "&Help")
                 and i.property("truncated") is not None]
        assert texts, "no menu bar text found"
        assert {i.property("font").pixelSize() for i in texts} == {11}
        win.shots("024_menu_bar")
    finally:
        win.close()


# ---- OI-240: the profile line of a large Duration column ----
def test_a_large_duration_profile_reads_as_durations(tmp_path):
    import test_ux12_duration as duration  # type: ignore

    app = t14.ux85.ux6._app()
    controller = duration.large(app, tmp_path, ["0.06:00:00", "1.12:00:00", "1.12:00:00"])
    assert duration.convert(app, controller, "Amount"), controller.statusMessage
    top = controller.profileColumn("Amount")["topValues"]
    assert [(t["value"], t["count"]) for t in top if t["value"] in ("06:00:00", "1.12:00:00")] == [
        ("1.12:00:00", 120), ("06:00:00", 60)], top  # 3 values, written 60 times
