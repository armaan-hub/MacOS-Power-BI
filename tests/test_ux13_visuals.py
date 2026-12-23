"""UX13.3: visuals whose values were missing, cut off or not marked.

The real app, offscreen. Expected values are plain Python over the same rows. PNGs go to UX13_3_PNG_DIR."""

from __future__ import annotations

import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import store_sweep as sweep  # noqa: E402
import test_ux8_tooltip_pages as ux85  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402

PNG_DIR = Path(os.environ.get("UX13_3_PNG_DIR") or ROOT.parent / "ux13_shots" / "ux13_3_png")
FIXTURES = ROOT / "tests" / "fixtures"
ROWS = ux85.ROWS  # (Region, Product, Units, Sales)
MEASURES = ["Total Sales", "Total Units"]
ONE_NOTICE = "Only the first measure is drawn in this visual."


def by_region(index):
    out = defaultdict(float)
    for row in ROWS:
        out[row[0]] += row[index]
    return dict(out)


def two(series):
    return {p["label"]: {s["label"]: s["value"] for s in p["segments"]} for p in series}


WANT_TWO = {region: {"Total Sales": by_region(3)[region], "Total Units": by_region(2)[region]} for region in by_region(3)}


def old_project(tmp_path):
    """Written by the fix37 code: a column chart with two measures (fix37 drew the first only)."""
    for name in ("ux133_two_measures_project.npa", "ux133_two_measures_source.csv"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    controller = ux85.StudioController(ux85.ux6._app(), QSettings(str(tmp_path / "o.ini"), QSettings.Format.IniFormat))
    assert controller.open_project_path(tmp_path / "ux133_two_measures_project.npa"), controller.statusMessage
    return controller


def png(win, name):
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    assert win.window.grabWindow().save(str(PNG_DIR / f"{name}.png"))


def card_of(win, title):
    item = win.find("chartCanvas_" + title)
    assert item is not None, title
    while item.property("legendEntries") is None:
        item = item.parentItem()
    return item


def prop(item, name):
    value = item.property(name)
    return value.toVariant() if hasattr(value, "toVariant") else value


# OI-211 + OI-178: two measures are two series, or the visual says so
@pytest.mark.parametrize("vtype", ["column", "bar", "line", "area", "stackedColumn", "column100"])
def test_two_measures_are_two_series(tmp_path, vtype):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    for well, field in [("X-axis", "Region")] + [("Y-axis", f"__dax_measure__:{m}") for m in MEASURES]:
        controller.add_field_to_well(well, field)
    assert two(controller.visualSeries("v")) == WANT_TWO, controller.statusMessage
    assert controller.visualNotice("v") == ""


@pytest.mark.parametrize("vtype", ["pie", "funnel", "column"])
def test_two_measures_and_no_axis(tmp_path, vtype):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    for name in MEASURES:
        controller.add_field_to_well("Y-axis", f"__dax_measure__:{name}")
    got = {p["label"]: p["value"] for p in controller.visualSeries("v")}
    assert got == {"Total Sales": sum(r[3] for r in ROWS), "Total Units": sum(r[2] for r in ROWS)}


@pytest.mark.parametrize("vtype,well", [("lineClusteredColumn", "Column Y-axis"), ("waterfall", "Y-axis")])
def test_a_type_that_cannot_draw_two_refuses_the_second(tmp_path, vtype, well):
    controller = old_project(tmp_path)
    controller.add_visual(vtype, "v", 600, 40, 500, 340)
    controller.add_field_to_well("X-axis", "Region")
    for name in MEASURES:
        controller.add_field_to_well(well, f"__dax_measure__:{name}")
    assert controller.statusMessage == "This value well uses one DAX measure at a time."


def test_old_project_draws_both_measures_with_a_legend(tmp_path):
    controller = old_project(tmp_path)
    win = ux85._Win(controller)
    try:
        win.settle(1.0)
        card = card_of(win, "two")
        assert two(controller.visualSeries("two")) == WANT_TWO
        entries = prop(card, "legendEntries")
        assert [e["text"] for e in entries] == MEASURES
        png(win, "two_measures_column")
        controller._active_page()["visuals"][0]["type"] = "waterfall"  # a switch to a type that draws one
        assert controller.visualNotice("two") == ONE_NOTICE
    finally:
        win.close()


def test_two_measures_on_a_large_table(tmp_path):
    app, memory, store = sweep.build_controllers(tmp_path, sweep.rows())
    try:
        results = []
        for controller in (memory, store):
            sweep.reset(controller)
            if not any(m["name"] == "Units" for m in controller._project["model"]["measures"]):
                assert controller.create_measure("Units", "SUM(sales[Qty])"), controller.statusMessage
            sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", sweep.MEASURE),
                                             ("Y-axis", "__dax_measure__:Units")])
            series = sweep.settle(app, controller, lambda c: c.visualSeries("v"))
            results.append(two(series))
            assert controller.visualNotice("v") == ""
        want = {name: defaultdict(float) for name in ("Total", "Units")}
        for row in sweep.rows():
            region = row[sweep.HEADERS.index("Region")]
            for name, column in (("Total", "Amount"), ("Units", "Qty")):
                want[name][region] += float(row[sweep.HEADERS.index(column)] or 0)
        for got in results:
            for name in want:
                assert {k: v[name] for k, v in got.items()} == pytest.approx(dict(want[name]))
    finally:
        store._close_project_store()
