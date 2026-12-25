"""UX18.3 chart rows. Expected values are plain Python on the rows below."""

from __future__ import annotations

import csv
import os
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
import test_ux14_charts as charts  # noqa: E402

# OI-380: South has a blank first value (A) and B = 5, so no treemap tile is drawn for it
TREE = [("North", 10, 1), ("South", "", 5), ("West", 7, 4), ("West", 1, "")]


@pytest.mark.parametrize("vtype", ["treemap", "funnel", "waterfall", "ribbon"])
def test_export_keeps_a_category_with_a_blank_first_value(tmp_path, vtype) -> None:
    controller = charts._from_csv(tmp_path, "Region,A,B", TREE, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 600, 420, ("X-axis", "Region"), ("Y-axis", "A"), ("Y-axis", "B"))
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    got = {r[0]: r[1:] for r in rows[1:]}
    want = {}
    for region in ("North", "South", "West"):
        found = [[r[i] for r in TREE if r[0] == region and r[i] != ""] for i in (1, 2)]
        want[region] = [str(sum(v)) if v else "" for v in found]
    assert got == want, rows


# ------------------------------------------------------------------------------------------------ real app, both palettes

from test_ux17_charts import ROWS, _build, _labels_on, _nodes, app  # noqa: E402, F401


def _readout(session) -> dict:
    return next(n["chart_readout"] for n in _nodes(session) if n.get("chart_readout"))


def _canvas(session) -> list:
    return next(n["geometry"] for n in _nodes(session)
                if (n.get("objectName") or "").startswith("chartCanvas_") and n.get("visible", True))


def _width(text: str, px: int = 10) -> int:
    from PySide6.QtGui import QFont, QFontMetrics
    from PySide6.QtWidgets import QApplication
    _width.app = QApplication.instance() or QApplication([])
    font = QFont("sans-serif")
    font.setPixelSize(px)
    return QFontMetrics(font).horizontalAdvance(text)


@pytest.mark.parametrize("type_id", ["column", "line", "area", "lineClusteredColumn"])  # waterfall labels step up the bars
def test_value_labels_fit_side_by_side(app, type_id: str) -> None:
    """OI-325: labels that would lie on each other are left out, so what is drawn fits across the chart."""
    session, out = app
    _build(session, type_id, option="data labels")
    _labels_on(session)
    session.driver.shot(out / f"oi325_{type_id}.png")
    labels = _readout(session).get("value_labels") or []
    assert labels, "no label at all"
    rows = 2 if type_id == "lineClusteredColumn" else 1  # a column row and a line row
    assert sum(_width(t) for t in labels) <= rows * _canvas(session)[2], labels


def _drop(session, type_id: str, *pairs: tuple[str, str]) -> None:
    session.new_clean_page([])
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in pairs:
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")


@pytest.mark.parametrize("type_id", ["stackedArea", "area100", "stackedColumn", "ribbon", "column", "line", "lineClusteredColumn"])
def test_wrapped_legend_stays_above_the_plot(app, type_id: str) -> None:
    """OI-326: the plot, and the top tick label on it (5 px above), start under the last legend row."""
    session, out = app
    value = "Column_Y_axis" if type_id == "lineClusteredColumn" else "Y_axis"
    legend = "Column_legend" if type_id == "lineClusteredColumn" else "Legend"
    _drop(session, type_id, ("Category", "X_axis"), ("Value1", value), ("SubCategory", legend))
    session.driver.shot(out / f"oi326_{type_id}.png")
    readout = _readout(session)
    assert readout["legend_bottom"] > 20, readout["legend_bottom"]  # the legend did wrap
    assert readout["plot_top"] - 5 >= readout["legend_bottom"], (readout["plot_top"], readout["legend_bottom"])


@pytest.mark.parametrize("type_id", ["column", "stackedColumn", "line", "bar"])
def test_small_panels_can_be_told_apart(app, type_id: str) -> None:
    """OI-280: a panel too small for axis labels numbers its marks, and one key on the card names every number."""
    session, out = app
    _build(session, type_id, option="small multiples")
    session.driver.shot(out / f"oi280_{type_id}.png")
    nodes = _nodes(session)
    key = next(str(n["text"]) for n in nodes if n.get("objectName") == "smallMultiplesKey" and n.get("visible", True))
    assert key.startswith("1 Cat0") and "2 Cat0" in key, key  # the snapshot cuts a text at 60 characters
    marks = [n for n in nodes if (n.get("objectName") or "").startswith("smallMultipleMark_") and n.get("visible", True)]
    assert marks and {str(n["text"]) for n in marks} <= {str(i) for i in range(1, 9)}


@pytest.fixture(scope="module", params=["light", "dark"])
def dated(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux18_dates_{request.param}")
    with (data / "dates.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Date", "Value1", "Value2"])
        writer.writerows([f"{2025 + n % 2}-{n % 12 + 1:02d}-{n % 27 + 1:02d}", 100 + n, 7 + n] for n in range(48))
    out = Path(os.environ.get("UX17_SHOTS") or tempfile.mkdtemp(prefix="ux18_dates_")) / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("dates.csv")
    yield session, out
    session.stop_session()


@pytest.mark.parametrize("type_id", ["lineStackedColumn", "lineClusteredColumn"])
def test_title_stays_clear_of_the_drill_buttons(dated, type_id: str) -> None:
    """OI-349: with a date on the X axis the header (drill buttons) does not lie on the title text."""
    session, out = dated
    column = "Column_Y_axis"
    _drop(session, type_id, ("Date", "X_axis"), ("Value1", column))
    session.driver.shot(out / f"oi349_{type_id}.png")
    nodes = _nodes(session)
    header = next(n["geometry"] for n in nodes if n.get("objectName") == "visualHeader" and n.get("visible", True))
    title = next(n for n in nodes if n.get("objectName") == "chartTitleText" and n.get("visible", True))
    x, y, w, h = title["geometry"]
    hx, hy, hw, hh = header
    assert x + w <= hx or y >= hy + hh, (title["geometry"], header)
    assert "\u2026" not in str(title["text"]) and not title.get("truncated"), title


def test_map_labels_stay_inside_the_card(app) -> None:
    """OI-345: the label of the rightmost point is not cut at the card edge."""
    session, out = app
    _build(session, "map")
    _labels_on(session)
    session.driver.shot(out / "oi345_map.png")
    labels = _readout(session)["map_labels"]
    width = labels[0]["canvas"]  # canvas px (the page is zoomed on screen)
    assert {row["text"] for row in labels} == {r["Country"] for r in ROWS}, labels
    assert all(row["left"] >= 0 and row["right"] <= width for row in labels), (labels, width)


@pytest.mark.parametrize("type_id", ["filledMap", "shapeMap"])
def test_boundary_button_text_is_whole(app, type_id: str) -> None:
    """OI-347: the button shows its whole text."""
    session, out = app
    _build(session, type_id)
    session.driver.click("name=visualTab_build")
    session.driver.wait("idle")
    session.driver.shot(out / f"oi347_{type_id}.png")
    label = next(n for n in _nodes(session) if n.get("objectName") == "shapeMapChooseBoundaryLabel")
    _, _, w, h = label["geometry"]
    assert _width(str(label["text"]), 10) <= w + 4 or h >= 26, (label["geometry"], label["text"])  # one whole line, or two


@pytest.mark.parametrize("type_id", ["stackedArea", "area100", "ribbon", "waterfall"])
def test_one_gridline_per_value_tick(app, type_id: str) -> None:
    """OI-348: no gridlines at thirds beside the ones at the ticks."""
    session, out = app
    _build(session, type_id)
    session.driver.shot(out / f"oi348_{type_id}.png")
    readout = _readout(session)
    assert readout["value_ticks"], readout
    assert readout["grid_lines"] == len(readout["value_ticks"]), (readout["grid_lines"], readout["value_ticks"])


def test_model_arrow_follows_the_engine_filter_direction() -> None:
    """OI-350: the directions the Model view draws are the ones the engine filters by (relationships.py)."""
    import re

    from PySide6.QtQml import QJSEngine
    from PySide6.QtWidgets import QApplication

    from analytics_studio.relationships import relationship_filter_directions

    _width.app = QApplication.instance() or QApplication([])
    source = (ROOT / "analytics_studio" / "qml" / "ModelView.qml").read_text(encoding="utf-8")
    function = re.search(r"^    function relationshipFilterDirections\(.*?^    \}", source, re.M | re.S).group(0)
    engine = QJSEngine()
    directions = engine.evaluate("(" + function + ")")
    for cardinality in ("one_to_many", "many_to_one", "many_to_many", "one_to_one"):
        for cross in ("single", "both"):
            relationship = {"cardinality": cardinality, "cross_filter_direction": cross}
            shown = directions.call([engine.toScriptValue(relationship)]).toVariant()
            assert list(shown) == list(relationship_filter_directions(relationship)), relationship


def test_multi_row_card_values_have_enough_contrast(app) -> None:
    """OI-344: WCAG 1.4.3, at least 4.5:1."""
    session, out = app
    _drop(session, "multiRowCard", ("Category", "Fields"), ("Value1", "Fields"))
    session.driver.shot(out / "oi344.png")
    nodes = list(hunt.walk_tree(session.driver.snapshot(json=True, contrast=True)["tree"]))
    ratios = [n.get("contrast") for n in nodes
              if (n.get("objectName") or "").startswith("multiRowValue_") and n.get("contrast")]
    assert ratios and min(ratios) >= 4.5, ratios[:4]


def _sides_missing(path: Path, rect: list[int]) -> list[str]:
    """The sides of a frame at rect (window px) with no frame pixel near the middle of the side."""
    from PySide6.QtGui import QColor, QImage

    image = QImage(str(path))
    x, y, w, h = rect
    probes = {"left": [(x + d, y + h // 2) for d in range(-2, 3)], "right": [(x + w + d, y + h // 2) for d in range(-3, 2)],
              "top": [(x + w // 2, y + d) for d in range(-2, 3)], "bottom": [(x + w // 2, y + h + d) for d in range(-3, 2)]}
    return [side for side, points in probes.items()
            if all(QColor(image.pixel(px, py)).lightness() > 250 for px, py in points)]


def test_visual_frame_has_four_sides_at_three_page_scales(app) -> None:
    """OI-303: a slicer's frame, selected, on a page scaled to fit."""
    session, out = app
    _drop(session, "slicer", ("Category", "Fields"))
    d = session.driver
    missing = {}
    for step in range(3):
        body = next(n["geometry"] for n in _nodes(session)
                    if (n.get("objectName") or "").startswith("slicerBody_") and n.get("visible", True))
        zoom = next(int(str(n["text"])[:-1]) / 100 for n in _nodes(session)
                    if str(n.get("text", "")).endswith("%") and str(n["text"])[:-1].isdigit() and n.get("visible", True))
        frame = [body[0] - round(6 * zoom), body[1] - round(6 * zoom), body[2] + round(12 * zoom), body[3] + round(12 * zoom)]
        d.shot(out / f"oi303_{step}.png")
        missing[step] = _sides_missing(out / f"oi303_{step}.png", frame)
        d.click("name=zoomOutButton")
        d.wait("idle")
    assert not any(missing.values()), missing


@pytest.fixture(scope="module", params=["light", "dark"])
def blanks(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux18_blank_{request.param}")
    with (data / "charts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ROWS[0]))
        writer.writeheader()
        writer.writerows({**r, "Category": "" if r["Category"] == "Cat01" else r["Category"]} for r in ROWS)
    out = Path(os.environ.get("UX17_SHOTS") or tempfile.mkdtemp(prefix="ux18_blank_")) / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("charts.csv")
    yield session, out
    session.stop_session()
    session.close_refs()


@pytest.mark.parametrize("type_id", ["column", "line", "area", "bar"])
def test_small_panel_key_names_the_blank_category(blanks, type_id: str) -> None:
    """OI-280: the blank category of the data has a name in the key."""
    session, out = blanks
    _build(session, type_id, option="small multiples")
    session.driver.shot(out / f"oi280_blank_{type_id}.png")
    key = next(str(n["text"]) for n in _nodes(session) if n.get("objectName") == "smallMultiplesKey" and n.get("visible", True))
    assert "(Blank)" in key, key


def test_horizontal_panel_numbers_stand_beside_the_plot(app) -> None:
    """OI-280: on horizontal bars the number is left of its panel's plot, so it shows for any bar length or sign."""
    session, out = app
    _build(session, "bar", option="small multiples")
    session.driver.shot(out / "oi280_bar_beside.png")
    nodes = _nodes(session)
    marks = [n["geometry"] for n in nodes if (n.get("objectName") or "").startswith("smallMultipleMark_") and n.get("visible", True)]
    plots = [n["plot"][0] for n in nodes if n.get("plot")]
    assert marks and plots, (marks, plots)
    assert all(any(0 <= left - (x + w) <= 8 for left in plots) for x, y, w, h in marks), (marks, plots)


def test_negative_columns_keep_the_label_of_the_largest(tmp_path) -> None:
    """OI-325: negative columns all label on the zero line; the largest value keeps its label."""
    values = {"Parts": "3105.50", "Services": "1500.25", "Accessories": "0", "Components": "-987.65",
              "Clothing": "-2500.10", "Bikes": "-4123.55"}
    (tmp_path / "neg.csv").write_text("Category,Value2\n" + "".join(f"{k},{v}\n" for k, v in values.items()))
    session = hunt.ChartHunt(tmp_path, tmp_path, "light", shots_only=True)
    session.start_session("neg.csv")
    try:
        _drop(session, "column", ("Category", "X_axis"), ("Value2", "Y_axis"))
        _labels_on(session)
        session.driver.shot(tmp_path / "oi325_negative.png")
        labels = _readout(session)["value_labels"]
    finally:
        session.stop_session()
        session.close_refs()
    assert "-4,123.55" in labels, labels
