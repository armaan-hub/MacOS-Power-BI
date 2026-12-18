"""UX5.2: fixes found by tools/chart_sweep.py (docs/audits/ux5-chart-gaps.md). Power BI rules are from docs, not measured."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from test_ux3_charts_stacked import CELL, _find_card, _list_property, _settle, studio  # noqa: F401  (studio is the module fixture)
from tools import ui_charts


@pytest.mark.parametrize("v_type", ["stackedArea", "area100"])
def test_stacked_area_draws_a_value_axis_with_numbers(studio, v_type) -> None:
    """CG-004: a stacked area chart has a value axis with tick numbers (a 100% one ends at 100%); the sweep saw gridlines and no numbers.
    Power BI draws the value axis by default on every area chart (from docs, not measured)."""
    run, _ = studio
    run.clear()
    title = f"UX52 {v_type}"
    run.controller.add_visual(v_type, title, 40, 40, CELL[0], CELL[1])
    _settle(run.app, 0.2)
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "category"), "Region")
    run.controller.add_field_to_well(ui_charts.well_for(v_type, "value"), "Sales")
    _settle(run.app, 0.6)
    card = _find_card(run.window, title)
    ticks = [str(t) for t in _list_property(card, "valueTickTexts")]
    assert ticks, "no value-axis tick texts"
    if v_type == "area100":
        assert ticks[0] == "0%" and ticks[-1] == "100%", ticks
    run.clear()
