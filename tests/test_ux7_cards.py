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


# ---- Part B: Card (new): several fields, one callout tile each ---------------------------------------------------------
def _tiles(controller: StudioController, title: str) -> list[tuple[str, str]]:
    data = controller.visualCardData(title)
    assert data["kind"] == "tiles"
    return [(tile["label"], tile["value"]) for tile in data["tiles"]]


def test_b_a_card_takes_several_fields_one_tile_each(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units", "Region"])
    assert controller.statusMessage != "A Card visual uses one field. Remove the current field to replace it."
    assert _tiles(controller, "Card") == [("Sales", _text(_sum(3))), ("Units", _text(_sum(2))), ("Region", _text(len(ROWS)))]  # a text field counts


def test_b_tiles_follow_a_slicer(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units"])
    controller.add_visual("slicer", "Pick", 700, 40, 260, 300)
    controller.add_field_to_well("Fields", "Region")
    controller.toggle_cross_filter("Pick", "North")
    assert _tiles(controller, "Card") == [("Sales", _text(_sum(3, lambda r: r[0] == "North"))), ("Units", _text(_sum(2, lambda r: r[0] == "North")))]


def test_b_format_pane_properties_are_saved_and_checked(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units"])
    keys = {p["key"]: p for group in controller.activeVisualPropertyGroups for p in group["properties"]}
    assert (keys["card_callout_size"]["value"], keys["card_show_label"]["value"], keys["card_tile_layout"]["value"]) == (24, True, "Row")
    controller.set_visual_property("card_callout_size", 30)
    controller.set_visual_property("card_show_label", False)
    controller.set_visual_property("card_tile_layout", "Column")
    data = controller.visualCardData("Card")
    assert (data["calloutSize"], data["showLabel"], data["layout"]) == (30.0, False, "Column")
    for key, bad in (("card_callout_size", 3), ("card_callout_size", "big"), ("card_callout_size", True), ("card_show_label", "no"), ("card_tile_layout", "Grid")):
        controller.set_visual_property(key, bad)
    visual = next(v for v in controller._active_page()["visuals"] if v["title"] == "Card")
    assert (visual["card_callout_size"], visual["card_show_label"], visual["card_tile_layout"]) == (30.0, False, "Column")
    out = tmp_path / "tiles.npa"
    assert controller._save_to(out), controller.statusMessage
    saved = next(v for v in json.loads(out.read_text(encoding="utf-8"))["report"]["pages"][0]["visuals"] if v["title"] == "Card")
    assert (saved["card_callout_size"], saved["card_show_label"], saved["card_tile_layout"]) == (30.0, False, "Column")
    assert saved["fields"] == {"Fields": ["Sales", "Units"]}


def test_b_a_one_field_card_has_no_callout_group_and_ignores_nothing_new(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales"])
    assert "card_callout_size" not in {p["key"] for g in controller.activeVisualPropertyGroups for p in g["properties"]}
    assert controller.visualCardData("Card") == {
        "label": "Sales", "value": _text(_sum(3)), "aggregation": "Sum", "highlight_value": "", "has_highlights": False,
    }
    controller.add_visual("column", "bars", 400, 400, 300, 200)
    controller.set_visual_property("card_show_label", False)  # a column chart refuses the card keys
    assert "card_show_label" not in next(v for v in controller._active_page()["visuals"] if v["title"] == "bars")


def test_b_an_old_project_with_one_field_cards_opens_with_the_same_cards(tmp_path: Path) -> None:
    for name in ("ux76_cards_old_project.npa", "ux76_cards_old_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    saved = json.loads((tmp_path / "ux76_cards_old_project.npa").read_text(encoding="utf-8"))
    assert not any(key.startswith("card_") for v in saved["report"]["pages"][0]["visuals"] for key in v)  # written before UX7.6
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux76_cards_old_project.npa"), controller.statusMessage
    rows = [("Total sales", 10 + 7 + 5 + 8 + 3 + 9), ("Regions", 6)]  # plain Python on tests/fixtures/ux76_cards_old_source.csv
    assert controller.visualCardData("Total sales") == {
        "label": "Sales", "value": _text(rows[0][1]), "aggregation": "Sum", "highlight_value": "", "has_highlights": False,
    }
    assert controller.visualCardData("Regions") == {
        "label": "Region", "value": _text(rows[1][1]), "aggregation": "Count", "highlight_value": "", "has_highlights": False,
    }
    controller.selectVisual("Total sales")
    assert not any(p["key"].startswith("card_") for g in controller.activeVisualPropertyGroups for p in g["properties"])


def test_ui_b_the_tiles_are_drawn_in_a_row_and_in_a_column(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units", "Region"], 20, 20, 400, 200)
    win = _Win(controller)
    try:
        win.settle(0.6)
        values = _texts(win, "cardTileValue_Card_")
        assert [values[f"cardTileValue_Card_{i}"] for i in range(3)] == [_text(_sum(3)), _text(_sum(2)), _text(len(ROWS))]
        labels = _texts(win, "cardTileLabel_Card_")
        assert [labels[f"cardTileLabel_Card_{i}"] for i in range(3)] == ["Sum of Sales", "Sum of Units", "Count of Region"]  # UX8.4 OI-079: was ["Sales", "Units", "Region"]
        tiles = [win.find(f"cardTile_Card_{i}") for i in range(3)]
        assert len({round(t.y()) for t in tiles}) == 1, "three tiles of a wide card sit in one row"
        win.shot("card_tiles_row", "light")
        controller.set_visual_property("card_tile_layout", "Column")
        win.settle(0.5)
        tiles = [win.find(f"cardTile_Card_{i}") for i in range(3)]
        assert len({round(t.x()) for t in tiles}) == 1 and len({round(t.y()) for t in tiles}) == 3, "a column stacks the tiles"
        controller.set_visual_property("card_show_label", False)
        win.settle(0.5)
        assert _texts(win, "cardTileLabel_Card_") == {}
        controller.set_visual_property("card_callout_size", 40)
        win.settle(0.5)
        assert win.find("cardTileValue_Card_0").property("font").pixelSize() == 40
        win.shot("card_tiles_column", "light")
        win.shot("card_tiles_column", "dark")
    finally:
        _restore_light()
        win.close()


# ---- the real app (a separate process driven like a user): add each visual from the gallery, drag fields into the well ----
def test_real_app_gallery_and_drag_for_card_and_multi_row_card(tmp_path: Path) -> None:
    import sys

    root = Path(__file__).resolve().parents[1]
    for extra in (root, root / "tools"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    from journeys import common
    from journeys.synthetic import write_sales_csv
    from studio_drive import StudioDriver

    csv_path = tmp_path / "sales.csv"
    rows = write_sales_csv(csv_path)
    units_by_region: dict[str, int] = defaultdict(int)
    for row in rows:
        units_by_region[row["Region"]] += int(row["Units"])
    total_units = sum(units_by_region.values())
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    with StudioDriver(palette="light", out=tmp_path / "drive") as d:
        d.resize(1280, 800)
        common.open_csv(d, csv_path)
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=60)
        d.click("name=workspaceNavigationButton_Report")
        d.wait("idle")
        # the new Multi-row card: gallery, then Region and Units dragged into Fields
        d.click("name=visualTypeButton_multiRowCard")
        d.wait("idle")
        for field in ("Region", "Units"):
            d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
            d.wait("idle")
        text = common.text_of(d, "name=cardVisual_Multi-row card")
        for region, units in sorted(units_by_region.items()):
            assert region in text and f"{units:,}" in text, (region, units, text[:400])
        d.shot(PNG_DIR / "ux7_6_real_multi_row_card.png", target="name=cardVisual_Multi-row card")
        # the card: Sales and Units dragged into one card, two tiles
        d.click("name=visualTypeButton_card")  # sets the selected visual to a card; the wells keep the fields
        d.wait("idle")
        text = common.text_of(d, "name=cardVisual_Card")
        assert f"{total_units:,}" in text, text[:400]
        d.shot(PNG_DIR / "ux7_6_real_card_after_switch.png", target="name=cardVisual_Card")
        assert not [e for e in d.logs(level="error")], d.logs(level="error")


# ---- Part C: type switches keep the fields ---------------------------------------------------------------------------
def test_c_switch_card_multi_row_card_and_a_chart_keeps_every_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units"])
    page = controller._active_page()

    def only() -> dict:
        return next(v for v in page["visuals"] if v["type"] in {"card", "multiRowCard", "column"})

    controller.set_visual_type(only()["title"], "multiRowCard")
    assert only()["type"] == "multiRowCard" and only()["fields"] == {"Fields": ["Sales", "Units"]}
    controller.set_visual_type(only()["title"], "column")
    assert only()["type"] == "column" and only()["fields"].get("Y-axis") == ["Sales", "Units"] and "Fields" not in only()["fields"]
    controller.set_visual_type(only()["title"], "card")  # a card takes several fields now: none is dropped on the way back
    assert only()["type"] == "card" and only()["fields"]["Fields"] == ["Sales", "Units"]
    assert _tiles(controller, only()["title"]) == [("Sales", _text(_sum(3))), ("Units", _text(_sum(2)))]
    controller.set_visual_type(only()["title"], "multiRowCard")
    assert only()["fields"]["Fields"] == ["Sales", "Units"]
    assert _rows(controller, only()["title"]) == [("", [("Sales", _text(_sum(3))), ("Units", _text(_sum(2)))])]


def test_c_the_aggregation_choice_of_a_field_survives_the_switch_and_applies_to_both_cards(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _visual(controller, "card", "Card", ["Sales", "Units"])
    controller.set_field_aggregation("Fields", "Units", "average")
    mean_units = sum(r[2] for r in ROWS) / len(ROWS)
    assert _tiles(controller, "Card")[1] == ("Units", f"{mean_units:,.2f}")
    controller.set_visual_type("Card", "multiRowCard")
    title = next(v["title"] for v in controller._active_page()["visuals"] if v["type"] == "multiRowCard")
    assert _rows(controller, title) == [("", [("Sales", _text(_sum(3))), ("Units", f"{mean_units:,.2f}")])]


# ---- UX13.1 (OI-078): a blank region row, a DAX measure per row, several text fields, scroll then resize ---------------------------------
def test_a_a_blank_region_is_one_extra_row_with_its_own_sums(tmp_path: Path) -> None:
    rows = [*ROWS, ("", "A", 2, 4), ("", "B", 1, 6)]
    controller = _controller(tmp_path, rows)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales", "Units"])
    got = _rows(controller, "mrc")
    assert len(got) == len(REGIONS) + 1
    named = {title: cells for title, cells in got if title in REGIONS}
    assert named == {g: [("Sales", _text(_sum(3, lambda r, g=g: r[0] == g))), ("Units", _text(_sum(2, lambda r, g=g: r[0] == g)))] for g in REGIONS}
    (blank,) = [(title, cells) for title, cells in got if title not in REGIONS]
    assert blank[0] != "" and blank[1] == [("Sales", _text(4 + 6)), ("Units", _text(2 + 1))]  # plain Python on the two blank-region rows
    # NEEDS-PBI-CHECK: the title the blank row carries and where it sits in the list are not asserted (the app says "(Blank)", last)


def test_a_a_measure_alone_gives_one_row_with_the_measure_total(tmp_path: Path) -> None:
    from analytics_studio.controller import _visual_measure_binding

    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    _visual(controller, "multiRowCard", "mrc", [_visual_measure_binding("Total Sales")])
    assert _rows(controller, "mrc") == [("", [("Total Sales", _text(_sum(3)))])]


@pytest.mark.xfail(strict=True, reason="OI-241: the Fields well of a Multi-row card takes a DAX measure only alone, so no measure can be shown per Region row")
def test_a_a_dax_measure_gives_one_value_per_row(tmp_path: Path) -> None:
    from analytics_studio.controller import _visual_measure_binding

    controller = _controller(tmp_path)
    assert controller.create_measure("Total Sales", "SUM(sales[Sales])")
    _visual(controller, "multiRowCard", "mrc", ["Region", _visual_measure_binding("Total Sales"), "Units"])
    want = [(g, [("Total Sales", _text(_sum(3, lambda r, g=g: r[0] == g))), ("Units", _text(_sum(2, lambda r, g=g: r[0] == g)))]) for g in REGIONS]
    assert _rows(controller, "mrc") == want


def test_a_three_text_fields_each_count_the_rows_of_the_first_one(tmp_path: Path) -> None:
    source = tmp_path / "sales.csv"
    cities = {"North": "Oslo", "South": "Rome", "East": "Kyiv", "West": "Lima", "Central": "Bern"}
    source.write_text("Region,Product,City,Units\n" + "".join(f"{r[0]},{r[1]},{cities[r[0]]},{r[2]}\n" for r in ROWS), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    _visual(controller, "multiRowCard", "mrc", ["Region", "Product", "City", "Units"])
    got = dict(_rows(controller, "mrc"))
    assert sorted(got) == REGIONS  # the first text field is the row title
    for region in REGIONS:
        count = _text(sum(1 for r in ROWS if r[0] == region))  # plain Python: the rows of the region
        assert got[region] == [("Product", count), ("City", count), ("Units", _text(_sum(2, lambda r, g=region: r[0] == g)))]


def test_ui_a_scroll_then_resize_keeps_the_rows_reachable(tmp_path: Path) -> None:
    many = [(f"R{i:02d}", "A", 1, i) for i in range(30)]
    controller = _controller(tmp_path, many)
    _visual(controller, "multiRowCard", "mrc", ["Region", "Sales"], 20, 20, 300, 200)
    visual_id = next(v["id"] for v in controller._active_page()["visuals"] if v["title"] == "mrc")
    from PySide6.QtCore import qInstallMessageHandler

    messages: list[str] = []
    previous = qInstallMessageHandler(lambda kind, context, text: messages.append(text))
    win = _Win(controller)
    try:
        win.settle(0.6)
        flick = win.find("multiRowFlick_mrc")
        assert flick is not None
        flick.setProperty("contentY", float(flick.property("contentHeight")) - float(flick.property("height")))
        win.settle(0.4)
        assert flick.property("contentY") > 0
        for height in (420, 120, 300):  # taller (everything may fit less), shorter, then in between
            controller.resize_visual(visual_id, 300, height)
            win.settle(0.5)
            flick = win.find("multiRowFlick_mrc")
            assert flick is not None
            top, bottom = float(flick.property("contentY")), float(flick.property("contentHeight")) - float(flick.property("height"))
            assert 0 <= top <= max(0.0, bottom) + 1, (height, top, bottom)  # never scrolled past the end into empty space
            assert flick.property("height") <= height
        titles = _texts(win, "multiRowTitle_mrc_")
        assert titles["multiRowTitle_mrc_0"] == "R00" and titles["multiRowTitle_mrc_29"] == "R29"
        controller.resize_visual(visual_id, 300, 200)
        win.settle(0.4)
        win.find("multiRowFlick_mrc").setProperty("contentY", 0.0)
        win.settle(0.3)
        assert win.find("multiRowFlick_mrc").property("contentY") == 0
        win.shot("multi_row_scroll_resize", "light")
        assert not [m for m in messages if "TypeError" in m or "ReferenceError" in m or "Binding loop" in m], messages[:3]  # no QML binding error
    finally:
        qInstallMessageHandler(previous)
        win.close()
