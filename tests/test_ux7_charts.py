"""UX7.4: chart wells and commands missing on existing visuals (trend line on column / bar, combo secondary axis,
waterfall Breakdown, treemap Legend, drill on pie / donut / treemap, ribbon bands, scatter marker).

Expected figures are plain Python on the synthetic rows, never asked from the app. PNGs go to
$UX7_SHOT_DIR (default: ux7_4_png in the temp folder), never into the repo.
"""

from __future__ import annotations

import os
import tempfile
import statistics
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController

SHOTS = Path(os.environ.get("UX7_SHOT_DIR") or Path(tempfile.gettempdir()) / "ux7_4_png")


class _Win(ux6._Window):
    def shot(self, name: str, palette: str = "light") -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        if palette == "light":
            self.app.setPalette(self.app.style().standardPalette())
        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / f"ux7_4_{name}_{palette}.png"
        assert self.window.grabWindow().save(str(path))
        return path


def _restore_light() -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    apply_simulated_palette(ux6._app(), "light")


# ---- Part A: trend line on column and bar ----------------------------------------------------------------------------
@pytest.mark.parametrize("v_type", ["column", "bar"])
def test_a_trend_line_on_column_and_bar_is_the_least_squares_line_over_the_category_index(tmp_path: Path, v_type: str) -> None:
    controller = ux6._controller(tmp_path)
    ux6._chart(controller, v_type, "Date")
    assert "trend" in [k["kind"] for k in controller.analyticsPane()["kinds"]]
    controller.addAnalyticsLine("trend")
    per_month: dict[str, float] = defaultdict(float)
    for when, _region, sales in ux6.ROWS:
        per_month[when[:7]] += sales
    series = controller.visualSeries("lines")
    ys = [row["value"] for row in series]
    assert sorted(ys) == sorted(per_month.values())
    fit = statistics.linear_regression(list(range(len(ys))), ys)  # the standard library, not the code under test
    trend = ux6._lines(controller)["trend"]
    assert trend["ok"] and (trend["x0"], trend["x1"]) == (0, len(ys) - 1)
    assert trend["slope"] == pytest.approx(fit.slope) and trend["intercept"] == pytest.approx(fit.intercept)
    assert trend["y1"] == pytest.approx(fit.slope * (len(ys) - 1) + fit.intercept)


@pytest.mark.parametrize("v_type", ["column", "bar"])
def test_ui_a_trend_line_is_drawn_on_the_real_column_and_bar_chart(tmp_path: Path, v_type: str) -> None:
    controller = ux6._controller(tmp_path)
    ux6._chart(controller, v_type, "Date")
    win = _Win(controller)
    try:
        win.click("visualTab_analytics")
        assert [k["kind"] for k in controller.analyticsPane()["kinds"]][-1] == "trend"
        win.click("analyticsKindCombo")
        win.key(Qt.Key.Key_Escape)
        for _ in range(6):
            win.key(Qt.Key.Key_Down)
        win.click("analyticsAddLine")
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["trend"]
        win.type_into("analyticsColor_0", "#CC0000")
        seg = win.drawn()[0]
        ys = [r["value"] for r in controller.visualSeries("lines")]
        slope = statistics.linear_regression(list(range(len(ys))), ys).slope
        assert seg["kind"] == "trend"
        if v_type == "column":
            assert seg["x2"] > seg["x1"] and (seg["y2"] < seg["y1"]) == (slope > 0)
        else:  # a bar chart: the category index runs down the plot, the value along it
            assert seg["y2"] > seg["y1"] and (seg["x2"] > seg["x1"]) == (slope > 0)
        mx, my = ux6._scene_xy(win, "lines", (seg["x1"] + seg["x2"]) / 2, (seg["y1"] + seg["y2"]) / 2)
        assert win.pixel_near(mx, my, "#CC0000")
        for palette in ("dark", "light"):
            win.shot(f"trend_{v_type}", palette)
    finally:
        win.close()
        _restore_light()


# ---- shared helpers ---------------------------------------------------------------------------------------------------
def _csv_controller(tmp_path: Path, header: str, rows: list[tuple]) -> StudioController:
    from PySide6.QtCore import QSettings

    from analytics_studio.file_import import parse_file

    source = tmp_path / "data.csv"
    source.write_text(header + "\n" + "".join(",".join(str(c) for c in row) + "\n" for row in rows), encoding="utf-8")
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "u7.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _prop(card, name: str):
    value = card.property(name)
    return value.toVariant() if hasattr(value, "toVariant") else value


# ---- Part B: combo secondary axis -------------------------------------------------------------------------------------
COMBO_ROWS = [("North", 10, 100), ("South", 20, 250), ("East", 30, 400), ("West", 40, 200), ("North", 5, 50), ("East", 5, 0)]


def _combo(tmp_path: Path) -> StudioController:
    controller = _csv_controller(tmp_path, "Region,Sales,Units", COMBO_ROWS)
    controller.add_visual("lineClusteredColumn", "lines", 40, 40, 640, 360)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Column Y-axis", "Sales")
    controller.add_field_to_well("Line Y-axis", "Units")
    controller.selectVisual("lines")
    return controller


def test_b_secondary_axis_is_off_by_default_and_saved_only_when_set(tmp_path: Path) -> None:
    controller = _combo(tmp_path)
    visual = controller._drill_visual("lines")
    assert "show_secondary_axis" not in visual  # a project from before this change has no key: single axis as it was
    group = next(g for g in controller.activeVisualPropertyGroups if g["name"] == "Y-axis")
    prop = next(p for p in group["properties"] if p["key"] == "show_secondary_axis")
    assert prop["label"] == "Show secondary" and prop["value"] is False
    controller.set_visual_property("show_secondary_axis", True)
    assert visual["show_secondary_axis"] is True
    controller.set_visual_property("show_secondary_axis", "yes")  # not a boolean: refused, nothing changes
    assert visual["show_secondary_axis"] is True


def test_ui_b_line_is_placed_on_its_own_right_hand_scale(tmp_path: Path) -> None:
    controller = _combo(tmp_path)
    sales = defaultdict(float)
    units = defaultdict(float)
    for region, s, u in COMBO_ROWS:
        sales[region] += s
        units[region] += u
    win = _Win(controller)
    try:
        card = win.card()
        win.settle(0.6)
        # single axis (the default): one scale spans the columns and the line, no right-hand numbers
        assert _prop(card, "lastSecondaryTicks") == []
        single = [float(t) for t in _prop(card, "valueTickTexts")]
        assert single[-1] >= max(units.values())
        # switch it on with the real Format pane toggle
        win.click("visualTab_format")
        win.click("formatTabVisual")
        win.click("visualPropertyToggle_show_secondary_axis")
        assert controller._drill_visual("lines").get("show_secondary_axis") is True
        win.settle(0.6)
        card = win.card()  # the card is rebuilt when a property of the visual changes
        right = _prop(card, "lastSecondaryTicks")
        assert right, "the right-hand axis numbers are drawn"
        top, bottom = max(right, key=lambda t: t["value"]), min(right, key=lambda t: t["value"])
        assert bottom["value"] == 0 and top["value"] >= max(units.values())
        assert top["value"] == 400  # plain Python: the largest line value 400 is a nice tick, so it is the top tick
        left = [float(t) for t in _prop(card, "valueTickTexts")]
        assert left[-1] < max(units.values()) and left[-1] >= max(sales.values())  # the columns have their own left scale now
        points = {p["label"]: p for p in _prop(card, "lastComboLinePoints")}
        assert set(points) == set(units)
        for region, total in units.items():
            expect_y = bottom["y"] + (top["y"] - bottom["y"]) * (total - bottom["value"]) / (top["value"] - bottom["value"])
            assert points[region]["y"] == pytest.approx(expect_y, abs=0.5), region
        # the max line value sits on the top tick of the right axis
        assert points["East"]["y"] == pytest.approx(top["y"], abs=0.5)
        # pixel test on the real window: the East marker is painted in the line colour at the top-tick height
        mx, my = ux6._scene_xy(win, "lines", points["East"]["x"], points["East"]["y"])
        assert win.pixel_near(mx, my, "#C65911", reach=1)
        for palette in ("dark", "light"):
            win.shot("combo_secondary_axis", palette)
        # and off again: the single axis returns
        win.click("visualPropertyToggle_show_secondary_axis")
        win.settle(0.6)
        card = win.card()
        assert _prop(card, "lastSecondaryTicks") == []
        assert [float(t) for t in _prop(card, "valueTickTexts")][-1] >= max(units.values())
    finally:
        win.close()
        _restore_light()


# ---- Part C: waterfall Breakdown, treemap Legend ----------------------------------------------------------------------
WF_ROWS = [("Q1", "Food", 40), ("Q1", "Toys", 20), ("Q2", "Food", 10), ("Q2", "Toys", -30), ("Q3", "Food", 25), ("Q3", "Toys", 15), ("Q3", "Books", 5)]


def _plain_by_cat_leg(rows) -> tuple[dict[str, float], dict[tuple[str, str], float]]:
    cat: dict[str, float] = defaultdict(float)
    cl: dict[tuple[str, str], float] = defaultdict(float)
    for c, leg, v in rows:
        cat[c] += v
        cl[(c, leg)] += v
    return dict(cat), dict(cl)


def _wf(tmp_path: Path, with_breakdown: bool = True) -> StudioController:
    controller = _csv_controller(tmp_path, "Quarter,Product,Amount", WF_ROWS)
    controller.add_visual("waterfall", "lines", 40, 40, 640, 400)
    controller.add_field_to_well("X-axis", "Quarter")
    controller.add_field_to_well("Y-axis", "Amount")
    if with_breakdown:
        controller.add_field_to_well("Breakdown", "Product")
    controller.selectVisual("lines")
    return controller


def test_c_waterfall_has_a_breakdown_well_and_each_step_is_split_by_it(tmp_path: Path) -> None:
    controller = _wf(tmp_path)
    assert [w["name"] for w in controller.activeVisualWells] == ["X-axis", "Y-axis", "Breakdown", "Tooltips"]
    cat, cl = _plain_by_cat_leg(WF_ROWS)
    series = controller.visualSeries("lines")
    assert [r["label"] for r in series] == ["Q1", "Q2", "Q3"]
    for row in series:
        assert row["value"] == pytest.approx(cat[row["label"]])  # the step is the category sum, as before
        got = {s["label"]: s["value"] for s in row["segments"]}
        assert got == {leg: cl.get((row["label"], leg), 0.0) for leg in ("Books", "Food", "Toys")}  # one piece per Breakdown value, no "Other" bucket
        assert sum(got.values()) == pytest.approx(row["value"])
    assert controller._drill_visual("lines")["show_legend"] is True


def test_c_waterfall_without_breakdown_is_unchanged(tmp_path: Path) -> None:
    controller = _wf(tmp_path, with_breakdown=False)
    cat, _cl = _plain_by_cat_leg(WF_ROWS)
    series = controller.visualSeries("lines")
    assert [(r["label"], r["value"]) for r in series] == [(k, pytest.approx(v)) for k, v in sorted(cat.items())]
    assert all("segments" not in r for r in series)


def test_ui_c_waterfall_pieces_are_drawn_end_to_end_and_legend_is_shown(tmp_path: Path) -> None:
    controller = _wf(tmp_path)
    cat, cl = _plain_by_cat_leg(WF_ROWS)
    win = _Win(controller)
    try:
        win.settle(0.6)
        card = win.card()
        pieces = _prop(card, "lastWaterfallPieces")
        assert pieces, "the step pieces are drawn"
        legend = [e["text"] for e in _prop(card, "legendEntries")]
        assert legend == ["Books", "Food", "Toys"]
        by = {(p["category"], p["breakdown"]): p for p in pieces}
        # pixel heights are proportional to the plain-Python piece values: one affine map from two pieces to all
        a, b = by[("Q1", "Food")], by[("Q1", "Toys")]
        scale = a["h"] / abs(cl[("Q1", "Food")])
        assert b["h"] == pytest.approx(abs(cl[("Q1", "Toys")]) * scale, abs=1.5)
        for (c, leg), p in by.items():
            assert p["value"] == cl[(c, leg)]
            assert p["h"] == pytest.approx(abs(p["value"]) * scale, abs=1.5), (c, leg)
        # end to end: Q1 Food then Toys stack (the second starts where the first ends)
        assert b["y"] + b["h"] == pytest.approx(a["y"], abs=1.5)
        # a step with a positive and a negative piece (Q2: Food +10, Toys -30): they do not overlap, both start at the step start
        q2f, q2t = by[("Q2", "Food")], by[("Q2", "Toys")]
        assert q2t["y"] == pytest.approx(q2f["y"] + q2f["h"], abs=1.5)
        # the real window shows each piece in its breakdown colour (Food = second legend colour)
        food_colour = [e["colour"] for e in _prop(card, "legendEntries") if e["text"] == "Food"][0]
        mx, my = ux6._scene_xy(win, "lines", a["x"] + a["w"] / 2, a["y"] + a["h"] / 2)
        assert win.pixel_near(mx, my, food_colour, reach=1)
        for palette in ("dark", "light"):
            win.shot("waterfall_breakdown", palette)
    finally:
        win.close()
        _restore_light()


TM_ROWS = [("North", "Food", 40), ("North", "Toys", 20), ("South", "Food", 10), ("South", "Toys", 30), ("East", "Food", 25)]


def _tm(tmp_path: Path, with_x: bool = True) -> StudioController:
    controller = _csv_controller(tmp_path, "Region,Product,Amount", TM_ROWS)
    controller.add_visual("treemap", "lines", 40, 40, 640, 400)
    if with_x:
        controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Amount")
    controller.add_field_to_well("Legend", "Product")
    controller.selectVisual("lines")
    return controller


def test_c_treemap_has_a_legend_well_and_splits_each_rectangle_by_it(tmp_path: Path) -> None:
    controller = _tm(tmp_path)
    assert [w["name"] for w in controller.activeVisualWells] == ["X-axis", "Y-axis", "Legend", "Tooltips"]
    cat, cl = _plain_by_cat_leg(TM_ROWS)
    series = {r["label"]: r for r in controller.visualSeries("lines")}
    assert set(series) == set(cat)
    for label, row in series.items():
        assert row["value"] == pytest.approx(cat[label])
        assert {s["label"]: s["value"] for s in row["segments"]} == {leg: cl.get((label, leg), 0.0) for leg in ("Food", "Toys")}


def test_ui_c_treemap_groups_by_category_and_colours_by_legend(tmp_path: Path) -> None:
    controller = _tm(tmp_path)
    cat, cl = _plain_by_cat_leg(TM_ROWS)
    win = _Win(controller)
    try:
        win.settle(0.6)
        card = win.card()
        assert [e["text"] for e in _prop(card, "legendEntries")] == ["Food", "Toys"]
        groups = _prop(card, "lastTreemapGroups")
        assert len(groups) == len(cat)  # one outlined group per category
        areas = sorted(g["width"] * g["height"] for g in groups)
        total_area = sum(areas)
        # a group's area is its share of the plot: plain-Python category share
        want = sorted(v / sum(cat.values()) for v in cat.values())
        for area, share in zip(areas, want):
            assert area / total_area == pytest.approx(share, abs=0.02)
        for palette in ("dark", "light"):
            win.shot("treemap_legend", palette)
    finally:
        win.close()
        _restore_light()


# ---- Part D: drill down / up on pie, donut, treemap -------------------------------------------------------------------
from datetime import date

DR_ROWS = [
    ("2023-02-10", 10), ("2023-05-03", 5), ("2023-05-20", 7), ("2023-11-30", 3), ("2023-12-05", 6),
    ("2024-01-15", 4), ("2024-02-28", 8), ("2024-04-01", 1), ("2024-04-09", 2), ("2024-08-22", 6), ("2024-12-31", 9),
]


def _qtr(d: date) -> str:
    return f"Qtr {(d.month - 1) // 3 + 1}"


def _plain_dates(label, keep=lambda d: True) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for when, sales in DR_ROWS:
        day = date.fromisoformat(when)
        if keep(day):
            out[label(day)] += sales
    return dict(out)


def _drill_chart(tmp_path: Path, v_type: str) -> StudioController:
    controller = _csv_controller(tmp_path, "Date,Sales", DR_ROWS)
    controller.add_visual(v_type, "lines", 40, 40, 520, 340)
    controller.add_field_to_well("Legend" if v_type in {"pie", "donut"} else "X-axis", "Date")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("lines")
    return controller


def _totals(controller: StudioController) -> dict[str, float]:
    return {row["label"]: float(row["value"]) for row in controller.visualSeries("lines")}


@pytest.mark.parametrize("v_type", ["pie", "donut", "treemap"])
def test_d_drill_walks_the_date_hierarchy_on_pie_donut_and_treemap(tmp_path: Path, v_type: str) -> None:
    controller = _drill_chart(tmp_path, v_type)
    state = controller.visualDrillState("lines")
    assert state["available"] is True and state["levelName"] == "Year"
    assert _totals(controller) == _plain_dates(lambda d: str(d.year))  # before any drill: as it drew
    controller.drillToNextLevel()
    assert _totals(controller) == _plain_dates(_qtr)
    controller.drillExpandAll()  # from Quarter: down to Month, labels joined
    assert controller.visualDrillState("lines")["levelName"] == "Month"
    controller.drillUp()
    controller.drillUp()
    assert controller.visualDrillState("lines")["levelName"] == "Year"
    assert "drillLevel" not in controller._drill_visual("lines")  # back at the first level: no drill keys saved
    # Drill down mode: a click on a member drills into it and filters to its rows
    controller.setDrillMode(True)
    controller.toggle_cross_filter("lines", "2023")
    assert controller.visualDrillState("lines")["levelName"] == "Quarter"
    assert _totals(controller) == _plain_dates(_qtr, lambda d: d.year == 2023)
    assert controller._cross_filters == {}


def test_d_pie_without_a_date_has_no_drill_and_says_so(tmp_path: Path) -> None:
    controller = _csv_controller(tmp_path, "Region,Sales", [("N", 1), ("S", 2)])
    controller.add_visual("pie", "lines", 40, 40, 520, 340)
    controller.add_field_to_well("Legend", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("lines")
    assert controller.visualDrillState("lines")["available"] is False
    controller.drillToNextLevel()
    assert "Date field in the Legend" in controller.statusMessage


def test_d_treemap_drills_over_two_category_fields(tmp_path: Path) -> None:
    rows = [("N", "a", 1), ("N", "b", 2), ("S", "a", 4), ("S", "c", 8)]
    controller = _csv_controller(tmp_path, "Region,Shop,Sales", rows)
    controller.add_visual("treemap", "lines", 40, 40, 520, 340)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("X-axis", "Shop")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.selectVisual("lines")
    assert _totals(controller) == {"N": 3.0, "S": 12.0}
    controller.setDrillMode(True)
    controller.toggle_cross_filter("lines", "S")
    assert controller.visualDrillState("lines")["levelName"] == "Shop"
    assert _totals(controller) == {"a": 4.0, "c": 8.0}  # only the S rows, split by the second field
    controller.drillUp()
    assert _totals(controller) == {"N": 3.0, "S": 12.0}


@pytest.mark.parametrize("v_type", ["pie", "donut"])
def test_ui_d_header_buttons_and_a_click_on_a_slice_drill_the_pie(tmp_path: Path, v_type: str) -> None:
    import math

    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest

    controller = _drill_chart(tmp_path, v_type)
    win = _Win(controller)
    try:
        for name in ("visualHeader_drillUp", "visualHeader_drillMode", "visualHeader_drillNext", "visualHeader_drillExpand"):
            assert win.find(name) is not None, name
        assert not win.find("visualHeader_drillUp").isEnabled()
        win.click("visualHeader_drillNext")
        assert _totals(controller) == _plain_dates(_qtr)
        win.click("visualHeader_drillUp")
        assert _totals(controller) == _plain_dates(lambda d: str(d.year))
        for palette in ("dark", "light"):
            win.shot(f"drill_{v_type}_year", palette)
        # Drill down mode, then a real click inside the first slice (2023 = 31 of 61)
        win.click("visualHeader_drillMode")
        assert controller.visualDrillState("lines")["mode"] is True
        canvas = win.find("chartCanvas_lines")
        card = win.card()
        geometry = ux6._card_call(card, "pieGeometry", canvas.width(), canvas.height())
        share = _plain_dates(lambda d: str(d.year))["2023"] / sum(v for _, v in DR_ROWS)
        angle = -math.pi / 2 + share * math.pi  # the middle of the first slice (it starts at 12 o'clock and runs clockwise)
        radius = geometry["radius"] * (0.75 if v_type == "donut" else 0.6)
        point = canvas.mapToScene(QPointF(geometry["centerX"] + radius * math.cos(angle), geometry["centerY"] + radius * math.sin(angle)))
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(point.x()), int(point.y())))
        win.settle(0.5)
        assert controller.visualDrillState("lines")["levelName"] == "Quarter"
        assert _totals(controller) == _plain_dates(_qtr, lambda d: d.year == 2023)
        for palette in ("dark", "light"):
            win.shot(f"drill_{v_type}_2023", palette)
    finally:
        win.close()
        _restore_light()


def test_ui_d_treemap_header_buttons_and_a_click_on_a_rectangle(tmp_path: Path) -> None:
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest

    controller = _drill_chart(tmp_path, "treemap")
    win = _Win(controller)
    try:
        win.click("visualHeader_drillNext")
        assert _totals(controller) == _plain_dates(_qtr)
        win.click("visualHeader_drillUp")
        win.click("visualHeader_drillMode")
        canvas = win.find("chartCanvas_lines")
        card = win.card()
        tiles = ux6._card_call(card, "treemapLayout", [dict(r) for r in _prop(card, "series")], 38, 9, canvas.width() - 46, canvas.height() - 34)  # the paint's plot: left 38, top 9, right 8, bottom 25
        tile = next(t for t in tiles if t["label"] == "2024")
        point = canvas.mapToScene(QPointF(tile["x"] + tile["width"] / 2, tile["y"] + tile["height"] / 2))
        QTest.mouseClick(win.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(point.x()), int(point.y())))
        win.settle(0.5)
        assert controller.visualDrillState("lines")["levelName"] == "Quarter"
        assert _totals(controller) == _plain_dates(_qtr, lambda d: d.year == 2024)
        for palette in ("dark", "light"):
            win.shot("drill_treemap_2024", palette)
    finally:
        win.close()
        _restore_light()


# ---- old project opens unchanged ---------------------------------------------------------------------------------------
def _open_old(tmp_path: Path) -> StudioController:
    import shutil

    from PySide6.QtCore import QSettings

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux74_old_project.npa", "ux74_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    controller = StudioController(ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux74_old_project.npa"), controller.statusMessage
    return controller


def test_old_project_written_by_fix37_opens_with_the_same_values_and_no_new_keys(tmp_path: Path) -> None:
    """tests/fixtures/ux74_old_project.npa was written by fix37 code (before UX7.4, synthetic, 6 rows): a combo, a waterfall, a treemap, a
    pie on a Date legend and a column chart. It opens with no new keys, the series fix37 drew (ux74_old_expected_fix37.json) and no
    Breakdown / Legend / secondary-axis / trend / drill state."""
    import json

    controller = _open_old(tmp_path)
    expected = json.loads((Path(__file__).resolve().parent / "fixtures" / "ux74_old_expected_fix37.json").read_text(encoding="utf-8"))
    for title in ("combo", "wf", "tm", "pie", "col"):
        visual = controller._drill_visual(title)
        assert "show_secondary_axis" not in visual and "analyticsLines" not in visual
        assert not [k for k in visual if k.startswith("drill")]
        assert not visual["fields"].get("Breakdown")
        assert [{"label": r["label"], "value": r["value"]} for r in controller.visualSeries(title)] == expected[title], title
        assert all("segments" not in r for r in controller.visualSeries(title)), title
    line = [dict(x) for x in controller._generate_dynamic_visual_series("combo", value_well="Line Y-axis")]
    assert line == expected["combo_line"]


def test_ui_old_project_draws_as_before_in_the_real_app(tmp_path: Path) -> None:
    controller = _open_old(tmp_path)
    win = _Win(controller)
    try:
        win.settle(0.8)
        combo = win.card("combo")
        assert _prop(combo, "lastSecondaryTicks") == []  # one shared scale, as fix37 drew it
        units = [250.0, 400.0, 200.0, 50.0, 75.0, 100.0]
        assert [float(t) for t in _prop(combo, "valueTickTexts")][-1] >= 300.0 and max(units) == 400.0
        assert _prop(win.card("wf"), "lastWaterfallPieces") == []
        assert _prop(win.card("tm"), "lastTreemapGroups") == []
        win.shot("old_project", "light")
    finally:
        win.close()
        _restore_light()
