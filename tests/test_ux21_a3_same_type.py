"""UX21.A3 OI-422: the type a column already has is no change on a large table, as in memory (through setColumnType)."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QMessageBox

from test_ux19_a3_large import sweep

HEADERS = ["b", "ts", "Amount", "Qty"]


@pytest.mark.parametrize("column,type_name,converted", [
    ("b", "text", False), ("Amount", "whole_number", False), ("b", "boolean", True), ("ts", "datetime", True)])
def test_the_current_type_again_is_no_change(tmp_path, column, type_name, converted):
    rows = [[("red", "Blue")[i % 2] if not converted else ("true", "False")[i % 2], f"2026-01-0{i % 3 + 1} 10:00:00", "1", "1"]
            for i in range(700)]
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, memory, store = sweep.build_controllers(tmp_path, rows)
    finally:
        sweep.HEADERS = saved
    try:
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            if converted:  # a real conversion on both sizes first
                for controller in (memory, store):
                    assert controller.setColumnType(column, type_name), controller.statusMessage
                    sweep.settle(app, controller, lambda c: c.statusMessage)
                    while controller._large_import_job is not None:
                        app.processEvents()
            said = f"{column} is already set to {type_name.replace('_', ' ')}"
            steps = len(store._project["data_sources"][0]["store"].get("derived", {}).get("steps", []))
            for controller in (memory, store):
                assert (controller.setColumnType(column, type_name), controller.statusMessage) == (True, said)
            assert store._large_import_job is None
            assert len(store._project["data_sources"][0]["store"].get("derived", {}).get("steps", [])) == steps
    finally:
        store._close_project_store()
