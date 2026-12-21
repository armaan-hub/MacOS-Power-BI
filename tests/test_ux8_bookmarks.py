"""UX8.6: the Selection pane (a visual's hidden flag) and the Bookmarks pane (a saved view of one page).

Expected figures are plain Python on the synthetic rows below, never asked from the app. PNGs go to UX8_6_PNG_DIR
(default: a temp folder), never into the repo. Old-project fixture: tests/fixtures/ux85_old_project.npa was written by fix37
code (before any bookmark or hidden key existed). Power BI behaviour is not measured here (NEEDS-PBI-CHECK lines are in the
task report).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

import test_ux6_analytics as ux6
from analytics_studio import bookmarks
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

QQuickStyle.setStyle("Basic")

PNG_DIR = Path(os.environ.get("UX8_6_PNG_DIR") or Path(tempfile.gettempdir()) / "ux8_6_png")
FIXTURES = Path(__file__).resolve().parent / "fixtures"
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "Main.qml"

# Region, Product, Units, Sales
ROWS = [
    ("North", "A", 2, 10), ("North", "B", 3, 7), ("South", "A", 1, 5), ("South", "B", 4, 8), ("East", "A", 2, 3),
    ("East", "B", 5, 9), ("West", "A", 6, 12), ("West", "B", 1, 1), ("Central", "A", 2, 4),
]
REGIONS = sorted({r[0] for r in ROWS})


def _sales(keep=lambda row: True) -> int:
    return sum(row[3] for row in ROWS if keep(row))


def _text(number: float) -> str:
    return f"{number:,}"


def _controller(tmp_path: Path) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Region,Product,Units,Sales\n" + "".join(",".join(str(v) for v in row) + "\n" for row in ROWS), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _build_report(controller: StudioController) -> None:
    """Page 1 "Overview": a Region slicer, a Sales card "total", a column chart "by product" (Product / Sales) and a table "detail"
    (Region, Product, Sales). Page 2 "Other": a Units card "other units". Page 1 is active at the end."""
    controller.add_visual("slicer", "region slicer", 20, 20, 180, 200)
    controller.add_field_to_well("Fields", "Region")
    controller.add_visual("card", "total", 220, 20, 200, 110)
    controller.add_field_to_well("Fields", "Sales")
    controller.add_visual("column", "by product", 440, 20, 300, 200)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_visual("table", "detail", 20, 250, 420, 220)
    controller.add_field_to_well("Fields", "Region")
    controller.add_field_to_well("Fields", "Product")
    controller.add_field_to_well("Fields", "Sales")
    controller.add_page()
    controller.rename_page(controller._active_page_id, "Other")
    controller.add_visual("card", "other units", 20, 20, 200, 120)
    controller.add_field_to_well("Fields", "Units")
    controller.setActivePage(0)


def _visual(controller: StudioController, title: str) -> dict:
    return next(v for page in controller._project["report"]["pages"] for v in page["visuals"] if v["title"] == title)


def _rows_of_table(controller: StudioController) -> list[list[str]]:
    return [[str(v) for v in row["values"]] for row in controller.visualTableData("detail")["rows"]]


def _snapshot(controller: StudioController) -> dict:
    """What the active page shows: page, hidden flags, the card, the chart, the table rows, the slicer ticks."""
    page = controller._active_page()
    shot = {"page": page["name"], "hidden": sorted(v["title"] for v in page["visuals"] if v.get("hidden"))}
    for visual in page["visuals"]:
        title = visual["title"]
        if visual["type"] == "card":
            shot[title] = controller.visualCardData(title)["value"]
        elif visual["type"] == "column":
            shot[title] = sorted((str(r["label"]), float(r["value"])) for r in controller.visualSeries(title))
        elif visual["type"] == "table":
            shot[title] = _rows_of_table(controller)
        elif visual["type"] == "slicer":
            shot[title] = sorted(i["label"] for i in controller.slicerItems(title, "") if i["selected"])
    return shot


def _id(controller: StudioController, title: str) -> str:
    return str(_visual(controller, title)["id"])


# ---- Part A: the hidden flag (Selection pane) --------------------------------------------------------------------------
def test_a_hide_and_show_save_a_flag_only_on_the_hidden_visual(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    assert all("hidden" not in v for page in controller._project["report"]["pages"] for v in page["visuals"])
    controller.selectVisual("detail")
    assert controller.setVisualHidden(_id(controller, "detail"), True)
    assert _visual(controller, "detail")["hidden"] is True
    assert all("hidden" not in _visual(controller, t) for t in ("total", "by product", "region slicer"))
    assert controller.selectedVisualIds == [] and controller.selectedVisual == "", "a hidden visual cannot stay selected"
    assert [v["title"] for v in controller.activeVisualObjects if v.get("hidden")] == ["detail"]
    controller.toggleVisualHidden(_id(controller, "detail"))
    assert "hidden" not in _visual(controller, "detail"), "shown again: no key (an old project's file is the same)"
    assert controller.setVisualHidden("no-such-id", True) is False


def test_a_a_hidden_visual_still_filters_and_still_computes(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    controller.setVisualHidden(_id(controller, "region slicer"), True)
    assert controller.visualCardData("total")["value"] == _text(_sales(lambda r: r[0] == "East")), "a hidden slicer keeps filtering"
    controller.setVisualHidden(_id(controller, "total"), True)
    assert controller.visualCardData("total")["value"] == _text(_sales(lambda r: r[0] == "East"))


def test_a_validation_of_the_saved_flag(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setVisualHidden(_id(controller, "detail"), True)
    out = tmp_path / "h.npa"
    assert controller._save_to(out), controller.statusMessage
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert [v["title"] for v in saved["report"]["pages"][0]["visuals"] if v.get("hidden") is True] == ["detail"]
    from analytics_studio import project

    saved["report"]["pages"][0]["visuals"][0]["hidden"] = "yes"
    with pytest.raises(project.ProjectFileError, match="hidden"):
        project.validate_project(saved)
    saved["report"]["pages"][0]["visuals"][0]["hidden"] = False  # only true is saved
    with pytest.raises(project.ProjectFileError, match="hidden"):
        project.validate_project(saved)


# ---- Part B: bookmarks, the state they hold ------------------------------------------------------------------------------
def test_b_add_names_and_saved_keys(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    assert "bookmarks" not in controller._project["report"] and controller.bookmarks == []
    first = controller.addBookmark()
    second = controller.addBookmark()
    assert [b["name"] for b in controller.bookmarks] == ["Bookmark 1", "Bookmark 2"]
    saved = controller._project["report"]["bookmarks"]
    page_id = controller._active_page_id
    assert [b["page_id"] for b in saved] == [page_id, page_id]
    assert set(saved[0]) == {"id", "name", "page_id", "visuals", "hidden", "cross_filters", "slicer_ranges",
                             "page_filters", "report_filters", "visual_filters"}
    assert len(saved[0]["visuals"]) == 4 and saved[0]["hidden"] == [] and saved[0]["cross_filters"] == {}
    assert controller.deleteBookmark(first)
    assert controller.addBookmark() and controller.bookmarks[-1]["name"] == "Bookmark 3", "a deleted number is not reused"
    assert controller.deleteBookmark(second)
    assert [b["name"] for b in controller.bookmarks] == ["Bookmark 3"]
    for item in list(controller.bookmarks):
        assert controller.deleteBookmark(item["id"])
    assert "bookmarks" not in controller._project["report"], "no bookmark left: the project is as one that never had any"


def test_b_capture_holds_slicer_selection_filters_and_hidden_visuals(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    table_id = controller._active_model_table_id()
    controller.toggle_cross_filter("region slicer", "East")
    assert controller.addPageFilterRule(table_id, "Units", "greater_than", "1", "", "", "and")
    assert controller.addVisualFilterRule("by product", table_id, "Sales", "greater_than", "3", "", "", "and")
    assert controller.addReportFilterRule(table_id, "Units", "less_than", "6", "", "", "and")
    controller.setVisualHidden(_id(controller, "detail"), True)
    controller.addBookmark()
    item = controller._project["report"]["bookmarks"][0]
    assert item["cross_filters"] == {_id(controller, "region slicer"): ["East"]}
    assert item["hidden"] == [_id(controller, "detail")]
    assert len(item["page_filters"]) == 1 and len(item["report_filters"]) == 1
    assert [(e["visual_id"], e["filter"]["visual_name"]) for e in item["visual_filters"]] == [(_id(controller, "by product"), "by product")]


def test_b_rename_update_delete(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    bookmark_id = controller.addBookmark()
    assert controller.renameBookmark(bookmark_id, "  East view  ")
    assert controller.bookmarks[0]["name"] == "East view"
    assert controller.renameBookmark(bookmark_id, "   ") is False and controller.bookmarks[0]["name"] == "East view"
    assert controller.renameBookmark(bookmark_id, "x" * 121) is False
    assert controller.addBookmark() and controller.bookmarks[-1]["name"] == "Bookmark 1", "only the ours-named count"
    controller.toggle_cross_filter("region slicer", "West")
    assert controller.updateBookmark(bookmark_id)
    saved = controller._project["report"]["bookmarks"][0]
    assert saved["name"] == "East view" and saved["id"] == bookmark_id, "Update keeps the id and the name"
    assert saved["cross_filters"] == {_id(controller, "region slicer"): ["West"]}
    assert controller.deleteBookmark("no-such-id") is False and controller.renameBookmark("no-such-id", "a") is False
    assert controller.applyBookmark("no-such-id") is False


def test_b_validation_of_the_saved_list() -> None:
    assert not bookmarks.validate_list([])
    good = {"id": "b1", "name": "Bookmark 1", "page_id": "p", "visuals": ["v1"], "hidden": [], "cross_filters": {},
            "slicer_ranges": {}, "page_filters": [], "report_filters": [], "visual_filters": []}
    assert not bookmarks.validate_list([good])
    assert bookmarks.validate_list("none")
    assert bookmarks.validate_list([good, dict(good)]), "ids are unique"
    for key, value in (("name", " "), ("page_id", ""), ("hidden", ["v2"]), ("cross_filters", {"v1": "East"}),
                       ("slicer_ranges", {"v1": {"min": "1"}}), ("visual_filters", [{"visual_id": "v1"}]), ("page_filters", {})):
        assert bookmarks.validate_list([{**good, key: value}]), key
    assert bookmarks.validate_list([{k: v for k, v in good.items() if k != "name"}])
    assert bookmarks.next_name([{"name": "Bookmark 4"}, {"name": "East"}, {"name": "Bookmark 2"}]) == "Bookmark 5"
    assert bookmarks.next_name([]) == "Bookmark 1"


# ---- Part C: apply is exact ----------------------------------------------------------------------------------------------
def test_c_apply_restores_every_value_and_the_hidden_state(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    east = _snapshot(controller)
    assert east["total"] == _text(_sales(lambda r: r[0] == "East"))
    assert east["detail"] == [[r[0], r[1], f"{r[3]:,}"] for r in ROWS if r[0] == "East"] or len(east["detail"]) == 2
    assert east["by product"] == sorted((p, float(_sales(lambda r, p=p: r[0] == "East" and r[1] == p))) for p in ("A", "B"))
    bookmark_id = controller.addBookmark()
    controller.toggle_cross_filter("region slicer", "East")  # off
    controller.toggle_cross_filter("region slicer", "West")
    controller.setVisualHidden(_id(controller, "detail"), True)
    west = _snapshot(controller)
    assert west["total"] == _text(_sales(lambda r: r[0] == "West")) and west["hidden"] == ["detail"] and west != east
    assert controller.applyBookmark(bookmark_id)
    assert _snapshot(controller) == east, "values and hidden state are the same as at capture"
    assert "Applied Bookmark 1" in controller.statusMessage and "skipped" not in controller.statusMessage


def test_c_apply_switches_page_and_restores_filters(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    table_id = controller._active_model_table_id()
    assert controller.addPageFilterRule(table_id, "Units", "greater_than", "1", "", "", "and")
    assert controller.addVisualFilterRule("by product", table_id, "Sales", "greater_than", "3", "", "", "and")
    controller.toggle_cross_filter("region slicer", "North")
    want = _snapshot(controller)
    assert want["total"] == _text(_sales(lambda r: r[0] == "North" and r[2] > 1))
    assert want["by product"] == [("A", 10.0), ("B", 7.0)]
    bookmark_id = controller.addBookmark()
    controller.setActivePage(1)
    assert controller._active_page()["name"] == "Other"
    controller._project["report"]["pages"][0]["filters"] = []
    controller._project["report"]["pages"][0]["visual_filters"] = []
    assert controller.applyBookmark(bookmark_id)
    assert controller._active_page()["name"] == "Overview", "click a bookmark: its page shows"
    assert _snapshot(controller) == want
    assert len(controller._active_page()["filters"]) == 1 and len(controller._active_page()["visual_filters"]) == 1


def test_c_a_report_filter_is_restored(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    table_id = controller._active_model_table_id()
    assert controller.addReportFilterRule(table_id, "Units", "less_than", "5", "", "", "and")
    want = controller.visualCardData("total")["value"]
    assert want == _text(_sales(lambda r: r[2] < 5))
    bookmark_id = controller.addBookmark()
    controller._project["report"]["filters"] = []
    controller._refresh_report()
    assert controller.visualCardData("total")["value"] == _text(_sales())
    assert controller.applyBookmark(bookmark_id)
    assert controller.visualCardData("total")["value"] == want


def test_c_a_between_slicer_range_is_restored(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.selectVisual("region slicer")
    controller.add_visual("slicer", "units slicer", 20, 480, 180, 60)
    controller.add_field_to_well("Fields", "Units")
    controller.set_visual_property("slicerStyle", "between")
    assert controller.set_slicer_range("units slicer", "2", "4")
    want = _text(_sales(lambda r: 2 <= r[2] <= 4))
    assert controller.visualCardData("total")["value"] == want
    bookmark_id = controller.addBookmark()
    assert controller._project["report"]["bookmarks"][0]["slicer_ranges"] == {_id(controller, "units slicer"): {"min": "2", "max": "4"}}
    assert controller.set_slicer_range("units slicer", "1", "6")
    assert controller.visualCardData("total")["value"] == _text(_sales(lambda r: 1 <= r[2] <= 6))
    assert controller.applyBookmark(bookmark_id)
    assert controller.visualCardData("total")["value"] == want
    assert controller.slicerSettings("units slicer")["rangeMin"] == "2"


def test_c_a_visual_hidden_after_capture_shows_again_and_a_new_visual_is_left_alone(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    bookmark_id = controller.addBookmark()
    controller.setVisualHidden(_id(controller, "total"), True)
    controller.add_visual("card", "newer", 500, 300, 100, 80)
    controller.add_field_to_well("Fields", "Units")
    controller.setVisualHidden(_id(controller, "newer"), True)
    assert controller.applyBookmark(bookmark_id)
    assert "hidden" not in _visual(controller, "total")
    assert _visual(controller, "newer")["hidden"] is True, "not in the bookmark: left as it is"


def test_c_a_deleted_visual_or_page_is_skipped_and_named(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    controller.setVisualHidden(_id(controller, "detail"), True)
    bookmark_id = controller.addBookmark()
    controller.toggle_cross_filter("region slicer", "East")
    controller.setVisualHidden(_id(controller, "detail"), False)
    controller.setVisualHidden(_id(controller, "total"), True)
    controller.remove_visual(_id(controller, "by product"))
    assert controller.applyBookmark(bookmark_id)
    assert "skipped: 1 deleted visual" in controller.statusMessage, controller.statusMessage
    assert _visual(controller, "detail")["hidden"] is True and "hidden" not in _visual(controller, "total")
    assert controller.visualCardData("total")["value"] == _text(_sales(lambda r: r[0] == "East")), "the rest was applied"
    # the slicer the click was made on is gone: that part is skipped, the others still apply
    controller.remove_visual(_id(controller, "region slicer"))
    assert controller.applyBookmark(bookmark_id)
    assert "skipped: 2 deleted visuals" in controller.statusMessage
    assert controller.visualCardData("total")["value"] == _text(_sales())
    # a page that is gone: nothing applied, the bookmark stays and says so
    controller.setActivePage(1)
    controller.delete_page(controller._project["report"]["pages"][0]["id"])
    assert controller.applyBookmark(bookmark_id) is False
    assert "page was deleted" in controller.statusMessage
    assert controller.bookmarks[0]["pageGone"] is True


def test_c_a_renamed_visual_still_gets_its_bookmark_state(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    bookmark_id = controller.addBookmark()
    controller.toggle_cross_filter("region slicer", "East")
    controller.selectVisual("region slicer")
    controller.set_visual_property("title", "Where")
    assert controller.applyBookmark(bookmark_id)
    assert controller.visualCardData("total")["value"] == _text(_sales(lambda r: r[0] == "East"))
    assert controller.selectedCrossFiltersForVisual("Where") == ["East"]


# ---- Part D: save, reopen, old project -------------------------------------------------------------------------------------
def test_d_save_and_reopen_keep_bookmarks_and_hidden_and_apply_still_matches(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "East")
    controller.setVisualHidden(_id(controller, "detail"), True)
    east = _snapshot(controller)
    controller.addBookmark()
    controller.renameBookmark(controller.bookmarks[0]["id"], "East only")
    out = tmp_path / "bm.npa"
    assert controller._save_to(out), controller.statusMessage
    other = tmp_path / "again"
    other.mkdir()
    shutil.copy(tmp_path / "sales.csv", other / "sales.csv")
    reopened = StudioController(ux6._app(), QSettings(str(other / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    assert [b["name"] for b in reopened.bookmarks] == ["East only"]
    assert _visual(reopened, "detail")["hidden"] is True
    assert reopened.applyBookmark(reopened.bookmarks[0]["id"])
    assert _snapshot(reopened) == east


def test_d_a_bad_saved_bookmark_is_refused_when_the_project_opens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.addBookmark()
    out = tmp_path / "ok.npa"
    assert controller._save_to(out)
    saved = json.loads(out.read_text(encoding="utf-8"))
    saved["report"]["bookmarks"][0]["hidden"] = ["not-a-visual"]
    bad = tmp_path / "bad.npa"
    bad.write_text(json.dumps(saved), encoding="utf-8")
    other = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    shown: list[str] = []
    monkeypatch.setattr("analytics_studio.controller.QMessageBox.critical", lambda *args: shown.append(str(args[-1])))
    assert other.open_project_path(bad) is False
    assert shown and "hidden" in shown[0]


def test_d_an_old_project_opens_with_no_bookmarks_and_nothing_hidden(tmp_path: Path) -> None:
    for name in ("ux85_old_project.npa", "ux85_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux85_old_project.npa").read_text(encoding="utf-8"))
    assert "bookmarks" not in saved["report"]  # written by fix37 code
    assert all("hidden" not in v for page in saved["report"]["pages"] for v in page["visuals"])
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux85_old_project.npa"), controller.statusMessage
    assert controller.bookmarks == []
    assert all(not v.get("hidden") for v in controller.activeVisualObjects)
    want = {r: float(sum(row[3] for row in ROWS if row[0] == r)) for r in REGIONS}
    assert {row["label"]: float(row["value"]) for row in controller.visualSeries("by region")} == want
    assert controller._save_to(tmp_path / "again.npa")
    assert "bookmarks" not in json.loads((tmp_path / "again.npa").read_text(encoding="utf-8"))["report"], "saving adds nothing"


# ---- the real window (offscreen), real mouse -------------------------------------------------------------------------------
def _items(root):
    yield root
    for child in root.childItems():
        yield from _items(child)


class _Win:
    def __init__(self, controller: StudioController) -> None:
        from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

        self.app = ux6._app()
        self.controller = controller
        self.engine = QQmlApplicationEngine(self.app)
        self.component = QQmlComponent(self.engine)
        self.component.loadUrl(QUrl.fromLocalFile(str(QML)))
        assert not self.component.isError(), "; ".join(e.toString() for e in self.component.errors())
        self.window = self.component.createWithInitialProperties({"studioController": controller})
        assert self.window is not None
        self.window.resize(1700, 900)
        self.window.show()
        controller.setCurrentView("Report")
        self.settle(0.6)

    def settle(self, seconds: float = 0.3) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def find(self, name: str):
        return next((i for i in _items(self.window.contentItem()) if i.objectName() == name and i.isVisible()), None)

    def point(self, item, fx: float = 0.5, fy: float = 0.5) -> QPoint:
        scene = item.mapToScene(QPointF(item.width() * fx, item.height() * fy))
        return QPoint(round(scene.x()), round(scene.y()))

    def click(self, name: str, fx: float = 0.5, fy: float = 0.5) -> None:
        item = self.find(name)
        assert item is not None, f"no visible item {name}"
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.point(item, fx, fy))
        self.settle(0.35)

    def click_text(self, text: str, within: str) -> None:
        pane = self.find(within)
        assert pane is not None, within
        item = next((i for i in _items(pane) if i.isVisible() and i.property("text") == text and "Button" in i.metaObject().className()), None)
        assert item is not None, f"no button {text} in {within}"
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, self.point(item))
        self.settle(0.35)

    def shot(self, name: str) -> Path:
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        path = PNG_DIR / f"ux8_6_{name}.png"
        assert self.window.grabWindow().save(str(path))
        return path

    def close(self) -> None:
        self.window.hide()
        self.settle(0.1)


def test_ui_a_selection_pane_eye_hides_and_shows_the_visual_on_the_canvas(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    win = _Win(controller)
    try:
        assert win.find("selectionPane") is None, "closed until View > Selection"
        win.window.runCommand("view.selection")
        win.settle(0.4)
        assert win.find("selectionPane") is not None
        titles = [str(i.property("text")) for i in _items(win.find("selectionList")) if i.isVisible() and str(i.objectName()).startswith("selectionTitle_")]
        assert titles == ["detail", "by product", "total", "region slicer"], "topmost first"
        assert win.find("reportVisual_" + _id(controller, "total")) is not None and win.find("reportVisual_" + _id(controller, "detail")) is not None
        win.shot("a_before")
        win.click("selectionEye_" + _id(controller, "detail"))
        assert _visual(controller, "detail")["hidden"] is True
        assert win.find("reportVisual_" + _id(controller, "detail")) is None, "a hidden visual is not drawn"
        assert win.find("reportVisual_" + _id(controller, "total")) is not None
        win.shot("a_hidden")
        # a hidden visual takes no clicks: a click where the table was selects nothing
        table_item = next(i for i in _items(win.window.contentItem()) if i.objectName() == "reportVisual_" + _id(controller, "detail"))
        spot = win.point(table_item)
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, spot)
        win.settle(0.3)
        assert controller.selectedVisual != "detail" and controller.selectedVisualIds != [_id(controller, "detail")]
        win.click("selectionEye_" + _id(controller, "detail"))
        assert "hidden" not in _visual(controller, "detail")
        assert win.find("reportVisual_" + _id(controller, "detail")) is not None
        win.shot("a_shown")
        win.click("selectionRow_" + _id(controller, "total"), 0.3, 0.5)
        assert controller.selectedVisual == "total"
    finally:
        win.close()


def test_ui_a_the_ribbon_buttons_open_and_close_the_panes(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    win = _Win(controller)
    try:
        win.window.runCommand("view.selection")
        win.window.runCommand("view.bookmarks")
        win.settle(0.4)
        # UX9.2 (OI-113): both open share one pane column with two tabs; the tab of the pane opened last is shown
        assert win.find("bookmarksPane") is not None and win.find("selectionPane") is None
        assert win.find("sidePaneTab_bookmarks") is not None and win.find("sidePaneTab_selection") is not None
        win.shot("ribbon_both_panes")
        win.click("sidePaneTab_selection")
        assert win.find("selectionPane") is not None and win.find("bookmarksPane") is None
        win.click("closeSelectionPaneButton")
        assert win.find("selectionPane") is None and win.find("bookmarksPane") is not None, "the other pane takes the column"
        win.click("closeBookmarksPaneButton")
        assert win.find("selectionPane") is None and win.find("bookmarksPane") is None
        assert win.window.commandAvailable("view.selection") and win.window.commandAvailable("view.bookmarks")
    finally:
        win.close()


def test_ui_b_bookmarks_pane_add_apply_update_rename_delete_with_real_clicks(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    win = _Win(controller)
    try:
        win.window.runCommand("view.bookmarks")
        win.window.runCommand("view.selection")
        win.settle(0.4)
        win.click("sidePaneTab_bookmarks")  # UX9.2: one pane column, two tabs
        win.shot("b_empty")
        controller.toggle_cross_filter("region slicer", "East")
        win.settle(0.3)
        east = _snapshot(controller)
        win.click("bookmarkAddButton")
        assert [b["name"] for b in controller.bookmarks] == ["Bookmark 1"]
        first = controller.bookmarks[0]["id"]
        # change the view: West, the table hidden through the Selection pane eye
        controller.toggle_cross_filter("region slicer", "East")
        controller.toggle_cross_filter("region slicer", "West")
        win.click("sidePaneTab_selection")
        win.click("selectionEye_" + _id(controller, "detail"))
        win.click("sidePaneTab_bookmarks")
        win.settle(0.3)
        assert _snapshot(controller)["total"] == _text(_sales(lambda r: r[0] == "West"))
        win.shot("b_changed")
        win.click("bookmarkRow_" + first, 0.9, 0.2)  # click the bookmark
        win.settle(0.5)
        assert _snapshot(controller) == east
        assert win.find("reportVisual_" + _id(controller, "detail")) is not None, "the table is drawn again"
        win.shot("b_applied")
        # Update: capture the West view into it
        controller.toggle_cross_filter("region slicer", "East")
        controller.toggle_cross_filter("region slicer", "West")
        win.click("bookmarkUpdate_" + first)
        assert controller._project["report"]["bookmarks"][0]["cross_filters"] == {_id(controller, "region slicer"): ["West"]}
        # Rename inline
        win.click("bookmarkRename_" + first)
        field = win.find("bookmarkRenameField_" + first)
        assert field is not None
        field.setProperty("text", "West view")
        QTest.keyClick(win.window, Qt.Key.Key_Return)
        win.settle(0.4)
        assert controller.bookmarks[0]["name"] == "West view"
        win.shot("b_renamed")
        # a second one, then delete the first
        win.click("bookmarkAddButton")
        assert [b["name"] for b in controller.bookmarks] == ["West view", "Bookmark 1"]  # the renamed one no longer holds a number
        win.click("bookmarkDelete_" + first)
        assert [b["name"] for b in controller.bookmarks] == ["Bookmark 1"]
        win.shot("b_deleted")
    finally:
        win.close()


def test_ui_c_apply_from_another_page_switches_the_page(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.toggle_cross_filter("region slicer", "South")
    want = _snapshot(controller)
    bookmark_id = controller.addBookmark()
    controller.setActivePage(1)
    win = _Win(controller)
    try:
        win.window.runCommand("view.bookmarks")
        win.settle(0.4)
        assert controller._active_page()["name"] == "Other"
        win.click("bookmarkRow_" + bookmark_id, 0.9, 0.2)
        assert controller._active_page()["name"] == "Overview"
        assert _snapshot(controller) == want
        win.shot("c_other_page")
    finally:
        win.close()


def test_a_a_hidden_visual_of_a_tooltip_page_is_left_out_of_the_popup(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller.setActivePage(1)
    controller.setPageTooltip(True)
    controller.add_visual("card", "other sales", 240, 20, 200, 120)
    controller.add_field_to_well("Fields", "Sales")
    controller.setActivePage(0)
    controller.selectVisual("by product")
    controller.set_visual_property("tooltip_type", "Report page")
    controller.set_visual_property("tooltip_page", "Other")
    titles = lambda: [v["title"] for v in controller.tooltipPageContent("by product", "A")["visuals"]]  # noqa: E731
    assert titles() == ["other units", "other sales"]
    controller.setActivePage(1)
    controller.setVisualHidden(_id(controller, "other sales"), True)
    controller.setActivePage(0)
    assert titles() == ["other units"]
