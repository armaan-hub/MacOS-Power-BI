"""SHARE1: 100% share labels show at most two decimals and are drawn only when they fit their segment.

Invented data only. Offscreen QQuickView. lastDrawnValueLabels records each value label as drawn, so the tests read the
strings the chart really paints. Expected strings are written out here from the share rule: value / row total (or value /
sum of absolute values for a row with a negative number) times 100, rounded to two decimals, trailing zeros removed,
then "%". Whole-number shares keep the label they had before (for example "50%").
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


def test_a_share_that_does_not_fit_its_column_is_not_drawn(app: QApplication) -> None:
    # Thirty narrow columns: the label is wider than each column, so it is not squeezed in; it is not drawn.
    rows = [[10, 3] for _ in range(30)]
    labels = [f"C{i:02d}" for i in range(30)]
    view, root = _paint("column100", _stacked(rows, labels), width=300, height=300)
    assert _drawn(root) == []
    view.close()


def test_a_horizontal_share_wider_than_its_bar_is_not_drawn(app: QApplication) -> None:
    # At 180 px the 33.33% bar is 26 px or more but its label is wider than the bar, so it is not drawn.
    # The 66.67% bar fits and is drawn.
    view, root = _paint("bar100", _stacked([[1, 2]]), width=180, height=200)
    assert _drawn(root) == ["66.67%"]
    view.close()
