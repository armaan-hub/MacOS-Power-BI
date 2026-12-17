"""UX3.4: canvas-drawn legends are readable (legendEntries), pie and donut draw one slice per value, the waterfall has
increase / decrease / total colours and axis labels, scatter markers are single circles and the Size well sets the radius.

Drives the real StudioController and the real ChartCard (offscreen) on the synthetic rows of tools/ui_charts.py.
Expected figures come from the controller and the CSV, never from the paint code.
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))  # ui_contrast, as tools/ui_screenshots.py does

from tools.ui_charts import (
    COMBOS, ROOT, _Run, _find_card, _grab_item, _items, _list_property, _settle, expected_facts, make_rows,
)


def _roles(kind: str, letter: str):
    return next(roles for combo, roles in COMBOS[kind] if combo == letter)


@pytest.fixture(scope="module")
def studio():
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux3 charts wells"])
    with tempfile.TemporaryDirectory(prefix="ux34_charts_") as tmp:
        tmp_path = Path(tmp)
        rows = make_rows()
        source = tmp_path / "synthetic-sales.csv"
        with source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        controller = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
        assert controller._commit_import(source, parse_file(source))
        engine = QQmlApplicationEngine(app)
        component = QQmlComponent(engine)
        component.loadUrl(QUrl.fromLocalFile(str(ROOT / "analytics_studio/qml/Main.qml")))
        assert not component.isError(), component.errors()
        window = component.createWithInitialProperties({"studioController": controller})
        assert window is not None
        window.resize(1600, 900)
        window.show()
        controller.setCurrentView("Report")
        _settle(app, 0.4)
        run = _Run(app, window, controller, tmp_path, expected_facts(rows), rows)
        controller.statusChanged.connect(run.status.append)
        charts = tmp_path / "charts"
        charts.mkdir()
        yield run, charts
        window.hide()


def _render(studio, key: str, v_type: str, combo: str, kind: str = "chart", legend_on: bool = False) -> dict:
    run, charts = studio
    run.render(key, v_type, kind, f"UX34 {key}", combo, _roles(kind, combo), charts, legend_on=legend_on)
    return run.renders[-1]


def _open(studio, v_type: str, title: str, fields: list[tuple[str, str]], legend: bool = True):
    """A live visual (kept on the page) with the given (well, field) pairs; returns its ChartCard."""
    run, _ = studio
    run.clear()
    run.controller.add_visual(v_type, title, 40, 40, 640, 400)
    _settle(run.app, 0.2)
    for well, field in fields:
        run.controller.add_field_to_well(well, field)
    if legend:
        run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.5)
    card = _find_card(run.window, title)
    assert card is not None
    return card


def _entries(card) -> list[dict]:
    return [dict(entry) for entry in _list_property(card, "legendEntries")]


def test_probe(studio):
    run, _ = studio
    card = _open(studio, "pie", "probe pie", [("Y-axis", "Sales"), ("Y-axis", "Cost")])
    print("PIE series", run.controller.visualSeries("probe pie"), _entries(card))
    card = _open(studio, "scatter", "probe sc", [("X-axis", "Sales"), ("Y-axis", "Cost"), ("Legend", "Region")])
    print("SCATTER", _entries(card))
    card = _open(studio, "waterfall", "probe wf", [("X-axis", "Region"), ("Y-axis", "Sales")])
    print("WF series", run.controller.visualSeries("probe wf"))
    assert 0
