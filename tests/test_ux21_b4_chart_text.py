"""UX21.B4: chart text reads on its mark and a blank category has its name. Real app (offscreen), light and dark.
Expected texts and sums are plain Python on the synthetic rows below; contrast is plain Python (WCAG).
OI-433: the card is not judged as a text. OI-449: white text on a light mark. OI-440 / OI-437: "(Blank)"."""

from __future__ import annotations

import csv
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402
from test_ux20_b2_label_ink import _ratio  # noqa: E402
from test_ux20_b2_side_blank import _readout, _visual  # noqa: E402

CATEGORIES = ["Accessories", "Bikes", ""]
FLAGS = ["Yes", ""]
CODES = ["A", "B", "C", "D", "E", "F"]  # six tiers take blue, green, orange, purple, light blue and yellow
ROWS = [{"Category": CATEGORIES[n % 3], "Flag": FLAGS[n % 2], "Code": CODES[n % 6], "One": "Bikes",
         "Value1": f"{(n % 3) * 900 + 5000 + n}.25"} for n in range(24)]
NAMED = sorted(c or "(Blank)" for c in CATEGORIES)
SHOTS = Path(os.environ.get("UX21B4_SHOTS") or tempfile.mkdtemp(prefix="ux21b4_"))


@pytest.fixture(scope="module", params=["light", "dark"])
def app(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux21b4_{request.param}")
    with (data / "charts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ROWS[0]))
        writer.writeheader()
        writer.writerows(ROWS)
    out = SHOTS / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("charts.csv")
    yield session, out, request.param
    session.stop_session()
    session.close_refs()


def _data_labels(session) -> None:
    d = session.driver
    d.click("name=visualTab_format")
    d.wait("idle")
    if "visualPropertyToggle_show_data_labels" not in d.snapshot()["text"]:
        d.click("name=formatSubTab_Visual")
        d.wait("idle")
    if "visualPropertyToggle_show_data_labels checked" not in d.snapshot()["text"]:
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")


def _shot(app_, name: str) -> None:
    session, out, palette = app_
    session.driver.shot(out / f"b4_{name}_{palette}.png")


def test_the_card_is_not_measured_as_a_text(app) -> None:
    session = app[0]
    _visual(session, "area100", ("One", "X_axis"), ("Value1", "Y_axis"))  # one category fills the plot (hunt S048)
    _shot(app, "oi433_area100")
    snap = session.driver.snapshot(contrast=True)
    low = [f for f in snap.get("findings") or [] if f.get("kind") == "low_contrast"
           and str(f.get("objectName") or "").startswith("chartCard_")]
    assert not low, [(f["objectName"], f["evidence"]) for f in low]
    titles = [n for n in hunt.walk_tree(session.driver.snapshot(json=True, contrast=True)["tree"])
              if n.get("objectName") == "chartTitleText" and n.get("contrast")]
    assert titles and all(n["contrast"] >= 4.5 for n in titles), titles  # the title itself is still measured


@pytest.mark.parametrize("type_id,wells", [
    ("funnel", [("Code", "X_axis"), ("Value1", "Y_axis")]),
    ("funnel", [("Code", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend")]),
    ("pie", [("Code", "Legend"), ("Value1", "Y_axis")]),
    ("donut", [("Code", "Legend"), ("Value1", "Y_axis")]),
    ("ribbon", [("Category", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend")]),
])
def test_text_on_a_mark_reads(app, type_id: str, wells) -> None:
    session = app[0]
    _visual(session, type_id, *wells)
    if not (type_id == "funnel" and len(wells) == 2):  # one funnel keeps the default (names only)
        _data_labels(session)
    _shot(app, f"oi449_{type_id}{len(wells)}")
    inks = _readout(session).get("stack_inks") or []
    assert inks, "no text on a mark took its ink from the mark"
    low = [(i["mark"], i["ink"], round(_ratio(i["ink"], i["mark"]), 3)) for i in inks if _ratio(i["ink"], i["mark"]) < 4.5]
    assert not low, low


@pytest.mark.parametrize("type_id,key", [("funnel", "funnel_labels"), ("treemap", "tile_labels")])
def test_blank_tier_and_tile_are_named(app, type_id: str, key: str) -> None:
    session = app[0]
    _visual(session, type_id, ("Category", "X_axis"), ("Value1", "Y_axis"))
    _shot(app, f"oi440_{type_id}")
    texts = _readout(session).get(key) or []
    assert sorted(t.split("  ")[0] for t in texts) == NAMED, texts


def test_blank_legend_value_in_a_treemap_tile(app) -> None:
    session = app[0]
    _visual(session, "treemap", ("Category", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend"))
    _shot(app, "oi440_treemap_legend")
    readout = _readout(session)
    texts = readout.get("tile_labels") or []
    assert texts and all(re.fullmatch(r"(Accessories|Bikes|\(Blank\)) / (Yes|\(Blank\))", t) for t in texts), texts
    assert sorted(e["text"] for e in readout.get("legend_entries") or []) == ["(Blank)", "Yes"], readout.get("legend_entries")


@pytest.mark.parametrize("type_id", ["stackedColumn", "stackedArea", "area100", "ribbon", "funnel"])
def test_blank_legend_entry_is_named(app, type_id: str) -> None:
    session = app[0]
    _visual(session, type_id, ("Category", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend"))
    _shot(app, f"oi437_{type_id}")
    entries = _readout(session).get("legend_entries") or []
    assert sorted(e["text"] for e in entries) == ["(Blank)", "Yes"], entries


def test_blank_small_multiple_panel_has_a_title(app) -> None:
    session = app[0]
    _visual(session, "column", ("Code", "X_axis"), ("Value1", "Y_axis"), ("Category", "Small_multiples"))
    _shot(app, "oi437_panels")
    titles = [n["chart_readout"]["title"] for n in hunt.walk_tree(session.driver.snapshot(json=True)["tree"])
              if n.get("chart_readout") and "::" not in str(n.get("title") or "")]
    assert "(Blank)" in titles and "" not in titles, titles


@pytest.mark.parametrize("type_id", ["funnel", "treemap"])
def test_click_on_the_blank_mark_filters_the_blank_rows(app, type_id: str) -> None:
    """The value of a click does not change: the (Blank) mark keeps the empty value, a table lists only those rows."""
    session = app[0]
    d = session.driver
    _visual(session, type_id, ("Category", "X_axis"), ("Value1", "Y_axis"))
    d.click("name=ribbonTab_Home")
    d.click("name=ribbonCommand_insert.newVisual")
    d.wait("idle")
    d.click("name=visualTypeButton_table")
    d.wait("idle")
    for field in ("Category", "Value1"):
        d.drag(f"name=reportFieldName_{field}", "name=visualFieldDrop_Fields")
        d.wait("idle")
    nodes = list(hunt.walk_tree(d.snapshot(json=True)["tree"]))
    card = next(n for n in nodes if str(n.get("objectName") or "").startswith("chartCard_") and n.get("chart_readout")
                and n["chart_readout"]["chart_type"] == type_id)
    spot = next((x, y) for label, x, y in hunt.parse_canvas_marks(hunt.find_canvas_node(card)) if label == "")
    d.click(f"name={card['objectName']}", offset=(spot[0] - card["geometry"][0], spot[1] - card["geometry"][1]))
    d.wait("idle")
    sums = {c: sum(float(r["Value1"]) for r in ROWS if r["Category"] == c) for c in CATEGORIES}
    text = d.snapshot()["text"].replace(",", "")
    shown = [c for c, total in sums.items() if re.search(rf"\b{total:.2f}".rstrip("0"), text)]
    _shot(app, f"oi440_click_{type_id}")
    assert shown == [""], (shown, sums)


@pytest.mark.parametrize("type_id", ["column", "bar", "line", "lineStackedColumn"])
def test_blank_legend_entry_is_named_on_the_other_charts(app, type_id: str) -> None:
    session = app[0]
    wells = {"lineStackedColumn": [("Category", "X_axis"), ("Value1", "Column_Y_axis"), ("Flag", "Column_legend")]}
    _visual(session, type_id, *wells.get(type_id, [("Category", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend")]))
    entries = [e["text"] for e in _readout(session).get("legend_entries") or []]
    assert "(Blank)" in entries and "" not in entries, entries


def test_blank_legend_entry_of_a_scatter_is_named(app) -> None:
    session = app[0]
    _visual(session, "scatter", ("Value1", "X_axis"), ("Value1", "Y_axis"), ("Code", "Details"), ("Flag", "Legend"))
    _shot(app, "oi437_scatter")
    entries = [e["text"] for e in _readout(session).get("legend_entries") or []]
    assert "(Blank)" in entries and "" not in entries, entries


def test_blank_trend_point_of_a_kpi_is_named(app) -> None:
    session = app[0]
    _visual(session, "kpi", ("Value1", "Indicator"), ("Flag", "Trend_axis"))
    _shot(app, "oi437_kpi")
    labels = _readout(session).get("axis_labels") or []
    assert "(Blank)" in labels and "" not in labels, labels


def _glyphs_on_bands(path: Path, box) -> list[tuple[int, int, str, str]]:
    """(x, y, pixel, band) of every text pixel drawn on a coloured mark, read from the picture alone: in one column the
    pixel has the same saturated colour above and below it (within 14 px) and is not part of a flat run."""
    from PySide6.QtGui import QColor, QImage
    image = QImage(str(path)).copy(*(int(v) for v in box))  # the card only
    w, h = image.width(), image.height()
    rgb = [[image.pixel(x, y) for y in range(h)] for x in range(w)]
    flat = set()
    for y in range(h):
        start = 0
        for x in range(1, w + 1):
            if x == w or rgb[x][y] != rgb[start][y]:
                if x - start > 12:
                    flat.update((i, y) for i in range(start, x))
                start = x
    found = []
    for x in range(w):
        solid = [y for y in range(h) if (x, y) in flat and QColor(rgb[x][y]).hsvSaturationF() > 0.3]
        for a, b in zip(solid, solid[1:]):
            if 1 < b - a <= 14 and rgb[x][a] == rgb[x][b]:
                under = QColor(rgb[x][a]).name()
                found += [(x, y, QColor(rgb[x][y]).name(), under) for y in range(a + 1, b)
                          if _ratio(QColor(rgb[x][y]).name(), under) > 1.6]
    return found


@pytest.mark.parametrize("name,wells", [
    ("two", [("Category", "X_axis"), ("Value1", "Y_axis"), ("Flag", "Legend")]),
    ("six", [("One", "X_axis"), ("Value1", "Y_axis"), ("Code", "Legend")]),
])
def test_split_funnel_text_reads_on_the_band_under_it(app, name: str, wells) -> None:
    session, out, palette = app
    _visual(session, "funnel", *wells)
    _data_labels(session)
    _shot(app, f"r2_{name}")
    box = next(n["geometry"] for n in hunt.walk_tree(session.driver.snapshot(json=True)["tree"])
               if str(n.get("objectName") or "").startswith("chartCard_") and n.get("chart_readout"))
    glyphs = _glyphs_on_bands(out / f"b4_r2_{name}_{palette}.png", box)
    assert len(glyphs) > 100, len(glyphs)
    # text lighter than the band under it is white ink, darker is the near-black ink
    low = [(x, y, pixel, under) for x, y, pixel, under in glyphs
           if _ratio("#ffffff" if _ratio(pixel, "#000000") > _ratio(under, "#000000") else "#1b1a19", under) < 4.5]
    assert not low, (len(low), len(glyphs), sorted({(u, p) for _, _, p, u in low})[:6], low[:6])
