"""CLICK2 fix round: dense negative stacks select the segment they paint, a plain negative bar label stays off the
category names, and a highlighted line value outside the range stays on the plot.

Invented data only. Offscreen QQuickView, real mouse clicks (QTest) and real pixels from the window grab. The
rectangles are written out here from the padding and stacking rules (see test_click2_stacked_negative.py).
"""
from __future__ import annotations

import math
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"
WIDTH, HEIGHT = 420, 300
DENSE_N = 300
DENSE_TYPES = ["stackedColumn", "lineStackedColumn", "column100", "stackedBar", "bar100"]
HORIZONTAL = {"stackedBar", "bar100"}
HUNDRED = {"column100", "bar100"}
SERIES = "#0078d4"
LINE = "#c65911"
SEGS = ["Owned", "Leased"]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["click2 fix round tests"])


def _settle(view: QQuickView, root: QObject):
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    return view.grabWindow()


def _invoke(root: QObject, name: str, *args):
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *qargs)
    return res.toVariant() if hasattr(res, "toVariant") else res


def _plain(value):
    return value.toVariant() if hasattr(value, "toVariant") else value


def _series(data, labels, seg_labels=SEGS):
    """Stacked series: the category total is the sum of its numbers (blank counts as nothing)."""
    out = []
    for i, numbers in enumerate(data):
        known = [v for v in numbers if v is not None]
        segments = [{"label": seg_labels[j], "value": v} for j, v in enumerate(numbers)]
        out.append({"label": labels[i], "value": sum(known) if known else None, "segments": segments})
    return out


def _open(chart_type: str, series, *, labels=False, line=None, highlight_line=None, width=WIDTH, height=HEIGHT):
    props = {
        "width": float(width), "height": float(height), "chartType": chart_type,
        "showDataLabels": labels, "showXAxis": True, "showYAxis": True, "showXTitle": False,
        "showYTitle": False, "showGridlines": False, "showLegend": False,
        "visualName": "Click2FixChart", "filterOnCategory": True, "series": series,
    }
    if line is not None:
        props["lineSeries"] = line
    if highlight_line is not None:
        props["highlightLineSeries"] = highlight_line
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    image = _settle(view, root)
    canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == "chartCanvas_Click2FixChart")
    return view, root, canvas, image


def _size(canvas: QQuickItem) -> tuple[int, int]:
    return int(canvas.width()), int(canvas.height())


def _origin(canvas: QQuickItem) -> tuple[float, float]:
    origin = canvas.mapToScene(QPointF(0, 0))
    return origin.x(), origin.y()


def _local(canvas: QQuickItem, x: float, y: float) -> tuple[float, float]:
    """Canvas-local position the click really reaches: the window pixel is whole."""
    ox, oy = _origin(canvas)
    return round(ox + x) - ox, round(oy + y) - oy


def _pixel(image, canvas: QQuickItem, x: float, y: float) -> str:
    ox, oy = _origin(canvas)
    return image.pixelColor(round(ox + x), round(oy + y)).name()


def _clicked(root: QObject) -> list[str]:
    seen: list[str] = []
    QObject.connect(root, "2categoryRequested(QString)", lambda name: seen.append(str(name)))
    return seen


def _click(view, canvas, x: float, y: float) -> None:
    ox, oy = _origin(canvas)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(ox + x), round(oy + y)))
    QGuiApplication.processEvents()


def _geometry(root: QObject, chart_type: str, width: int, height: int, labels: bool):
    """Plot rectangle: left 38 (or the side label pad for bars), top 9 or 20 with labels, bottom 25, right 8."""
    pad_left = float(_invoke(root, "sideBarPadLeft", width)) if chart_type in HORIZONTAL else 38.0
    pad_top = 20.0 if labels else 9.0
    plot_w = max(12.0, width - pad_left - 8)
    plot_h = max(12.0, height - pad_top - 25)
    return pad_left, pad_top, plot_w, plot_h


def _nice_range(lo: float, hi: float) -> tuple[float, float]:
    """UX6.2: a stacked combo's value axis is the nice tick range of the stack and the line (from docs, not measured).
    ChartCard.niceTicks(lo, hi, 5) written out again for the check: 1-2-2.5-5-10 steps, first and last tick."""
    if hi - lo <= 0:
        return 0.0, 1.0
    raw_step = (hi - lo) / 5
    power = 10 ** math.floor(math.log10(raw_step))
    fraction = raw_step / power
    nice = 1 if fraction <= 1 else 2 if fraction <= 2 else 2.5 if fraction <= 2.5 else 5 if fraction <= 5 else 10
    step = nice * power
    return round(math.floor(lo / step + 1e-9) * step, 8), round(math.ceil(hi / step - 1e-9) * step, 8)


def _model(chart_type: str, data, line=None):
    """Scale and part rectangles of signed stacks. data rows: segment lists (plain totals for plain lineStackedColumn)."""
    hundred = chart_type in HUNDRED
    cats = []  # (parts, positive sum, negative sum); a part is (series, value, lo, hi, raw)
    totals = []
    for numbers in data:
        vals = [0.0 if v is None else float(v) for v in numbers]
        absum = sum(abs(v) for v in vals)
        unit = (100.0 / absum if absum else 0.0) if hundred else 1.0
        parts, pos, neg = [], 0.0, 0.0
        for j, raw in enumerate(vals):
            v = raw * unit
            if v > 0:
                parts.append((j, v, pos, pos + v, raw))
                pos += v
            elif v < 0:
                parts.append((j, v, neg + v, neg, raw))
                neg += v
        cats.append((parts, pos, neg))
        totals.append(sum(vals))
    line = list(line or [])
    top = max([0.0] + [c[1] for c in cats] + [v for v in line if v > 0])
    bottom = min([0.0] + [c[2] for c in cats] + [v for v in line if v < 0])
    if chart_type == "lineStackedColumn":
        bottom, top = _nice_range(bottom, top)
    span = top - bottom if top - bottom > 0 else 1.0
    return {"cats": cats, "top": top, "bottom": bottom, "span": span, "horizontal": chart_type in HORIZONTAL,
            "totals": totals}


def _rects(model, geo, n: int):
    """Painted rectangle of every part of every category: dict(cat, series, value, raw, x, y, w, h)."""
    pad_left, pad_top, plot_w, plot_h = geo
    top, bottom, span = model["top"], model["bottom"], model["span"]
    out = []
    for i, (parts, _, _) in enumerate(model["cats"]):
        for series, value, lo, hi, raw in parts:
            if model["horizontal"]:
                step = plot_h / n
                bar_h = max(3.0, step * 0.64)
                y0 = pad_top + i * step + step * 0.18
                x = pad_left + plot_w * (lo - bottom) / span
                w = plot_w * (hi - lo) / span
                out.append(dict(cat=i, series=series, value=value, raw=raw, x=x, y=y0, w=w, h=bar_h))
            else:
                step = plot_w / n
                bar_w = max(5.0, step * 0.56)
                x0 = pad_left + i * step + (step - bar_w) / 2
                y = pad_top + plot_h * (top - hi) / span
                h = plot_h * (hi - lo) / span
                out.append(dict(cat=i, series=series, value=value, raw=raw, x=x0, y=y, w=bar_w, h=h))
    return out


def _inside(rc, x: float, y: float) -> bool:
    return rc["x"] <= x <= rc["x"] + rc["w"] and rc["y"] <= y <= rc["y"] + rc["h"]


def _expected_click(rects, x: float, y: float, labels) -> list[str]:
    """The category whose painted rectangle holds the point (edges inclusive); the last painted one wins."""
    hit = -1
    for rc in rects:
        if _inside(rc, x, y):
            hit = max(hit, rc["cat"])
    return [] if hit < 0 else [labels[hit]]


def _dense_data():
    rows = []
    for i in range(DENSE_N):
        a = (i * 7) % 23 - 8 or 4  # never zero
        b = (i * 5) % 17 - 6 or -3
        rows.append([a, b])
    return rows


def _pixel_grid(rc, canvas):
    """Window-pixel points inside one painted rectangle (rounded the way a real click lands), unique."""
    seen, out = set(), []
    for fx in (0.05, 0.3, 0.5, 0.7, 0.95):
        for fy in (0.05, 0.3, 0.5, 0.7, 0.95):
            x, y = _local(canvas, rc["x"] + rc["w"] * fx, rc["y"] + rc["h"] * fy)
            if _inside(rc, x, y) and (x, y) not in seen:
                seen.add((x, y))
                out.append((x, y))
    return out


@pytest.mark.parametrize("chart_type", DENSE_TYPES)
def test_dense_negative_stack_selects_the_painted_segment_under_each_sample(app, chart_type: str) -> None:
    data = _dense_data()
    labels = [f"C{i:03d}" for i in range(DENSE_N)]
    view, root, canvas, _ = _open(chart_type, _series(data, labels), width=WIDTH, height=HEIGHT)
    try:
        clicked = _clicked(root)
        geo = _geometry(root, chart_type, *_size(canvas), labels=False)
        model = _model(chart_type, data)
        rects = _rects(model, geo, DENSE_N)
        assert len(rects) >= DENSE_N, (chart_type, len(rects))
        solid_cats = set()
        checked = 0
        for rc in rects:
            own = rc["cat"]
            later = [o for o in rects if o["cat"] > own]
            solid, covered = [], []
            for x, y in _pixel_grid(rc, canvas):
                (covered if any(_inside(o, x, y) for o in later) else solid).append((x, y))
            # a few solid pixels must select this category; a few covered pixels must select the last painted bar
            for x, y in solid[:: max(1, len(solid) // 3)][:3]:
                before = len(clicked)
                _click(view, canvas, x, y)
                assert clicked[before:] == [labels[own]], (chart_type, own, x, y, clicked[before:])
                solid_cats.add(own)
                checked += 1
            for x, y in covered[:2]:
                before = len(clicked)
                _click(view, canvas, x, y)
                assert clicked[before:] == _expected_click(rects, x, y, labels), (chart_type, own, x, y)
                checked += 1
        assert checked >= DENSE_N, (chart_type, checked)
        assert len(solid_cats) >= int(0.9 * DENSE_N), (chart_type, len(solid_cats), DENSE_N)
    finally:
        view.close()


def _plain_labels(root: QObject) -> list[dict]:
    return list(_plain(root.property("lastDrawnPlainLabels")) or [])


def test_plain_negative_bar_label_moves_inside_the_bar_end_when_it_would_overprint_the_axis(app) -> None:
    totals = [14.0, 9.0, -20.0, 12.0, -4.0]  # UX6.2: -20 is the bottom tick of the nice range -20..20
    labels = ["North", "South", "East", "West", "Mid"]
    series = [{"label": labels[i], "value": v} for i, v in enumerate(totals)]
    # a line overlay is needed: without lineSeries the chart shows its empty message (no bars, no labels)
    line = [{"label": labels[i], "value": v} for i, v in enumerate([5.0, 4.0, 3.0, 2.0, 1.0])]
    view, root, canvas, _ = _open("lineStackedColumn", series, labels=True, line=line)
    try:
        geo = _geometry(root, "lineStackedColumn", *_size(canvas), labels=True)
        pad_left, pad_top, plot_w, plot_h = geo
        plot_bottom = pad_top + plot_h
        model = _model("lineStackedColumn", [[v] for v in totals], line=[5.0, 4.0, 3.0, 2.0, 1.0])
        top, bottom, span = model["top"], model["bottom"], model["span"]
        recorded = _plain_labels(root)
        assert len(recorded) == len(totals), recorded
        for i, v in enumerate(totals):
            end = pad_top + plot_h * (top - v) / span
            rec = recorded[i]
            if v < 0 and end + 13 > plot_bottom:
                # the most negative bar: its label sits inside the bar end, above the bottom edge of the bar
                assert rec["baseline"] == "bottom", (i, rec)
                assert abs(rec["y"] - (end - 3)) < 0.5, (i, rec, end)
                assert rec["y"] < end and rec["y"] > pad_top + plot_h * (top / span), (i, rec)
                assert rec["y"] + 2 <= plot_bottom, (i, rec, plot_bottom)
            elif v < 0:
                assert rec["baseline"] == "top", (i, rec)
                assert abs(rec["y"] - (end + 3)) < 0.5, (i, rec, end)
            else:
                assert rec["baseline"] == "bottom", (i, rec)
                assert abs(rec["y"] - max(10, end - 3)) < 0.5, (i, rec, end)
        # the case under test is really present: the most negative bar is the one moved inside
        assert any(v < 0 and pad_top + plot_h * (top - v) / span + 13 > plot_bottom for v in totals)
        assert bottom == -20.0 and top == 20.0  # UX6.2: nice range of -20 and 14
    finally:
        view.close()


def test_highlighted_line_values_outside_the_range_are_drawn_on_the_plot(app) -> None:
    totals = [14.0, 9.0, 15.0, 12.0]
    labels = ["North", "South", "East", "West"]
    series = [{"label": labels[i], "value": v} for i, v in enumerate(totals)]
    line = [{"label": labels[i], "value": v} for i, v in enumerate([-5.0, 3.0, -20.0, 4.0])]
    highlight = [{"label": "South", "value": 30.0}, {"label": "West", "value": -25.0}]
    view, root, canvas, image = _open("lineStackedColumn", series, line=line, highlight_line=highlight)
    try:
        geo = _geometry(root, "lineStackedColumn", *_size(canvas), labels=False)
        pad_left, pad_top, plot_w, plot_h = geo
        plot_bottom = pad_top + plot_h
        step = plot_w / len(totals)
        top, bottom = 30.0, -25.0  # the highlighted values join the scale: 15 and -20 alone would not reach them
        span = top - bottom
        for idx, value in ((1, 30.0), (3, -25.0)):
            x = pad_left + step * (idx + 0.5)
            y = pad_top + plot_h * (top - value) / span
            assert pad_top <= y <= plot_bottom, (labels[idx], value, y, pad_top, plot_bottom)
            assert _pixel(image, canvas, x, y) == LINE, (labels[idx], value, x, y)
    finally:
        view.close()


LABEL = "#425466"


def _open_plain(totals, labels, *, props=None, height=HEIGHT):
    series = [{"label": labels[i], "value": v} for i, v in enumerate(totals)]
    # the line runs at mid height, clear of the negative bar's label
    line = [{"label": labels[i], "value": max(totals) / 2} for i in range(len(totals))]
    view, root, canvas, image = _open("lineStackedColumn", series, labels=True, line=line, height=height)
    if props:
        for key, value in props.items():
            root.setProperty(key, value)
        image = _settle(view, root)
    return view, root, canvas, image


def _most_negative(root, canvas, totals):
    """The record of the lowest bar, with the bar's length from the zero line and the zero line position."""
    _, pad_top, _, plot_h = _geometry(root, "lineStackedColumn", *_size(canvas), labels=True)
    # UX6.2: a stacked combo's value axis is the nice tick range of the stack and the line (from docs, not measured)
    bottom, top = _nice_range(min(0.0, *totals), max(0.0, 1.0, *totals, max(totals) / 2))
    low = totals.index(min(totals))
    rec = _plain_labels(root)[low]
    zero = pad_top + plot_h * top / (top - bottom)
    assert rec["baseline"] == "bottom", rec  # the case under test: the label was moved inside the bar end
    return rec, plot_h * -bottom / (top - bottom), zero


def _label_pixels(image, canvas, rec, y_from: float, y_to: float):
    ox, oy = _origin(canvas)
    return [image.pixelColor(x, y)
            for x in range(round(ox + rec["x"] - 8), round(ox + rec["x"] + 9))
            for y in range(round(oy + y_from), round(oy + y_to) + 1)]


def test_plain_negative_bar_label_inside_a_long_bar_is_white(app) -> None:
    totals = [14.0, 9.0, -20.0, 12.0, -4.0]  # UX6.2: -20 is the bottom tick of the nice range -20..20
    labels = ["North", "South", "East", "West", "Mid"]
    view, root, canvas, image = _open_plain(totals, labels)
    try:
        rec, length, _ = _most_negative(root, canvas, totals)
        assert length >= 13, length
        assert rec["color"] == "#ffffff", rec
        pixels = _label_pixels(image, canvas, rec, rec["y"] - 11, rec["y"])
        assert any(p.red() > 200 and p.green() > 220 and p.blue() > 235 for p in pixels), "no white text on the bar"
        # every label that is not on a bar keeps the label colour
        others = [r["color"] for r in _plain_labels(root) if r["text"] != rec["text"]]
        assert others == [LABEL] * 4, others
    finally:
        view.close()


def test_plain_negative_bar_label_over_a_short_bar_keeps_the_label_colour(app) -> None:
    # UX6.2: the bar must end on the bottom tick of the nice range to be moved inside, so the short bar (-1 of -1..4,
    # tick step 1) needs a small chart: its length is a fifth of the plot height, under 13
    totals = [4.0, 2.0, -1.0, 3.0]
    labels = ["North", "South", "East", "West"]
    view, root, canvas, image = _open_plain(totals, labels, height=150)
    try:
        rec, length, zero = _most_negative(root, canvas, totals)
        # UX6.2: the bar cannot be shorter than a fifth of the plot on the nice range, so the baseline is inside the
        # bar (a few px under the zero line) and the top of the 11 px text is above the zero line
        assert length < 13 and rec["y"] - 11 < zero, (length, rec, zero)
        assert rec["color"] == LABEL, rec
        # the part of the text above the zero line sits on white and is still visible
        pixels = _label_pixels(image, canvas, rec, rec["y"] - 11, zero - 2)
        assert any(p.red() < 180 and p.blue() < 190 for p in pixels), "label not visible above the zero line"
    finally:
        view.close()


@pytest.mark.parametrize("props", [
    {"highlightSeries": [{"label": "East", "value": -5.0}]},  # the bar is greyed
    {"seriesColor": "#FFC000"},  # light bar: the label colour reads better than white
], ids=["highlighted", "light_series_colour"])
def test_plain_negative_bar_label_on_a_pale_bar_keeps_the_label_colour(app, props) -> None:
    totals = [14.0, 9.0, -20.0, 12.0]  # UX6.2: -20 is the bottom tick of the nice range -20..20
    labels = ["North", "South", "East", "West"]
    view, root, canvas, _ = _open_plain(totals, labels, props=props)
    try:
        rec, length, _ = _most_negative(root, canvas, totals)
        assert length >= 13, length
        assert rec["color"] == LABEL, rec
    finally:
        view.close()


def test_plain_negative_bar_label_wider_than_its_bar_keeps_the_label_colour(app) -> None:
    totals = [14.0] * 11 + [-123456789.5]
    labels = [f"C{i}" for i in range(12)]
    view, root, canvas, _ = _open_plain(totals, labels)
    try:
        rec, length, _ = _most_negative(root, canvas, totals)
        _, _, plot_w, _ = _geometry(root, "lineStackedColumn", *_size(canvas), labels=True)
        thick = max(5.0, plot_w / len(totals) * 0.56)
        assert length >= 13 and 5.5 * len(rec["text"]) * 0.8 > thick, (length, rec, thick)
        # white would vanish where the text leaves the bar (a lost minus sign reads as a different number)
        assert rec["color"] == LABEL, rec
    finally:
        view.close()
