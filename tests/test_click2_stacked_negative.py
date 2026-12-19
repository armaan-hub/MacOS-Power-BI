"""CLICK2: stacked and 100% charts with negative numbers draw and click each segment on its own sign.

Invented data only. Offscreen QQuickView, real mouse clicks (QTest) and real pixels from the window grab. The rectangles
are written out here from the padding and stacking rules (positive parts up or right from zero, negative parts down or
left from zero, each in series order; 100% shares are value / sum of absolute values; with a negative number the value
scale runs from the most negative sum to the most positive sum). With no negative number the same rules give today's
geometry, so the all-positive and zero-and-blank datasets pin today's paint and click behaviour.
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
CATS = ["North", "South", "East", "West"]
SEGS = ["Owned", "Leased"]
DATASETS = {
    "mixed": [[20, -6], [-12, 8], [10, 5], [-9, -3]],
    "all-negative": [[-20, -6], [-12, -8], [-10, -5], [-9, -3]],
    "all-positive": [[20, 6], [12, 8], [10, 5], [9, 3]],
    "zero-and-blank": [[0, None], [-12, 8], [10, 5], [None, None]],
    "zero-and-blank-no-negative": [[0, None], [12, 8], [10, 5], [None, None]],
}
STACKED = ["stackedColumn", "column100", "stackedBar", "bar100"]
HORIZONTAL = {"stackedBar", "bar100"}
HUNDRED = {"column100", "bar100"}
GREY_LINE = "#647382"
BLANK_FILL = "#d4dce3"
LINE = "#c65911"
SERIES = "#0078d4"  # the chart series colour (palette index 0 and the plain bar fill)


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["click2 stacked negative tests"])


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


def _series(data, formatted: bool, labels=CATS):
    """Stacked series: the category total is the sum of its numbers (blank counts as nothing)."""
    out = []
    for i, numbers in enumerate(data):
        known = [v for v in numbers if v is not None]
        segments = []
        for j, v in enumerate(numbers):
            item = {"label": SEGS[j], "value": v}
            if formatted and v is not None:
                item["text"] = f"{v:,.2f}"
            segments.append(item)
        out.append({"label": labels[i], "value": sum(known) if known else None, "segments": segments})
    return out


def _plain_series(totals):
    return [{"label": CATS[i], "value": v} for i, v in enumerate(totals)]


def _open(chart_type: str, series, *, labels=False, line=None, highlight=None, width=WIDTH, height=HEIGHT):
    props = {
        "width": float(width), "height": float(height), "chartType": chart_type,
        "showDataLabels": labels, "showXAxis": True, "showYAxis": True, "showXTitle": False,
        "showYTitle": False, "showGridlines": False, "showLegend": False,
        "visualName": "Click2Chart", "filterOnCategory": True, "series": series,
    }
    if line is not None:
        props["lineSeries"] = [{"label": CATS[i], "value": v} for i, v in enumerate(line)]
    if highlight is not None:
        props["highlightSeries"] = highlight
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    image = _settle(view, root)
    canvas = next(c for c in root.findChildren(QQuickItem) if c.objectName() == "chartCanvas_Click2Chart")
    return view, root, canvas, image


def _size(canvas: QQuickItem) -> tuple[int, int]:
    """The chart canvas size: the card puts it inside the window, so the plot uses the canvas, not the window."""
    return int(canvas.width()), int(canvas.height())


def _origin(canvas: QQuickItem) -> tuple[float, float]:
    origin = canvas.mapToScene(QPointF(0, 0))
    return origin.x(), origin.y()


def _local(canvas: QQuickItem, x: float, y: float) -> tuple[float, float]:
    """Canvas-local position the click really reaches: the window pixel is whole, the canvas origin may not be."""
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


def _nice_top(top: float) -> float:
    """UX3.3: the last tick of ChartCard.niceTicks(0, top, 5), written out again for the check."""
    if top <= 0:
        return 1.0
    raw_step = top / 5
    power = 10 ** math.floor(math.log10(raw_step))
    fraction = raw_step / power
    nice = 1 if fraction <= 1 else 2 if fraction <= 2 else 2.5 if fraction <= 2.5 else 5 if fraction <= 5 else 10
    step = nice * power
    return round(math.ceil(top / step) * step, 8)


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
    """Rectangles, scale and line points as the rules give them. data: segment lists, or totals for lineStackedColumn."""
    hundred = chart_type in HUNDRED
    horizontal = chart_type in HORIZONTAL
    line = list(line or [])
    cats = []  # (parts, positive sum, negative sum); a part is (series, value, lo, hi, raw)
    totals = []
    if chart_type == "lineStackedColumn":
        for entry in data:
            v = 0.0 if entry is None else float(entry)
            cats.append(([(-1, v, min(0.0, v), max(0.0, v), v)] if v else [], max(0.0, v), min(0.0, v)))
            totals.append(v)
    else:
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
    negative = any(c[2] < 0 for c in cats) or any(v < 0 for v in line) or any(t < 0 for t in totals)
    if negative:
        top = max([0.0] + [c[1] for c in cats] + [v for v in line if v > 0])
        bottom = min([0.0] + [c[2] for c in cats] + [v for v in line if v < 0])
        if chart_type == "lineStackedColumn":
            bottom, top = _nice_range(bottom, top)
    elif hundred:
        top, bottom = 100.0, 0.0
    else:
        top = max([0.0] + totals + line)
        bottom = 0.0
        if chart_type != "lineStackedColumn":  # UX3.3: no negative number, so the scale is the nice tick range
            top = _nice_top(top)
    span = top - bottom if top - bottom > 0 else 1.0
    return {"cats": cats, "top": top, "bottom": bottom, "span": span, "line": line, "horizontal": horizontal,
            "negative": negative}


def _rects(model, geo, n: int):
    """Painted rectangle of every part of every category: dict(series, value, raw, x, y, w, h, cat)."""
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


def _point(model, geo, n: int, chart_type: str, i: int, v: float):
    """Pixel of value v at the centre of category i (vertical: y is the value; horizontal: x is the value)."""
    pad_left, pad_top, plot_w, plot_h = geo
    if chart_type in HORIZONTAL:
        return pad_left + plot_w * (v - model["bottom"]) / model["span"], pad_top + plot_h / n * (i + 0.5)
    return pad_left + plot_w / n * (i + 0.5), pad_top + plot_h * (model["top"] - v) / model["span"]


def _expected_click(rects, x: float, y: float, labels=CATS) -> list[str]:
    """The category whose painted rectangle holds the point (edges inclusive); the last painted one wins."""
    hit = -1
    for rc in rects:
        if rc["x"] <= x <= rc["x"] + rc["w"] and rc["y"] <= y <= rc["y"] + rc["h"]:
            hit = max(hit, rc["cat"])
    return [] if hit < 0 else [labels[hit]]


def _full_boxes(model, geo, n: int, chart_type: str):
    """Today's 100% clickable area: the whole column or row of every category (kept for charts with no negative)."""
    pad_left, pad_top, plot_w, plot_h = geo
    out = []
    for i in range(n):
        if chart_type in HORIZONTAL:
            step = plot_h / n
            out.append(dict(cat=i, x=pad_left, y=pad_top + i * step + step * 0.18, w=plot_w, h=max(3.0, step * 0.64)))
        else:
            step = plot_w / n
            bar_w = max(5.0, step * 0.56)
            out.append(dict(cat=i, x=pad_left + i * step + (step - bar_w) / 2, y=pad_top, w=bar_w, h=plot_h))
    return out


def _inside_any(rects, x: float, y: float, margin: float) -> bool:
    return any(rc["x"] - margin <= x <= rc["x"] + rc["w"] + margin and rc["y"] - margin <= y <= rc["y"] + rc["h"] + margin
               for rc in rects)


def _is_grey(hex_colour: str) -> bool:
    """A grey line pixel (antialiased): darker than the white card and not a series colour."""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return r < 215 and max(r, g, b) - min(r, g, b) < 60


def _fill(root: QObject, rc, highlighted: bool) -> str:
    if highlighted:
        return BLANK_FILL
    return SERIES if rc["series"] < 0 else str(_invoke(root, "pieColor", rc["series"]))


def _cases():
    for chart in STACKED:
        for name in DATASETS:
            yield chart, name


CASE_IDS = [f"{c}-{d}" for c, d in _cases()]


@pytest.mark.parametrize("chart_type,dataset", list(_cases()), ids=CASE_IDS)
def test_segments_are_painted_where_the_rule_puts_them(app, chart_type: str, dataset: str) -> None:
    data = DATASETS[dataset]
    view, root, canvas, image = _open(chart_type, _series(data, formatted=False))
    try:
        geo = _geometry(root, chart_type, *_size(canvas), labels=False)
        model = _model(chart_type, data)
        rects = _rects(model, geo, len(data))
        fills = set()
        for rc in rects:
            fill = _fill(root, rc, False)
            fills.add(fill)
            if rc["w"] < 1 or rc["h"] < 1:
                continue
            points = [(rc["x"] + rc["w"] / 2, rc["y"] + rc["h"] / 2)]
            if rc["w"] >= 4 and rc["h"] >= 4:
                points += [(rc["x"] + 2, rc["y"] + rc["h"] / 2), (rc["x"] + rc["w"] - 2, rc["y"] + rc["h"] / 2),
                           (rc["x"] + rc["w"] / 2, rc["y"] + 2), (rc["x"] + rc["w"] / 2, rc["y"] + rc["h"] - 2)]
            for x, y in points:
                assert _pixel(image, canvas, x, y) == fill.lower(), (chart_type, dataset, rc, x, y)
        # nothing painted outside the plot: margins left, right, above and below the plot hold no segment colour
        pad_left, pad_top, plot_w, plot_h = geo
        outside = [(pad_left - 2, pad_top + plot_h / 2), (pad_left + plot_w + 2, pad_top + plot_h / 2),
                   (pad_left + plot_w / 2, pad_top - 3)]
        if not model["horizontal"]:
            outside.append((pad_left + plot_w / 2, pad_top + plot_h + 2))
        for x, y in outside:
            assert _pixel(image, canvas, x, y).lower() not in {f.lower() for f in fills}, (chart_type, dataset, x, y)
        if model["negative"]:
            # the zero line is drawn on the signed path, in the blank strip beside the stacks
            zero = pad_top + plot_h * model["top"] / model["span"] if not model["horizontal"] \
                else pad_left + plot_w * (-model["bottom"]) / model["span"]
            if not model["horizontal"]:
                around = {_pixel(image, canvas, pad_left + 1, y) for y in range(math.floor(zero) - 1, math.ceil(zero) + 2)}
            else:
                around = {_pixel(image, canvas, x, pad_top + 1) for x in range(math.floor(zero) - 1, math.ceil(zero) + 2)}
            assert any(_is_grey(c) for c in around), (chart_type, dataset, around)
    finally:
        view.close()


@pytest.mark.parametrize("chart_type,dataset", list(_cases()), ids=CASE_IDS)
def test_clicks_select_only_the_painted_segment_under_them(app, chart_type: str, dataset: str) -> None:
    data = DATASETS[dataset]
    view, root, canvas, _ = _open(chart_type, _series(data, formatted=False))
    try:
        clicked = _clicked(root)
        geo = _geometry(root, chart_type, *_size(canvas), labels=False)
        model = _model(chart_type, data)
        rects = _rects(model, geo, len(data))
        if chart_type in HUNDRED and not model["negative"]:
            rects = rects + _full_boxes(model, geo, len(data), chart_type)
        checked = 0
        for rc in rects:
            if rc["w"] < 1 or rc["h"] < 1:
                continue
            before = len(clicked)
            _click(view, canvas, rc["x"] + rc["w"] / 2, rc["y"] + rc["h"] / 2)
            assert clicked[before:] == [CATS[rc["cat"]]], (chart_type, dataset, rc)
            checked += 1
        assert checked >= 4
        pad_left, pad_top, plot_w, plot_h = geo
        cw, ch = _size(canvas)
        for k in range(0, cw, 13):
            for m in range(0, ch, 13):
                x, y = _local(canvas, k + 0.5, m + 0.5)
                if x < 0 or y < 0 or x >= cw or y >= ch:
                    continue
                if _inside_any(rects, x, y, 1.5):
                    continue  # on or next to an edge: left to the exact check above
                before = len(clicked)
                _click(view, canvas, x, y)
                expected = _expected_click(rects, x, y)
                assert clicked[before:] == expected, (chart_type, dataset, x, y, expected)
    finally:
        view.close()


@pytest.mark.parametrize("dataset", ["mixed", "all-negative", "zero-and-blank"])
def test_labels_are_recorded_for_drawn_segments(app, dataset: str) -> None:
    data = DATASETS[dataset]
    for chart_type in ("stackedColumn", "stackedBar", "column100"):
        view, root, canvas, _ = _open(chart_type, _series(data, formatted=True), labels=True)
        try:
            geo = _geometry(root, chart_type, *_size(canvas), labels=True)
            model = _model(chart_type, data)
            rects = _rects(model, geo, len(data))
            hundred = chart_type in HUNDRED
            drawn = [rc for rc in rects if rc["series"] >= 0
                     and (abs(rc["w"]) >= 26 if chart_type in HORIZONTAL else abs(rc["h"]) >= 18)]
            raw = root.property("lastDrawnValueLabels")
            recorded = list(raw.toVariant() if hasattr(raw, "toVariant") else raw)
            if hundred:
                assert len(recorded) == len(drawn), (chart_type, dataset, recorded)
                assert all(text.endswith("%") for text in recorded), recorded
            else:
                expected = sorted(f"{rc['raw']:,.2f}" for rc in drawn)
                assert sorted(recorded) == expected, (chart_type, dataset, recorded, expected)
        finally:
            view.close()


def test_line_overlay_below_zero_stays_inside_the_plot_on_the_same_scale(app) -> None:
    totals = [14.0, 9.0, 15.0, 12.0]
    line = [-5.0, 3.0, -20.0, 4.0]
    view, root, canvas, image = _open("lineStackedColumn", _plain_series(totals), line=line)
    try:
        clicked = _clicked(root)
        geo = _geometry(root, "lineStackedColumn", *_size(canvas), labels=False)
        model = _model("lineStackedColumn", totals, line=line)
        rects = _rects(model, geo, len(totals))
        pad_left, pad_top, plot_w, plot_h = geo
        assert model["bottom"] == -20.0 and model["top"] == 20.0  # UX6.2: nice range of 15 and -20
        for rc in rects:
            assert _pixel(image, canvas, rc["x"] + rc["w"] / 2, rc["y"] + rc["h"] / 2) == SERIES
        step = plot_w / len(totals)
        for i, value in enumerate(line):
            x = pad_left + step * (i + 0.5)
            y = pad_top + plot_h * (model["top"] - value) / model["span"]
            assert pad_top <= y <= pad_top + plot_h
            assert _pixel(image, canvas, x, y) == LINE, (i, value, x, y)
        # the negative line point sits below zero, the positive column above it
        zero = pad_top + plot_h * model["top"] / model["span"]
        assert pad_top + plot_h * (model["top"] - line[2]) / model["span"] > zero
    finally:
        view.close()


def test_highlight_paints_from_the_zero_side_on_the_base_sign_only(app) -> None:
    highlight = [
        {"label": "North", "value": 5.0, "segments": [{"label": "Owned", "value": 5.0}, {"label": "Leased", "value": -2.0}]},
        {"label": "South", "value": 7.0, "segments": [{"label": "Owned", "value": 3.0}, {"label": "Leased", "value": 4.0}]},
        {"label": "East", "value": 0.0, "segments": []},
        {"label": "West", "value": -4.0, "segments": [{"label": "Owned", "value": -4.0}, {"label": "Leased", "value": 0.0}]},
    ]
    data = DATASETS["mixed"]
    for chart_type in ("stackedColumn", "stackedBar"):
        view, root, canvas, image = _open(chart_type, _series(data, formatted=False), highlight=highlight)
        try:
            geo = _geometry(root, chart_type, *_size(canvas), labels=False)
            model = _model(chart_type, data)
            n = len(data)
            # (category, value, expected fill): North Owned base +20, band 5 from zero; North Leased base -6, band 2
            checks = [
                (0, 2.5, pieColor(root, 0)), (0, 10.0, BLANK_FILL),
                (0, -1.0, pieColor(root, 1)), (0, -4.0, BLANK_FILL),
                (1, -6.0, BLANK_FILL), (1, -1.0, BLANK_FILL),  # South Owned: highlight +3 against base -12 draws none
                (1, 2.0, pieColor(root, 1)), (1, 6.0, BLANK_FILL),  # South Leased: band 4 of base +8
                (3, -2.0, pieColor(root, 0)), (3, -7.0, BLANK_FILL),  # West Owned: band 4 of base -9
            ]
            for cat, value, fill in checks:
                x, y = _point(model, geo, n, chart_type, cat, value)
                assert _pixel(image, canvas, x, y) == fill.lower(), (chart_type, cat, value, fill)
        finally:
            view.close()


def pieColor(root: QObject, index: int) -> str:
    return str(_invoke(root, "pieColor", index))


def test_narrow_card_with_bars_wider_than_their_slot_is_clicked_by_its_painted_pixels(app) -> None:
    data = DATASETS["mixed"] * 5  # 20 categories on a 120 px card: slots 3.7 px, bars 5 px
    labels = [f"C{i:02d}" for i in range(len(data))]
    width = 120
    view, root, canvas, _ = _open("stackedColumn", _series(data, formatted=False, labels=labels), width=width)
    try:
        clicked = _clicked(root)
        geo = _geometry(root, "stackedColumn", *_size(canvas), labels=False)
        model = _model("stackedColumn", data)
        rects = _rects(model, geo, len(data))
        step = geo[2] / len(data)
        assert max(rc["w"] for rc in rects) > step  # the bars run into the next slot
        for rc in rects:
            for x in (rc["x"] + rc["w"] / 2, rc["x"] + 0.5, rc["x"] + rc["w"] - 0.5):
                x, y = _local(canvas, x, rc["y"] + rc["h"] / 2)
                before = len(clicked)
                _click(view, canvas, x, y)
                assert clicked[before:] == _expected_click(rects, x, y, labels), (x, y)
    finally:
        view.close()
