"""UX29.A1 OI-450: a real hover on a scatter point shows the Default popup. Expected values: plain Python on the rows."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtQml import QQmlExpression, qmlContext

import test_ux8_tooltip_pages as ux85
from test_ux19_a3_large import pair, sweep
from test_ux9_charts import _popup_text, _shot

SHOTS = os.environ.get("UX29_PNG_DIR")


def _points(win) -> list[tuple[str, QPoint]]:
    """(point id, window position) of each marker, from the chart's own layout rule."""
    card = win.find("chartCard_dots")
    chart = next(i for i in ux85._items(card) if i.objectName() == "chartCanvas_dots")
    expression = QQmlExpression(qmlContext(card), card, f"JSON.stringify(scatterLayout(scatterPoints, {chart.width()}, {chart.height()}).points)")
    found = []
    for point in json.loads(expression.evaluate()[0]):
        scene = chart.mapToScene(QPointF(point["x"], point["y"]))
        found.append((point["id"], QPoint(round(scene.x()), round(scene.y()))))
    return found


@pytest.mark.parametrize("legend", [False, True], ids=["details", "details-and-legend"])
def test_hovering_a_scatter_point_reads_its_fields(tmp_path: Path, legend: bool) -> None:
    controller = ux85._controller(tmp_path)
    controller.add_visual("scatter", "dots", 20, 20, 640, 420)
    wells = [("X-axis", "Sales"), ("Y-axis", "Units"), ("Details", "Region")] + ([("Legend", "Product")] if legend else [("Size", "Sales")])
    for well, field in wells:
        controller.add_field_to_well(well, field)
    win = ux85._Win(controller)
    try:
        controller.selectVisual("")
        win.settle(0.5)
        points = _points(win)
        assert len(points) == len({(r[0], r[1] if legend else "") for r in ux85.ROWS})
        seen = 0
        for point_id, position in points:
            region, group = point_id.split("|")[:2]
            rows = [r for r in ux85.ROWS if r[0] == region and (not legend or r[1] == group)]
            sales, units = sum(r[3] for r in rows), sum(r[2] for r in rows)
            expected = [f"Region: {region}"] + ([f"Product: {group}"] if legend else []) + [f"Sales: {sales:,}", f"Units: {units:,}"] \
                + ([] if legend else [f"Sales: {sales:,}"])
            if sum(abs(position.x() - p.x()) + abs(position.y() - p.y()) < 14 for _, p in points) > 1:
                continue  # two markers on top of each other: the nearer one answers
            win.hover(position)
            assert _popup_text(win) == "\n".join(expected)
            seen += 1
        assert seen >= 3
        if SHOTS:
            import test_ux9_charts
            test_ux9_charts.PNG_DIR = Path(SHOTS)
            _shot(win, f"A1_OI-450_{'legend' if legend else 'size'}")
    finally:
        win.close()


@pytest.mark.parametrize("legend", [False, True], ids=["details", "details-and-legend"])
def test_a_large_table_scatter_point_reads_the_plain_sums(tmp_path_factory, legend: bool) -> None:
    # Amount and Qty: the measures the pair builder makes need them
    both = pair(tmp_path_factory, ["Region", "Product", "Units", "Sales", "Amount", "Qty"],
                [[str(v) for v in row] + ["1", "1"] for row in ux85.ROWS])
    controller = both[2]
    sweep.reset(controller)
    wells = [("X-axis", "Sales"), ("Y-axis", "Units"), ("Details", "Region")] + ([("Legend", "Product")] if legend else [])
    sweep.add(controller, "scatter", wells)
    points = sweep.settle(both[0], controller, lambda c: c.visualScatterData("v"))
    assert len(points) == len({(r[0], r[1] if legend else "") for r in ux85.ROWS})
    for point in points:
        region, group = point["id"].split("|")[:2]
        rows = [r for r in ux85.ROWS if r[0] == region and (not legend or r[1] == group)]
        expected = [("Region", region)] + ([("Product", group)] if legend else []) \
            + [("Sales", f"{sum(r[3] for r in rows):,}"), ("Units", f"{sum(r[2] for r in rows):,}")]
        content = controller.defaultTooltipContent("v", point["id"])
        assert content["ok"]
        assert [(row["name"], row["value"]) for row in content["rows"]] == expected
