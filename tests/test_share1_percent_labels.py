"""SHARE1: 100% share labels show at most two decimals, and fewer decimals where the label is too wide for its segment.

Invented data only. Offscreen QQuickView. lastDrawnValueLabels records each value label as drawn, so the tests read the
strings the chart really paints. Expected strings are written out here from the share rule: value / row total (or value /
sum of absolute values for a row with a negative number) times 100, rounded to two decimals, trailing zeros removed,
then "%". Each share takes the most decimals (2, then 1, then 0) that fit its segment. When even the 0-decimal text is
wider than the full segment plus 2 px (1 px overhang per side), no label is drawn: the Qt canvas ignores fillText maxWidth
(no squeeze, no clip), so a much wider label would spill onto the white background. lastShareSegments records each segment's text, measured width and full width.
Whole-number shares keep the label they had before (for example "50%"); a label no wider than its segment is drawn as before.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtCore import Q_ARG, Q_RETURN_ARG, QMetaObject, QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtWidgets import QApplication

QML_FILE = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml" / "ChartCard.qml"
CATS = ["North", "South", "East", "West"]
SEGS = ["Owned", "Leased"]


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["share1 percent labels tests"])


def _settle(view: QQuickView, root: QObject) -> None:
    for child in root.findChildren(QQuickItem):
        if child.objectName().startswith("chartCanvas_"):
            QMetaObject.invokeMethod(child, "requestPaint")
    deadline = time.time() + 1.0
    while time.time() < deadline:
        QGuiApplication.processEvents()
        time.sleep(0.01)
    view.grabWindow()


def _invoke(root: QObject, name: str, *args):
    qargs = [Q_ARG("QVariant", a) for a in args]
    res = QMetaObject.invokeMethod(root, name, Qt.ConnectionType.DirectConnection, Q_RETURN_ARG("QVariant"), *qargs)
    return res.toVariant() if hasattr(res, "toVariant") else res


def _drawn(root: QObject) -> list[str]:
    value = root.property("lastDrawnValueLabels")
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    return [str(x) for x in (value or [])]


def _segments(root: QObject) -> list[dict]:
    value = root.property("lastShareSegments")
    if hasattr(value, "toVariant"):
        value = value.toVariant()
    out = []
    for item in value or []:
        if hasattr(item, "toVariant"):
            item = item.toVariant()
        out.append({"text": str(item["text"]), "width": float(item["width"]), "full": float(item["full"])})
    return out


def _share_text(value: float) -> str:
    """Expected share label: two decimals at most, trailing zeros removed, then the percent sign."""
    return f"{round(value, 2):g}%"


def _paint(chart_type: str, series: list[dict], width: int = 640, height: int = 360):
    view = QQuickView(QUrl.fromLocalFile(str(QML_FILE)))
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.resize(width, height)
    root = view.rootObject()
    assert root is not None, [str(e.toString()) for e in view.errors()]
    props = {
        "width": float(width), "height": float(height), "chartType": chart_type, "showDataLabels": True,
        "showXAxis": True, "showYAxis": True, "showXTitle": False, "showYTitle": False, "showGridlines": False,
        "showLegend": False, "visualName": "Share1Chart", "filterOnCategory": True, "series": series,
    }
    for key, value in props.items():
        root.setProperty(key, value)
    view.show()
    _settle(view, root)
    return view, root


def _stacked(rows: list[list[float]], labels: list[str] = CATS) -> list[dict]:
    out = []
    for i, numbers in enumerate(rows):
        segments = [{"label": SEGS[j], "value": v} for j, v in enumerate(numbers)]
        out.append({"label": labels[i], "value": sum(numbers), "segments": segments})
    return out


def _expected_shares(rows: list[list[float]]) -> list[str]:
    out = []
    for numbers in rows:
        total = sum(numbers)
        out.extend(_share_text(100 * v / total) for v in numbers)
    return out


# ----------------------------------------------------------------- the label function

def test_share_label_keeps_two_decimals_and_drops_trailing_zeros(app: QApplication) -> None:
    view, root = _paint("column100", _stacked([[1, 1]]))
    cases = {
        76.92307692307692: "76.92%",
        23.076923076923077: "23.08%",
        33.333333333: "33.33%",
        40: "40%",
        100: "100%",
        0: "0%",
        -0.001: "0%",
        -25: "-25%",
        -23.076923076923077: "-23.08%",
        2.5: "2.5%",
    }
    for value, text in cases.items():
        assert str(_invoke(root, "shareLabel", value)) == text, value
    view.close()


# ----------------------------------------------------------------- the drawn share labels

def test_column100_shares_are_drawn_with_two_decimals(app: QApplication) -> None:
    rows = [[10, 3], [5, 15]]
    view, root = _paint("column100", _stacked(rows))
    assert sorted(_drawn(root)) == sorted(_expected_shares(rows))
    assert "76.92%" in _drawn(root) and "23.08%" in _drawn(root)
    view.close()


def test_bar100_shares_are_drawn_with_two_decimals(app: QApplication) -> None:
    rows = [[10, 3], [5, 15]]
    view, root = _paint("bar100", _stacked(rows))
    assert sorted(_drawn(root)) == sorted(_expected_shares(rows))
    view.close()


def test_area100_shares_are_drawn_with_two_decimals(app: QApplication) -> None:
    rows = [[10, 3], [5, 15]]
    view, root = _paint("area100", _stacked(rows))
    assert sorted(_drawn(root)) == sorted(_expected_shares(rows))
    view.close()


def test_negative_100_percent_shares_keep_their_sign_and_two_decimals(app: QApplication) -> None:
    rows = [[20, -6], [-12, 8], [10, 5], [-9, -3]]
    view, root = _paint("column100", _stacked(rows))
    expected = []
    for numbers in rows:
        absolute = sum(abs(v) for v in numbers)
        expected.extend(_share_text(100 * v / absolute) for v in numbers)
    assert "-23.08%" in expected
    assert sorted(_drawn(root)) == sorted(expected)
    view.close()


def test_whole_number_shares_keep_their_label(app: QApplication) -> None:
    rows = [[50, 50], [25, 75]]
    view, root = _paint("column100", _stacked(rows))
    assert sorted(_drawn(root)) == sorted(["50%", "50%", "25%", "75%"])
    view.close()


SIX_ROWS = [[5 + (i * 4) % 6, 5 + (i * 5) % 7] for i in range(6)]
SIX_CATS = ["C00", "C01", "C02", "C03", "C04", "C05"]


def test_column100_300x200_six_categories_draws_all_12_labels_at_zero_decimals(app: QApplication) -> None:
    # 875e91c drew 12 labels here. At this width two and one decimal are too wide, so each share is whole.
    view, root = _paint("column100", _stacked(SIX_ROWS, SIX_CATS), width=300, height=200)
    assert _drawn(root) == ["50%", "50%", "47%", "53%", "47%", "53%", "45%", "55%", "45%", "55%", "44%", "56%"]
    view.close()


def test_column100_300x200_twelve_categories_draws_no_label_wider_than_its_bar(app: QApplication) -> None:
    # Narrow column chart: 12 bars of 10.55 px; every 0-decimal label is 20 px wide, so no label is drawn (none spills).
    rows = [[5 + (i * 4) % 6, 5 + (i * 5) % 7] for i in range(12)]
    cats = [f"C{i:02d}" for i in range(12)]
    view, root = _paint("column100", _stacked(rows, cats), width=300, height=200)
    assert _drawn(root) == []
    segments = _segments(root)
    assert len(segments) == 24
    assert all(abs(seg["full"] - 10.546666666666667) < 1e-9 and seg["width"] == 20 for seg in segments)
    view.close()


@pytest.mark.parametrize("width,height,rows,cats", [
    (300, 200, SIX_ROWS, SIX_CATS),
    (420, 200, SIX_ROWS, SIX_CATS),
    (480, 200, SIX_ROWS, SIX_CATS),
    (300, 200, [[50, 50], [25, 75], [40, 60], [10, 90], [30, 70], [20, 80]], SIX_CATS),
])
def test_drawn_share_labels_are_exactly_those_no_wider_than_their_segment(
        app: QApplication, width: int, height: int, rows: list, cats: list) -> None:
    view, root = _paint("column100", _stacked(rows, cats), width=width, height=height)
    segments = _segments(root)
    # The drawn text may have more decimals than the recorded 0-decimal text, so the check is on the count.
    assert len(_drawn(root)) == sum(1 for seg in segments if seg["width"] <= seg["full"] + 2)
    view.close()


def test_column100_420x300_ten_categories_draws_all_20_labels(app: QApplication) -> None:
    # 875e91c drew 20 labels here. Each bar is 19.38 px and each 0-decimal label is 20 px: 0.6 px wider than the bar,
    # within the 2 px allowance (1 px per side), so all 20 are drawn at zero decimals.
    rows = [[5 + (i * 4) % 6, 5 + (i * 5) % 7] for i in range(10)]
    cats = [f"C{i:02d}" for i in range(10)]
    view, root = _paint("column100", _stacked(rows, cats), width=420, height=300)
    drawn = _drawn(root)
    assert len(drawn) == 20
    assert all(text.endswith("%") and "." not in text for text in drawn)
    segments = _segments(root)
    assert len(segments) == 20
    assert all(seg["full"] < seg["width"] <= seg["full"] + 2 for seg in segments)
    view.close()


def test_column100_420x200_uses_one_decimal_where_two_do_not_fit(app: QApplication) -> None:
    # At 420 px the two-decimal label is too wide for a column, the one-decimal label fits; whole shares stay whole.
    view, root = _paint("column100", _stacked(SIX_ROWS, SIX_CATS), width=420, height=200)
    assert _drawn(root) == ["50%", "50%", "47.4%", "52.6%", "46.7%", "53.3%", "45.5%", "54.5%", "45%", "55%", "43.8%", "56.3%"]
    view.close()


def test_column100_480x200_uses_two_decimals_where_they_fit(app: QApplication) -> None:
    view, root = _paint("column100", _stacked(SIX_ROWS, SIX_CATS), width=480, height=200)
    assert _drawn(root)[:4] == ["50%", "50%", "47.37%", "52.63%"]
    view.close()


def test_a_horizontal_share_too_wide_at_two_decimals_uses_one(app: QApplication) -> None:
    # At 180 px the 33.33% bar label is wider than its bar at two decimals, so it reads 33.3%; the 66.67% bar fits.
    view, root = _paint("bar100", _stacked([[1, 2]]), width=180, height=200)
    assert _drawn(root) == ["33.3%", "66.67%"]
    view.close()


def test_a_narrow_horizontal_bar_chart_draws_every_label(app: QApplication) -> None:
    # 875e91c drew 16 labels at 180x200 with eight categories; none is dropped now.
    cats = [f"C{i:02d}" for i in range(8)]
    rows = [[5 + (i * 4) % 6, 5 + (i * 5) % 7] for i in range(8)]
    view, root = _paint("bar100", _stacked(rows, cats), width=180, height=200)
    assert len(_drawn(root)) == 16
    view.close()


def test_thirty_narrow_columns_draw_no_label_wider_than_its_bar(app: QApplication) -> None:
    # 875e91c drew 60 labels here (a 300 px chart with 30 columns). Each bar is 5 px and each label is 20 px, so none is drawn.
    rows = [[10, 3] for _ in range(30)]
    labels = [f"C{i:02d}" for i in range(30)]
    view, root = _paint("column100", _stacked(rows, labels), width=300, height=300)
    assert _drawn(root) == []
    segments = _segments(root)
    assert len(segments) == 60
    assert {seg["text"] for seg in segments} == {"77%", "23%"}
    assert all(seg["full"] == 5 and seg["width"] == 20 for seg in segments)
    view.close()


def test_whole_number_shares_in_a_narrow_column_keep_their_labels(app: QApplication) -> None:
    # Whole shares: the label text is the same as before (no decimals). 875e91c drew 11 labels here.
    rows = [[50, 50], [25, 75], [40, 60], [10, 90], [30, 70], [20, 80]]
    view, root = _paint("column100", _stacked(rows, SIX_CATS), width=300, height=200)
    assert _drawn(root) == ["50%", "50%", "25%", "75%", "40%", "60%", "90%", "30%", "70%", "20%", "80%"]
    view.close()


def test_share_text_is_built_from_the_rounded_number(app: QApplication) -> None:
    # QML ignores the options of toLocaleString, so the text comes from the rounded number itself.
    view, root = _paint("column100", _stacked([[1, 1]]))
    cases = [
        (76.92307692307692, 1, "76.9%"),
        (76.92307692307692, 0, "77%"),
        (0.5, 0, "1%"),
        (-23.076923076923077, 0, "-23%"),
        (-0.2, 0, "0%"),
        (-0.001, 1, "0%"),
    ]
    for value, decimals, text in cases:
        assert str(_invoke(root, "shareLabelAt", value, decimals)) == text, (value, decimals)
    view.close()
