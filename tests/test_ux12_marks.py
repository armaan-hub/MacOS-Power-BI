"""UX12.1 (OI-166): ChartCard.lastMarkCount counts the data marks really painted, and counting changes no pixel."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QML = Path(__file__).resolve().parents[1] / "analytics_studio" / "qml"
CALL = re.compile(r"^\s*(if \(.*\) )?root\.note(Mark|Band|Dot|Line)\(")


def point(label: str, value: float) -> dict:
    return {"label": label, "value": value}


FLAT = [point("A", 4), point("B", 7), point("C", 2)]
SPLIT = [{"label": label, "value": 9, "segments": [point("x", 4), point("y", 5)]} for label in ("A", "B", "C")]
# ten chart types for the pixel comparison
TEN = [("column", FLAT), ("bar", FLAT), ("line", FLAT), ("area", FLAT), ("pie", FLAT), ("treemap", FLAT),
       ("funnel", FLAT), ("waterfall", FLAT), ("stackedColumn", SPLIT), ("ribbon", SPLIT)]


def paint(folder: Path, chart_type: str, series: list[dict]):
    """(lastMarkCount, image) of one ChartCard from `folder`."""
    from PySide6.QtCore import QUrl
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    view = QQuickView()
    view.setSource(QUrl.fromLocalFile(str(folder / "ChartCard.qml")))
    card = view.rootObject()
    assert card is not None, [e.toString() for e in view.errors()]
    view.resize(640, 400)
    card.setProperty("width", 640)
    card.setProperty("height", 400)
    card.setProperty("chartType", chart_type)
    card.setProperty("series", series)
    view.show()
    for _ in range(100):
        QTest.qWait(20)
        if int(card.property("paintCount")) > 0:
            break
    QTest.qWait(150)
    image = view.grabWindow()
    count = int(card.property("lastMarkCount"))
    view.close()
    view.deleteLater()
    return count, image


@pytest.mark.parametrize("chart_type,series,marks", [
    ("column", FLAT, 3),
    ("line", FLAT, 5),  # three points and two line pieces
    ("pie", FLAT, 3),
    ("ribbon", FLAT, 5),  # the S09 shape: one series is one segment per category (3 columns, 2 ribbons; OI-166)
    ("stackedArea", FLAT, 1),
    ("area100", FLAT, 1),
    ("column", [point("A", 0), point("B", 0)], 0),
])
def test_mark_counts(chart_type, series, marks):
    assert paint(QML, chart_type, series)[0] == marks


def test_counting_the_marks_changes_no_pixel(tmp_path):
    before = tmp_path / "qml"
    shutil.copytree(QML, before)
    source = before / "ChartCard.qml"
    lines = source.read_text(encoding="utf-8").split("\n")
    kept = [line for line in lines if not CALL.match(line) or "top[top.length - 1].x" in line]
    assert len(lines) - len(kept) > 20
    source.write_text("\n".join(kept), encoding="utf-8")
    for chart_type, series in TEN:
        count, image = paint(QML, chart_type, series)
        uncounted, plain = paint(before, chart_type, series)
        assert count > 0 and uncounted == 0, (chart_type, count, uncounted)
        assert image == plain, chart_type
