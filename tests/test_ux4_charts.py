"""UX4.3: stacked charts with a category and several values, small multiples, a date axis on large tables.

Drives the real StudioController and the real ChartCard (offscreen) on the synthetic rows of tools/ui_charts.py.
Expected figures come from the CSV rows, never from the paint code.
"""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from tools import ui_charts
from tools.ui_charts import CELL, _list_property, _settle

from test_ux3_charts_stacked import _canvas_image, _chromatic, studio  # noqa: F401  (the studio fixture)

STACKED = ["stackedColumn", "stackedBar", "column100", "bar100"]
TWO_BY_CATEGORY_CSV = "Region,Sales,Cost\nA,10,4\nA,2,1\nB,5,2\nC,7,3\n"


def _controller(tmp_path: Path, csv_text: str) -> StudioController:
    app = QApplication.instance() or QApplication(["ux4 charts"])
    source = tmp_path / "sales.csv"
    source.write_text(csv_text, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


# ------------------------------------------------------------------ Part A: a category and two values

@pytest.mark.parametrize("v_type", STACKED)
def test_category_and_two_values_give_a_segment_per_value_per_category(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path, TWO_BY_CATEGORY_CSV)
    controller.add_visual(v_type, "two values", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    series = controller.visualSeries("two values")
    assert [row["label"] for row in series] == ["A", "B", "C"]
    assert [[(s["label"], s["value"]) for s in row["segments"]] for row in series] == [
        [("Sales", 12.0), ("Cost", 5.0)], [("Sales", 5.0), ("Cost", 2.0)], [("Sales", 7.0), ("Cost", 3.0)]]
    assert [row["value"] for row in series] == [17.0, 7.0, 10.0]


def test_clustered_column_with_category_and_two_values_is_not_changed(tmp_path: Path) -> None:
    controller = _controller(tmp_path, TWO_BY_CATEGORY_CSV)
    controller.add_visual("column", "clustered", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    series = controller.visualSeries("clustered")
    assert not any(row.get("segments") for row in series)


@pytest.mark.parametrize("v_type", STACKED)
def test_category_and_two_values_render_two_segments_per_bar_and_a_legend(studio, v_type) -> None:  # noqa: F811
    run, _ = studio
    run.clear()
    title = f"UX43 {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("X-axis", "Region")
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Y-axis", "Cost")
    run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.6)
    series = run.controller.visualSeries(title)
    assert len(series) == 4 and all(len(row["segments"]) == 2 for row in series)
    card, plot, image, scale = _canvas_image(run, title)
    entries = [dict(e) for e in _list_property(card, "legendEntries") if isinstance(e, dict)]
    assert [e["text"] for e in entries] == ["Sales", "Cost"], entries
    assert entries[0]["colour"] != entries[1]["colour"]
    import numpy as np
    from ui_contrast import image_channels

    rgb = image_channels(image)[:, :, [2, 1, 0]].astype(int)
    for entry in entries:  # pixel colour count: each value's colour is painted (once per bar, at least 4 bars)
        colour = np.array([int(entry["colour"][i:i + 2], 16) for i in (1, 3, 5)])
        close = (np.abs(rgb - colour).max(axis=2) <= 6)
        assert close.sum() > 200, (entry, int(close.sum()))
    mask = _chromatic(image)
    assert mask.mean() > 0.1
    run.clear()


# ------------------------------------------------------------------ NEW-8: two values, no category

@pytest.mark.parametrize("v_type", ["stackedColumn", "stackedBar"])
def test_two_values_no_category_has_a_legend_and_a_category_label(studio, v_type) -> None:  # noqa: F811
    run, charts = studio
    run.clear()
    title = f"UX43 nocat {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well("Y-axis", "Sales")
    run.controller.add_field_to_well("Y-axis", "Cost")
    run.controller.set_visual_property("show_legend", True)
    _settle(run.app, 0.6)
    card, plot, image, scale = _canvas_image(run, title)
    entries = [dict(e) for e in _list_property(card, "legendEntries") if isinstance(e, dict)]
    assert [e["text"] for e in entries] == ["Sales", "Cost"], entries
    series = run.controller.visualSeries(title)
    assert [row["label"] for row in series] == ["(Blank)"]  # the blank category, as Power BI (from docs, not measured)
    run.clear()
