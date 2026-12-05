"""CLASH1: a measure cannot take a model column's name, and a calculated column cannot take its own table's measure name.

Invented data only. Checks the four controller sites (create, update, preview, calculated column), the default names
in the formula bar, and that a legacy project with a clash still opens, evaluates, takes an expression edit and saves.
"""

from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.formula_bar import FormulaBarController
from analytics_studio.measures import MeasureError, normalize_calculated_column, normalize_measure
from analytics_studio.project import load_project, save_project, validate_project
from tests.test_controller_store_remove_column import make_controller

STORE_ROWS = [[i, f"R{i % 3}", i * 10, i % 4] for i in range(1, 31)]  # 30 rows on a large (store) table

SALES_TEXT = "Category,Amount,Units,Month\nA,1250,3,Jan\nB,25.5,7,Feb\nA,12,2,Feb\n"
OTHER_TEXT = "Region,Points\nNorth,1\nSouth,4\n"
MEASURE_TEXT = "Measure,Z\nx,1\ny,2\n"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["clash1 tests"])


@pytest.fixture(autouse=True)
def _no_message_boxes():
    """Every QMessageBox static call is patched, so no dialog can block a test."""
    with (
        patch.object(QMessageBox, "critical", return_value=0),
        patch.object(QMessageBox, "warning", return_value=0),
        patch.object(QMessageBox, "information", return_value=0),
        patch.object(QMessageBox, "question", return_value=0),
    ):
        yield


def _import(controller: StudioController, tmp_path: Path, file_name: str, text: str) -> str:
    path = tmp_path / file_name
    path.write_text(text, encoding="utf-8")
    assert controller._commit_import(path, parse_file(path))
    return controller._active_source_id


def _controller(app: QApplication, tmp_path: Path) -> StudioController:
    controller = StudioController(app, QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    _import(controller, tmp_path, "sales.csv", SALES_TEXT)
    return controller


def _table_by_name(controller: StudioController, name: str) -> dict:
    return next(item for item in controller._project["model"]["tables"] if item["name"] == name)


def test_create_measure_refuses_a_column_name(app, tmp_path):
    controller = _controller(app, tmp_path)
    assert controller.create_measure("Units", "SUM(sales[Amount])") is False
    assert "already has a column" in controller.statusMessage
    assert "'Units'" in controller.statusMessage
    assert controller._project["model"].get("measures", []) == []


def test_create_measure_allows_a_different_name(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]["name"]
    assert controller.create_measure("Total Units", f"SUM('{table}'[Units])") is True


def test_update_measure_refuses_renaming_onto_a_column_and_allows_expression_edit(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]["name"]
    assert controller.create_measure("Total", f"SUM('{table}'[Amount])") is True
    assert controller.update_measure("Total", "Units", f"SUM('{table}'[Amount])") is False
    assert "already has a column" in controller.statusMessage
    assert controller.update_measure("Total", "Total", f"SUM('{table}'[Units])") is True


def test_preview_candidate_refuses_a_column_name(app, tmp_path):
    controller = _controller(app, tmp_path)
    with pytest.raises(MeasureError, match="already has a column"):
        controller._preview_candidate("Month", "SUM(sales[Amount])")
    measure, _, _ = controller._preview_candidate("Month Total", "SUM(sales[Amount])")
    assert measure["name"] == "Month Total"


def test_calculated_column_refuses_its_own_tables_measure_name(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]
    table_name = table["name"]
    assert controller.create_measure("Score", f"SUM('{table_name}'[Amount])") is True
    with pytest.raises(MeasureError, match="measure 'Score' belongs to that table"):
        controller._plan_calculated_column_change(
            table["id"], "save", "", normalize_calculated_column("Score", "[Amount] * 2")
        )


def test_calculated_column_in_another_table_with_a_measure_name_is_allowed(app, tmp_path):
    controller = _controller(app, tmp_path)
    sales = _table_by_name(controller, "sales")
    other_id = _import(controller, tmp_path, "other.csv", OTHER_TEXT)
    other = _table_by_name(controller, "other")
    assert controller.create_measure("Score", f"SUM('{other['name']}'[Points])") is True
    # Score is homed on the other table (the active one at creation), so sales may take the name
    assert controller._plan_calculated_column_change(
        sales["id"], "save", "", normalize_calculated_column("Score", "[Amount] * 2")
    ) is not None
    with pytest.raises(MeasureError, match="measure 'Score' belongs to that table"):
        controller._plan_calculated_column_change(
            other_id, "save", "", normalize_calculated_column("Score", "[Points] * 2")
        )


def test_case_only_rename_of_a_clashing_measure_is_allowed(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]["name"]
    controller._project["model"].setdefault("measures", []).append(
        normalize_measure("Units", f"SUM('{table}'[Amount])")
    )
    assert controller.update_measure("Units", "UNITS", f"SUM('{table}'[Amount])") is True
    assert controller._project["model"]["measures"][0]["name"] == "UNITS"


def test_legacy_project_with_a_clash_opens_evaluates_accepts_an_edit_and_saves(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]["name"]
    legacy = deepcopy(controller._project)
    legacy["model"].setdefault("measures", []).append(normalize_measure("Units", f"SUM('{table}'[Amount])"))
    validate_project(legacy)  # opening does not refuse the clash
    controller._project = legacy
    assert controller.update_measure("Units", "Units", f"SUM('{table}'[Amount]) + 0") is True
    path = tmp_path / "legacy.studio"
    save_project(path, controller._project)
    reloaded, _ = load_project(path)
    assert reloaded["model"]["measures"][0]["expression"].endswith("+ 0")


def test_load_disabled_table_column_is_not_a_clash(app, tmp_path):
    controller = _controller(app, tmp_path)
    controller._project["model"]["tables"].append({
        "id": "hidden_src", "name": "hidden", "source_id": "hidden_src", "column_types": {"Secret": "text"},
    })
    controller._table_catalog.append({"id": "hidden_src", "name": "hidden", "loaded": False, "loadEnabled": False})
    assert controller._measure_column_clash("Secret", None) is None
    controller._table_catalog[-1]["loadEnabled"] = True
    assert "already has a column" in controller._measure_column_clash("Secret", None)


def test_failed_table_uses_column_types_and_calculated_columns(app, tmp_path):
    controller = _controller(app, tmp_path)
    controller._project["model"]["tables"].append({
        "id": "failed_src", "name": "failed", "source_id": "failed_src", "column_types": {"Qty": "whole"},
        "calculated_columns": [{"name": "Margin", "expression": "[Qty] * 2"}],
    })
    controller._table_catalog.append({"id": "failed_src", "name": "failed", "loaded": False, "loadEnabled": True})
    assert "already has a column" in controller._measure_column_clash("Qty", None)
    assert "already has a column" in controller._measure_column_clash("Margin", None)
    assert controller._measure_column_clash("Other", None) is None


def test_default_measure_name_skips_column_names(app, tmp_path):
    controller = _controller(app, tmp_path)
    _import(controller, tmp_path, "measure.csv", MEASURE_TEXT)
    bar = FormulaBarController(controller)
    with patch.object(bar, "_open") as opened:
        assert bar.beginNewMeasure() is True
    assert opened.call_args.args[1] == "Measure 2 = "


def test_default_column_name_skips_its_tables_measure_names(app, tmp_path):
    controller = _controller(app, tmp_path)
    table = controller._project["model"]["tables"][0]["name"]
    assert controller.create_measure("Column", f"SUM('{table}'[Amount])") is True
    bar = FormulaBarController(controller)
    with patch.object(bar, "_open") as opened:
        assert bar.beginNewColumn() is True
    assert opened.call_args.args[1] == "Column 2 = "


def test_a_large_store_table_refuses_create_rename_and_preview_of_a_clashing_measure(app, tmp_path):
    controller, _sid = make_controller(tmp_path, rows=STORE_ROWS)
    try:
        table = controller._project["model"]["tables"][0]["name"]
        assert controller.create_measure("amount", f"SUM('{table}'[amount])") is False
        assert "already has a column" in controller.statusMessage
        assert controller.create_measure("Total Amount", f"SUM('{table}'[amount])") is True
        assert controller.update_measure("Total Amount", "qty", f"SUM('{table}'[amount])") is False
        assert "already has a column" in controller.statusMessage
        assert [item["name"] for item in controller._project["model"]["measures"]] == ["Total Amount"]
        with pytest.raises(MeasureError, match="already has a column"):
            controller._preview_candidate("region", f"SUM('{table}'[amount])")
        measure, _, _ = controller._preview_candidate("Total Qty", f"SUM('{table}'[qty])")
        assert measure["name"] == "Total Qty"
    finally:
        controller._close_project_store()
