"""UX7.6: the Multi-row card (new visual) and the card with several fields (one callout tile per field).

Expected figures are plain Python on the synthetic rows below, never asked from the app. PNGs go to UX7_6_PNG_DIR
(default: a temp folder), never into the repo. Old-project fixture: tests/fixtures/ux76_cards_old_project.npa was written by
fix37 code (before the UX7.6 commits).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

PNG_DIR = Path(os.environ.get("UX7_6_PNG_DIR") or Path(tempfile.gettempdir()) / "ux7_6_png")
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Region, Product, Units, Sales
ROWS = [
    ("North", "A", 2, 10), ("North", "B", 3, 7), ("South", "A", 1, 5), ("South", "B", 4, 8), ("East", "A", 2, 3),
    ("East", "B", 5, 9), ("West", "A", 6, 12), ("West", "B", 1, 1), ("Central", "A", 2, 4),
]
REGIONS = sorted({r[0] for r in ROWS})  # Central, East, North, South, West


def _sum(index: int, keep=lambda row: True) -> int:
    return sum(row[index] for row in ROWS if keep(row))


def _text(number: float) -> str:  # how a whole number reads on a card (thousands separator, no decimals)
    return f"{number:,}"


def _controller(tmp_path: Path, rows=ROWS) -> StudioController:
    source = tmp_path / "sales.csv"
    source.write_text("Region,Product,Units,Sales\n" + "".join(",".join(str(v) for v in row) + "\n" for row in rows), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _visual(controller: StudioController, v_type: str, title: str, fields: list[str], x: int = 20, y: int = 20, w: int = 320, h: int = 260) -> None:
    controller.add_visual(v_type, title, x, y, w, h)
    for name in fields:
        controller.add_field_to_well("Fields", name)
    controller.selectVisual(title)


def _rows(controller: StudioController, title: str) -> list[tuple[str, list[tuple[str, str]]]]:
    data = controller.visualCardData(title)
    assert data["kind"] == "multiRow"
    return [(row["title"], [(cell["label"], cell["value"]) for cell in row["cells"]]) for row in data["rows"]]


# ---- Part A: the Multi-row card --------------------------------------------------------------------------------------
def test_a_one_row_per_region_with_the_sum_of_every_other_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales", "Units"])
    want = [(region, [("Sales", _text(_sum(3, lambda r, g=region: r[0] == g))), ("Units", _text(_sum(2, lambda r, g=region: r[0] == g)))]) for region in REGIONS]
    assert _rows(controller, "mrc") == want
    assert controller.visualCardData("mrc")["category"] == "Region"


def test_a_the_text_field_may_sit_anywhere_in_the_well(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Sales", "Region", "Units"])
    got = _rows(controller, "mrc")
    assert [title for title, _ in got] == REGIONS
    assert [label for label, _ in got[0][1]] == ["Sales", "Units"]  # the field order of the well, without the text field
    assert [cells[0][1] for _, cells in got] == [_text(_sum(3, lambda r, g=g: r[0] == g)) for g in REGIONS]


def test_a_numbers_only_draw_one_row_of_totals(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Sales", "Units"])
    assert _rows(controller, "mrc") == [("", [("Sales", _text(_sum(3))), ("Units", _text(_sum(2)))])]
    assert controller.visualCardData("mrc")["category"] == ""


def test_a_a_second_text_field_counts_its_rows_and_an_average_follows_the_field_setting(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Product", "Sales"])
    got = dict(_rows(controller, "mrc"))
    for region in REGIONS:
        assert got[region][0] == ("Product", _text(sum(1 for r in ROWS if r[0] == region)))  # the count of the region's rows
    controller.set_field_aggregation("Fields", "Sales", "average")
    got = dict(_rows(controller, "mrc"))
    for region in REGIONS:
        values = [r[3] for r in ROWS if r[0] == region]
        mean = sum(values) / len(values)
        assert got[region][1][1] == (_text(int(mean)) if mean == int(mean) else f"{mean:,.2f}")


def test_a_no_field_and_no_rows_say_so(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("multiRowCard", "mrc", 20, 20, 300, 260)
    data = controller.visualCardData("mrc")
    assert data["rows"] == [] and data["message"] == "Add fields"
    _visual(controller, "multiRowCard", "mrc2", ["Region", "Sales"])
    controller.add_visual("slicer", "Pick", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "Product")
    controller.toggle_cross_filter("Pick", "A")
    controller.toggle_cross_filter("Pick", "A")  # selected, then cleared: all rows again
    assert [title for title, _ in _rows(controller, "mrc2")] == REGIONS


def test_a_a_slicer_and_a_chart_selection_filter_it_like_a_card(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales"])
    controller.add_visual("slicer", "Pick", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "Product")
    controller.toggle_cross_filter("Pick", "A")
    got = _rows(controller, "mrc")
    assert got == [(g, [("Sales", _text(_sum(3, lambda r, g=g: r[0] == g and r[1] == "A")))]) for g in REGIONS]
    controller.add_visual("column", "bars", 400, 400, 400, 260)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.toggle_cross_filter("bars", "North")
    assert _rows(controller, "mrc") == [("North", [("Sales", _text(_sum(3, lambda r: r[0] == "North" and r[1] == "A")))])]


def test_a_a_large_table_gets_the_refusal_text_not_an_empty_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales"])
    monkeypatch.setattr(controller, "_store_tables_loaded", lambda: True)
    data = controller.visualCardData("mrc")
    assert data["kind"] == "message" and "not available for large-data tables" in data["message"]


def test_a_saved_keys_and_reopen(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales", "Units"])
    assert controller.set_field_aggregation("Fields", "Units", "average") is None
    out = tmp_path / "mrc.npa"
    assert controller._save_to(out), controller.statusMessage
    saved = next(v for v in json.loads(out.read_text(encoding="utf-8"))["report"]["pages"][0]["visuals"] if v["title"] == "mrc")
    assert saved["type"] == "multiRowCard"
    assert saved["fields"] == {"Fields": ["Region", "Sales", "Units"]}
    assert saved["field_aggregations"] == {"Region": "count", "Sales": "sum", "Units": "average"}
    other = tmp_path / "again"
    other.mkdir()
    reopened = StudioController(ux6._app(), QSettings(str(other / "u.ini"), QSettings.Format.IniFormat))
    assert reopened.open_project_path(out), reopened.statusMessage
    got = _rows(reopened, "mrc")
    assert [title for title, _ in got] == REGIONS
    assert got[0][1][0] == ("Sales", _text(_sum(3, lambda r: r[0] == "Central")))


def test_a_type_switch_between_the_cards_keeps_the_fields(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units"])
    controller.set_visual_type("Card", "multiRowCard")
    page = controller._active_page()
    visual = next(v for v in page["visuals"] if v["type"] == "multiRowCard")
    assert visual["fields"]["Fields"] == ["Sales", "Units"]
    assert visual["title"] == "Multi-row card"  # the default title follows the type
    controller.set_visual_type(visual["title"], "card")
    assert next(v for v in page["visuals"] if v["type"] == "card")["fields"]["Fields"] == ["Sales", "Units"]


# ---- the real window: the gallery, the pane and the picture ----------------------------------------------------------
def _texts(win: ux6._Window, prefix: str) -> dict[str, str]:
    out = {}
    for item in ux6._items(win.window.contentItem()):
        name = item.objectName()
        if name.startswith(prefix) and item.isVisible():
            out[name] = str(item.property("text"))
    return out


class _Win(ux6._Window):
    def shot(self, name: str, palette: str = "light") -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        if palette == "light":
            self.app.setPalette(self.app.style().standardPalette())
        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        PNG_DIR.mkdir(parents=True, exist_ok=True)
        path = PNG_DIR / f"ux7_6_{name}_{palette}.png"
        assert self.window.grabWindow().save(str(path))
        return path


def test_ui_a_the_gallery_adds_a_multi_row_card_and_it_draws_the_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    win = _Win(controller)
    try:
        controller.begin_new_visual()
        win.settle(0.4)
        assert win.find("visualTypeButton_multiRowCard") is not None, "no Multi-row card in the gallery"
        win.click("visualTypeButton_multiRowCard")
        assert controller.selectedChartType == "multiRowCard" and controller.selectedVisual == "Multi-row card"
        assert [w["name"] for w in controller.activeVisualWells] == ["Fields", "Tooltips"]
        for name in ("Region", "Sales", "Units"):  # what the drop handler of the Fields well calls
            controller.add_field_to_well("Fields", name)
        win.settle(0.6)
        titles = _texts(win, "multiRowTitle_Multi-row card_")
        assert [titles[f"multiRowTitle_Multi-row card_{i}"] for i in range(len(REGIONS))] == REGIONS
        values = _texts(win, "multiRowValue_Multi-row card_")
        labels = _texts(win, "multiRowLabel_Multi-row card_")
        for i, region in enumerate(REGIONS):
            assert values[f"multiRowValue_Multi-row card_{i}_0"] == _text(_sum(3, lambda r, g=region: r[0] == g))
            assert values[f"multiRowValue_Multi-row card_{i}_1"] == _text(_sum(2, lambda r, g=region: r[0] == g))
            assert labels[f"multiRowLabel_Multi-row card_{i}_0"] == "Sales" and labels[f"multiRowLabel_Multi-row card_{i}_1"] == "Units"
        win.shot("multi_row_card", "light")
        win.shot("multi_row_card", "dark")
    finally:
        _restore_light()
        win.close()


def _restore_light() -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    apply_simulated_palette(ux6._app(), "light")


def test_ui_a_rows_that_do_not_fit_scroll(tmp_path: Path) -> None:
    many = [(f"R{i:02d}", "A", 1, i) for i in range(30)]
    controller = _controller(tmp_path, many)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales"], 20, 20, 300, 200)
    win = _Win(controller)
    try:
        win.settle(0.6)
        flick = win.find("multiRowFlick_mrc")
        assert flick is not None
        assert flick.property("contentHeight") > flick.property("height") * 2  # 30 rows do not fit in 200 px
        assert flick.property("contentY") == 0
        flick.setProperty("contentY", float(flick.property("contentHeight")) - float(flick.property("height")))
        win.settle(0.4)
        assert flick.property("contentY") > 0
        win.shot("multi_row_scrolled", "light")
        titles = _texts(win, "multiRowTitle_mrc_")
        assert titles["multiRowTitle_mrc_29"] == "R29"  # the last row exists in the list, reached by scrolling
    finally:
        win.close()
