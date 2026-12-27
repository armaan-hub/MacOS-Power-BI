"""UX24.A3 OI-508 / OI-509: ChartCard groups a scatter by the raw Legend value and writes a blank name as (Blank). L holds
'', the text "(Blank)" and "A", 10 rows each, small and large. Expected: plain Python."""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from test_ux19_a3_large import pair, sweep
from test_value1_scatter_ticks import QML_FILE, _call, _open

SHOTS = Path(os.environ.get("UX24_SHOTS") or "")
NAMES = ["", "(Blank)", "A"]
ROWS = [[NAMES[i % 3], f"p{i}", str(i), str(i * 2), "1"] for i in range(30)]


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    return pair(tmp_path_factory, ["L", "City", "Amount", "Qty", "One"], ROWS,
                convert=[("Amount", "whole_number"), ("Qty", "whole_number")])


def _legend(root):
    found = root.property("legendEntries")
    found = found.toVariant() if hasattr(found, "toVariant") else found
    return [(e["text"], e["colour"]) for e in found]


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_three_legend_values_are_three_series(table, size):
    app, c = table[0], table[size]
    sweep.reset(c)
    sweep.add(c, "scatter", [("Details", "City"), ("Legend", "L"), ("X-axis", "Amount"), ("Y-axis", "Qty")], title="v")
    points = sweep.settle(app, c, lambda x: x.visualScatterData("v", False))
    assert len(points) == 30
    view, root = _open(QML_FILE, "scatter", {"scatterPoints": points, "showLegend": True}, 640, 360)
    try:
        legend = _legend(root)
        assert [t for t, _ in legend] == ["(Blank)", "(Blank)", "A"]
        assert len({colour for _, colour in legend}) == 3
        placed = _call(root, "scatterLayout", points, 640, 360)["points"]
        counts = [sum(1 for p in placed if int(p["colorIndex"]) == i) for i in range(3)]
        assert counts == [10, 10, 10]
    finally:
        view.close()


def test_a_blank_point_name_and_a_blank_map_legend_read_blank():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(["a3 blank names"])
    points = [{"id": f"m{i}", "label": label, "group": group, "latitude": lat, "longitude": lon, "size": 1}
              for i, (label, group, lat, lon) in enumerate([("", "North", 10, 10), ("Cairo", "", 30, 31)])]
    view, root = _open(QML_FILE, "map", {"mapPoints": points, "showLegend": True}, 640, 360)
    try:
        assert [t for t, _ in _legend(root)] == ["(Blank)", "North"]
        drawn = root.property("lastMapLabels")
        drawn = drawn.toVariant() if hasattr(drawn, "toVariant") else drawn
        assert sorted(d["text"] for d in drawn) == ["(Blank)", "Cairo"]
    finally:
        view.close()
