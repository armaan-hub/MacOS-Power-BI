"""UX6.2: Small multiples on every axis chart type; expected figures come from plain Python on the CSV rows, never from the app."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

ROWS = [("North", "P1", 10, 4), ("North", "P2", 5, 2), ("South", "P1", 7, 3), ("East", "P1", 3, 1),
        ("East", "P2", 4, 2), ("West", "P2", 8, 3), ("West", "P1", 1, 1), ("West", "P1", 2, 1)]
CSV = "Region,Product,Sales,Cost\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in ROWS)
SM_TYPES = ["stackedColumn", "stackedBar", "column100", "bar100", "area", "stackedArea", "area100", "ribbon"]
COMBOS = ["lineClusteredColumn", "lineStackedColumn"]


def _controller(tmp_path: Path) -> StudioController:
    app = QApplication.instance() or QApplication(["ux6 charts"])
    source = tmp_path / "sales.csv"
    source.write_text(CSV, encoding="utf-8")
    controller = StudioController(app, QSettings(str(tmp_path / "u.ini"), QSettings.Format.IniFormat))
    assert controller._commit_import(source, parse_file(source))
    return controller


def _sums(region: str, field: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in ROWS:
        if row[0] == region:
            out[row[1]] = out.get(row[1], 0.0) + row[field]
    return out


def _totals(series) -> dict[str, float]:
    return {row["label"]: float(sum(s["value"] for s in row["segments"]) if row.get("segments") else row["value"]) for row in series}


@pytest.mark.parametrize("v_type", SM_TYPES)
def test_axis_types_split_into_panels_with_the_sums_of_their_own_rows(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    controller.add_visual(v_type, "multiples", 40, 40, 360, 240)
    assert "Small multiples" in [w["name"] for w in controller.activeVisualWells]
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    controller.add_field_to_well("Small multiples", "Region")
    result = controller.visualPanels("multiples")
    assert [p["label"] for p in result["panels"]] == ["East", "North", "South", "West"] and result["more"] == 0
    for panel in result["panels"]:
        assert _totals(panel["series"]) == _sums(panel["label"], 2), (v_type, panel["label"])


@pytest.mark.parametrize("v_type", COMBOS)
def test_combo_panels_split_the_columns_and_the_line(tmp_path: Path, v_type: str) -> None:
    controller = _controller(tmp_path)
    controller.add_visual(v_type, "combo", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Column Y-axis", "Sales")
    controller.add_field_to_well("Line Y-axis", "Cost")
    controller.add_field_to_well("Small multiples", "Region")
    panels = controller.visualPanels("combo")["panels"]
    assert [p["label"] for p in panels] == ["East", "North", "South", "West"]
    for panel in panels:
        assert _totals(panel["series"]) == _sums(panel["label"], 2)
        assert _totals(panel["lineSeries"]) == _sums(panel["label"], 3)


def test_scatter_panels_hold_the_points_of_their_own_rows(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("scatter", "dots", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Sales")
    controller.add_field_to_well("Y-axis", "Cost")
    controller.add_field_to_well("Details", "Product")
    controller.add_field_to_well("Small multiples", "Region")
    panels = controller.visualPanels("dots")["panels"]
    assert [p["label"] for p in panels] == ["East", "North", "South", "West"]
    for panel in panels:
        want = {product: (_sums(panel["label"], 2)[product], _sums(panel["label"], 3)[product]) for product in _sums(panel["label"], 2)}
        assert {pt["label"]: (pt["x"], pt["y"]) for pt in panel["scatterPoints"]} == want


def test_a_chart_without_a_small_multiples_field_has_no_panels(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.add_visual("stackedColumn", "plain", 40, 40, 360, 240)
    controller.add_field_to_well("X-axis", "Product")
    controller.add_field_to_well("Y-axis", "Sales")
    assert controller.visualPanels("plain") == {"panels": [], "more": 0}
    assert _totals(controller.visualSeries("plain")) == {"P1": 23.0, "P2": 17.0}


# ---- the real app: the panels are drawn inside the card (dark and light PNGs outside the repo) ----

SHOT_DIR = Path("/Users/armaan/pbi_scratch/ux6_shots")


@pytest.mark.parametrize("v_type", ["stackedColumn", "area", "lineClusteredColumn", "scatter"])
def test_real_app_draws_a_grid_of_panels(v_type: str) -> None:
    from test_ux3_charts_stacked import studio as _studio_fixture  # noqa: F401
    import tempfile

    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from PySide6.QtQuickControls2 import QQuickStyle

    from analytics_studio.drive.palettes import apply_simulated_palette
    from tools import ui_charts
    from tools.ui_charts import CELL, ROOT, _find_card, _items, _settle

    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(["ux6 charts ui"])
    with tempfile.TemporaryDirectory(prefix="ux6_charts_") as tmp:
        tmp_path = Path(tmp)
        controller = _controller(tmp_path)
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
        title = f"UX62 sm {v_type}"
        controller.add_visual(v_type, title, 40, 40, 640, 400)
        _settle(app, 0.2)
        if v_type == "scatter":
            controller.add_field_to_well("X-axis", "Sales")
            controller.add_field_to_well("Y-axis", "Cost")
            controller.add_field_to_well("Details", "Product")
        elif v_type == "lineClusteredColumn":
            controller.add_field_to_well("X-axis", "Product")
            controller.add_field_to_well("Column Y-axis", "Sales")
            controller.add_field_to_well("Line Y-axis", "Cost")
        else:
            controller.add_field_to_well("X-axis", "Product")
            controller.add_field_to_well("Y-axis", "Sales")
        controller.add_field_to_well("Small multiples", "Region")
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            for palette in ("dark", "light"):
                apply_simulated_palette(app, palette)
                _settle(app, 0.9)
                card = _find_card(window, title)
                assert card is not None
                loaders = [i for i in _items(card) if str(i.objectName()).startswith("smallMultiplePanel_")]
                assert len(loaders) == 4
                items = [loader.property("item") for loader in loaders]
                assert all(item is not None for item in items)
                assert [item.property("title") for item in items] == ["East", "North", "South", "West"]
                assert all(item.property("chartType") == v_type for item in items)
                if v_type == "scatter":  # each panel got the points of its own rows
                    sizes = [len(item.property("scatterPoints").toVariant()) if hasattr(item.property("scatterPoints"), "toVariant")
                             else len(item.property("scatterPoints")) for item in items]
                    assert sizes == [2, 2, 1, 2]  # East P1 P2, North P1 P2, South P1, West P1 P2
                image = window.grabWindow()
                scale = image.width() / max(1, window.width())
                assert ui_charts._grab_item(card, image, scale).save(str(SHOT_DIR / f"ux6_2_sm_{v_type}_{palette}.png"))
        finally:
            apply_simulated_palette(app, "light")
            window.hide()
