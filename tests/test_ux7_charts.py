"""UX7.4: chart wells and commands missing on existing visuals (trend line on column / bar, combo secondary axis,
waterfall Breakdown, treemap Legend, drill on pie / donut / treemap, ribbon bands, scatter marker).

Expected figures are plain Python on the synthetic rows, never asked from the app. PNGs go to
/Users/armaan/pbi_scratch/ux7_shots/ux7_4_png (or UX7_SHOT_DIR), never into the repo.
"""

from __future__ import annotations

import os
import statistics
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt

import test_ux6_analytics as ux6
from analytics_studio.controller import StudioController

SHOTS = Path(os.environ.get("UX7_SHOT_DIR") or "/Users/armaan/pbi_scratch/ux7_shots/ux7_4_png")


class _Win(ux6._Window):
    def shot(self, name: str, palette: str = "light") -> Path:
        from analytics_studio.drive.palettes import apply_simulated_palette

        if palette == "light":
            self.app.setPalette(self.app.style().standardPalette())
        apply_simulated_palette(self.app, palette)
        self.settle(0.4)
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / f"ux7_4_{name}_{palette}.png"
        assert self.window.grabWindow().save(str(path))
        return path


def _restore_light() -> None:
    from analytics_studio.drive.palettes import apply_simulated_palette

    apply_simulated_palette(ux6._app(), "light")


# ---- Part A: trend line on column and bar ----------------------------------------------------------------------------
@pytest.mark.parametrize("v_type", ["column", "bar"])
def test_a_trend_line_on_column_and_bar_is_the_least_squares_line_over_the_category_index(tmp_path: Path, v_type: str) -> None:
    controller = ux6._controller(tmp_path)
    ux6._chart(controller, v_type, "Date")
    assert "trend" in [k["kind"] for k in controller.analyticsPane()["kinds"]]
    controller.addAnalyticsLine("trend")
    per_month: dict[str, float] = defaultdict(float)
    for when, _region, sales in ux6.ROWS:
        per_month[when[:7]] += sales
    series = controller.visualSeries("lines")
    ys = [row["value"] for row in series]
    assert sorted(ys) == sorted(per_month.values())
    fit = statistics.linear_regression(list(range(len(ys))), ys)  # the standard library, not the code under test
    trend = ux6._lines(controller)["trend"]
    assert trend["ok"] and (trend["x0"], trend["x1"]) == (0, len(ys) - 1)
    assert trend["slope"] == pytest.approx(fit.slope) and trend["intercept"] == pytest.approx(fit.intercept)
    assert trend["y1"] == pytest.approx(fit.slope * (len(ys) - 1) + fit.intercept)


@pytest.mark.parametrize("v_type", ["column", "bar"])
def test_ui_a_trend_line_is_drawn_on_the_real_column_and_bar_chart(tmp_path: Path, v_type: str) -> None:
    controller = ux6._controller(tmp_path)
    ux6._chart(controller, v_type, "Date")
    win = _Win(controller)
    try:
        win.click("visualTab_analytics")
        assert [k["kind"] for k in controller.analyticsPane()["kinds"]][-1] == "trend"
        win.click("analyticsKindCombo")
        win.key(Qt.Key.Key_Escape)
        for _ in range(6):
            win.key(Qt.Key.Key_Down)
        win.click("analyticsAddLine")
        assert [line["kind"] for line in controller.analyticsPane()["lines"]] == ["trend"]
        win.type_into("analyticsColor_0", "#CC0000")
        seg = win.drawn()[0]
        ys = [r["value"] for r in controller.visualSeries("lines")]
        slope = statistics.linear_regression(list(range(len(ys))), ys).slope
        assert seg["kind"] == "trend"
        if v_type == "column":
            assert seg["x2"] > seg["x1"] and (seg["y2"] < seg["y1"]) == (slope > 0)
        else:  # a bar chart: the category index runs down the plot, the value along it
            assert seg["y2"] > seg["y1"] and (seg["x2"] > seg["x1"]) == (slope > 0)
        mx, my = ux6._scene_xy(win, "lines", (seg["x1"] + seg["x2"]) / 2, (seg["y1"] + seg["y2"]) / 2)
        assert win.pixel_near(mx, my, "#CC0000")
        for palette in ("dark", "light"):
            win.shot(f"trend_{v_type}", palette)
    finally:
        win.close()
        _restore_light()
