"""UX19.B3: chart and pane rows left open, in the real app (offscreen), dark and light. Expected values are plain Python on
the synthetic rows below. Data labels on stacked charts: app's own look, Power BI not measured."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import pytest
from PySide6.QtGui import QImage

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402

CATEGORIES = ["Accessories", "Bikes", "Clothing", "Components", "Parts", "Services", ""]
ROWS = [{"Category": CATEGORIES[n % 7], "SubCategory": f"Sub-{n % 14:02d}", "Region": ("North", "South", "West")[n % 3],
         "Value1": f"{(n % 7) * 900 + 5000 + n}.25"} for n in range(70)]
SHOTS = Path(os.environ.get("UX19B3_SHOTS") or tempfile.mkdtemp(prefix="ux19b3_"))


def _sums() -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for row in ROWS:
        out[row["Category"]] += float(row["Value1"])
    return out


@pytest.fixture(scope="module", params=["light", "dark"])
def app(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux19b3_{request.param}")
    with (data / "charts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ROWS[0]))
        writer.writeheader()
        writer.writerows(ROWS)
    out = SHOTS / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("charts.csv")
    yield session, out
    session.stop_session()
    session.close_refs()


def _nodes(session):
    return list(hunt.walk_tree(session.driver.snapshot(json=True)["tree"]))


def _readout(session) -> dict:
    return next(n["chart_readout"] for n in _nodes(session) if n.get("chart_readout"))


def _visual(session, type_id: str, *wells: tuple[str, str]) -> None:
    session.new_clean_page([])
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in wells:
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")


def _labels_on(session) -> None:
    d = session.driver
    d.click("name=visualTab_format")
    d.wait("idle")
    if "visualPropertyToggle_show_data_labels" not in d.snapshot()["text"]:
        d.click("name=formatSubTab_Visual")
        d.wait("idle")
    if "visualPropertyToggle_show_data_labels checked" not in d.snapshot()["text"]:
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")


BASIC = (("Category", "X_axis"), ("Value1", "Y_axis"))


@pytest.mark.parametrize("type_id", ["stackedColumn", "column100", "ribbon"])
def test_stacked_labels_are_drawn_shortened(app, type_id: str) -> None:
    """OI-396 / OI-391: at the default card size the labels are drawn, shortened to the axis units when needed."""
    session, out = app
    _visual(session, type_id, *BASIC)
    _labels_on(session)
    session.driver.shot(out / f"oi396_{type_id}.png")
    labels = _readout(session).get("value_labels") or []
    assert labels, "no label at all"
    if type_id == "column100":
        assert all(t == "100%" or t.startswith("100.") for t in labels), labels
        return
    sums = _sums().values()
    for text in labels:
        assert text.endswith("K"), labels  # the axis is in thousands
        decimals = len(text[:-1].partition(".")[2])
        assert any(abs(float(text[:-1]) * 1000 - s) <= 500 / 10 ** decimals + 1e-6 for s in sums), (text, sorted(sums))


@pytest.mark.parametrize("type_id", ["stackedBar", "bar100"])
def test_panel_mark_number_has_no_label_against_it(app, type_id: str) -> None:
    """OI-395: a panel that numbers its marks draws no cut category text beside the number; the key names them."""
    session, out = app
    _visual(session, type_id, *BASIC, ("Region", "Small_multiples"))
    session.driver.shot(out / f"oi395_{type_id}.png")
    nodes = _nodes(session)
    marks = [n for n in nodes if (n.get("objectName") or "").startswith("smallMultipleMark_") and n.get("visible", True)]
    assert marks, "no numbered panel"
    readouts = [n["chart_readout"] for n in nodes if n.get("chart_readout")]
    assert readouts
    drawn = [t for r in readouts for t in r.get("axis_labels") or []]
    assert not drawn, drawn


# read by running this test on the fix37 code (git archive fix37), light and dark gave the same lists
FIX37_BAR_LABELS: dict[tuple[str, str], list[str]] = {
    ("stackedBar", "basic"): '104,377.50 95,367.50 86,357.50 77,347.50 68,337.50 59,327.50 50,317.50'.split(),
    ("stackedBar", "legend"): '41,751 31,302.75 31,323.75 28,599.75 28,620.75 38,147 25,917.75 34,543 25,896.75 30,939 27,335 23,731 20,127'.split(),
    ("stackedBar", "panels"): '41,751 30,939 28,599.75 20,127 34,543 31,302.75 28,620.75 23,731 23,193.75 38,147 31,323.75 27,335 25,896.75 23,214.75'.split(),
    ("bar100", "basic"): ["100%"] * 7,
    ("bar100", "legend"): '40% 29.99% 30.01% 29.99% 30.01% 40% 30.01% 40% 29.99% 40% 29.99% 30.01% 29.98% 30.02% 40% 30.02% 40% 29.98% 40% 29.98% 30.02%'.split(),
    ("bar100", "panels"): ["100%"] * 21,
}


@pytest.mark.parametrize("wells", ["basic", "legend", "panels"])
@pytest.mark.parametrize("type_id", ["stackedBar", "bar100"])
def test_stacked_bar_labels_are_as_on_fix37(app, type_id: str, wells: str) -> None:
    """OI-396: the row names no bar type, so stacked bars draw exactly the labels fix37 drew (lists read from fix37 code)."""
    session, out = app
    extra = {"basic": (), "legend": (("Region", "Legend"),), "panels": (("Region", "Small_multiples"),)}[wells]
    _visual(session, type_id, *BASIC, *extra)
    _labels_on(session)
    session.driver.shot(out / f"oi396_bar_{type_id}_{wells}.png")
    labels = [t for n in _nodes(session) if n.get("chart_readout") for t in n["chart_readout"].get("value_labels") or []]
    expected = FIX37_BAR_LABELS[(type_id, wells)]
    if wells == "panels":
        # OI-280: the bars of a numbered panel are about 3 px apart, so only the first (largest) bar of each of the 3
        # panels has room for its label; fix37 drew all of them over each other
        if type_id == "bar100":
            assert labels == ["100%"] * 3, labels
        else:
            largest = [max(sum(float(r["Value1"]) for r in ROWS if (r["Region"], r["Category"]) == (region, c))
                           for c in CATEGORIES) for region in ("North", "South", "West")]
            assert [float(t.replace(",", "")) for t in labels] == largest, (labels, largest)
    else:
        assert labels == expected


def _luminance(colour: str) -> float:
    channels = [int(colour.lstrip("#")[-6:][i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("type_id", ["stackedArea", "area100"])
def test_area_labels_read_and_do_not_overlap(app, type_id: str) -> None:
    """OI-351: every label stands on a plate with at least 4.5:1 against its text, and no two plates overlap."""
    session, out = app
    _visual(session, type_id, *BASIC, ("Region", "Legend"))
    _labels_on(session)
    session.driver.shot(out / f"oi351_{type_id}.png")
    readout = _readout(session)
    plates = readout.get("label_plates") or []
    assert plates and len(plates) == len(readout["value_labels"]), (len(plates), readout.get("value_labels"))
    for p in plates:
        high, low = sorted((_luminance(p["ink"]), _luminance(p["plate"])), reverse=True)
        assert (high + 0.05) / (low + 0.05) >= 4.5, p
    for i, a in enumerate(plates):
        for b in plates[i + 1:]:
            assert not (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
                        and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]), (a, b)


def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour.lstrip("#")[-6:][i:i + 2], 16) for i in (0, 2, 4))


@pytest.mark.parametrize("type_id", ["stackedArea", "area100"])
def test_area_plates_are_not_painted_over(app, type_id: str) -> None:
    """OI-351: in the grabbed window every plate holds only its plate colour and its text ink (no later area on top)."""
    session, out = app
    _visual(session, type_id, *BASIC, ("Region", "Legend"))
    _labels_on(session)
    shot = out / f"oi351_pixels_{type_id}.png"
    session.driver.shot(shot)
    nodes = _nodes(session)
    plates = next(n["chart_readout"] for n in nodes if n.get("chart_readout")).get("label_plates") or []
    rects = next(n["plate_rects"] for n in nodes if n.get("plate_rects"))
    image = QImage(str(shot))
    assert plates and len(rects) == len(plates) and not image.isNull()
    for p, (left, top, width, height) in zip(plates, rects):
        plate, ink = _rgb(p["plate"]), _rgb(p["ink"])
        span = [i - b for i, b in zip(ink, plate)]
        flat = total = 0
        for x in range(left + 2, left + width - 2):
            for y in range(top + 2, top + height - 2):
                c = image.pixelColor(x, y)
                got = (c.red(), c.green(), c.blue())
                # anti-aliased text is a mix of plate and ink: every channel on the same line between the two
                share = min(1.0, max(0.0, sum((g - b) * d for g, b, d in zip(got, plate, span)) / sum(d * d for d in span)))
                assert max(abs(g - b - share * d) for g, b, d in zip(got, plate, span)) <= 16, (p["text"], got, x, y)
                flat += share < 0.1
                total += 1
        assert total and flat / total >= 0.25, (p["text"], flat, total)  # the rest is text ink


def test_blank_category_on_a_column_axis(app) -> None:
    """OI-381: the blank category is named on the axis."""
    session, out = app
    _visual(session, "column", *BASIC)
    session.driver.shot(out / "oi381_column.png")
    labels = _readout(session).get("axis_labels") or []
    assert any(t.startswith("(B") for t in labels) and "" not in labels, labels


def test_blank_item_of_a_slicer(app) -> None:
    """OI-381: the blank item of a slicer is named."""
    session, out = app
    _visual(session, "slicer", ("Category", "Fields"))
    session.driver.shot(out / "oi381_slicer.png")
    tree = session.driver.snapshot(json=True)["tree"]
    items, diffs = hunt.check_slicer_items(tree, CATEGORIES)
    assert "(Blank)" in items and "" not in items and not diffs, (items, diffs)


def test_interaction_names_keep_their_number_and_font(tmp_path) -> None:
    """OI-324: cut names keep the end with the number; the drop-down uses the label's font size."""
    import test_view3_panes as panes

    controller = panes._controller(tmp_path)
    controller._active_page()["visuals"] = []
    for index, title in enumerate(["Source", "Stacked column chart", "Stacked column chart 2", "Stacked column chart 3"]):
        controller.add_visual("column", title, 40 + 320 * index, 40, 300, 200)
    controller.selectVisual("Source")
    controller.setCurrentView("Report")
    _engine, component, window = panes._load_main(controller)
    panes._app().processEvents()
    titles = panes._all_named(window.contentItem(), "visualInteractionTitle")
    modes = panes._all_named(window.contentItem(), "visualInteractionMode")
    shown = [panes._elided(t) for t in titles]
    assert len(set(shown)) == 3 and shown[1].endswith("2") and shown[2].endswith("3"), shown
    assert {m.property("font").pixelSize() for m in modes} == {titles[0].property("font").pixelSize()}
    controller._dirty = False
    component.deleteLater()
    window.close()
