"""UX20.A4 OI-422: Change type to the type a column already has does nothing on a large table, as in memory, so a
True/False or date/time cell keeps the text the small table shows (memory's text is the reference).

Expected labels are the synthetic cells themselves.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

from PySide6.QtWidgets import QMessageBox  # noqa: E402

HEADERS = ["b", "ts", "Amount", "Qty"]
TIMES = [f"2026-01-0{day} 10:00:00" for day in (1, 2, 3)]


def _rows() -> list[list[str]]:
    return [[("true", "False")[i % 2], TIMES[i % 3], "1", "1"] for i in range(700)]


def _settle(app, store) -> None:
    deadline = time.monotonic() + 60
    while store._large_import_job is not None or store._project_store.busy:
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(0.01)
    for _ in range(20):
        app.processEvents()


@pytest.mark.parametrize("column,type_name,want", [("b", "boolean", ["False", "true"]), ("ts", "datetime", TIMES)])
def test_the_labels_after_a_type_change_are_those_of_memory(tmp_path, column, type_name, want):
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, memory, store = sweep.build_controllers(tmp_path, _rows())
    finally:
        sweep.HEADERS = saved
    try:
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            assert memory.setColumnType(column, type_name), memory.statusMessage
            assert store.convertActiveStoreColumnType(column, type_name), store.statusMessage
            _settle(app, store)
        for controller in (memory, store):
            table = controller._active_model_table_id()
            assert [i["label"] for i in controller.pageFilterValues(table, column)] == want, (controller is store, controller.statusMessage)
            sweep.reset(controller)
            sweep.add(controller, "column", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Legend", column)])
            series = sweep.settle(app, controller, sweep.getter("column"))
            assert sorted(s["label"] for s in series[0]["segments"]) == sorted(want), (controller is store, series)
            value = controller.pageFilterValues(table, column)[0]["value"]
            assert controller.addPageFilter(table, column, value), controller.statusMessage
            series = sweep.settle(app, controller, sweep.getter("column"))
            assert [s["label"] for s in series[0]["segments"]] == [want[0]], controller.statusMessage
    finally:
        store._close_project_store()


@pytest.mark.parametrize("column,type_name,first", [("b", "text", False), ("b", "boolean", True), ("ts", "datetime", True)])
def test_picking_the_current_type_again_answers_as_memory_does(tmp_path, column, type_name, first):
    """A text column set to Text, and a converted column set to its own type again: no change and memory's text."""
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        rows = _rows() if first else [[("red", "Blue")[i % 2], *row[1:]] for i, row in enumerate(_rows())]
        app, memory, store = sweep.build_controllers(tmp_path, rows)
    finally:
        sweep.HEADERS = saved
    try:
        source = str(store._active_store_candidate.source_id)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            if first:  # a real conversion on both sizes
                assert memory.setColumnType(column, type_name), memory.statusMessage
                assert store._run_store_step("convert_type", source, column, type_name=type_name), store.statusMessage
                _settle(app, store)
            want = (memory.setColumnType(column, type_name), memory.statusMessage)
            assert want == (True, f"{column} is already set to {type_name}")
            steps = len(store._project["data_sources"][0]["store"].get("derived", {}).get("steps", []))
            assert (store.convertActiveStoreColumnType(column, type_name), store.statusMessage) == want
            _settle(app, store)
            assert len(store._project["data_sources"][0]["store"].get("derived", {}).get("steps", [])) == steps
    finally:
        store._close_project_store()

def test_a_saved_pick_on_an_already_converted_large_column_still_filters(tmp_path):
    """A large project converted before this change holds rewritten cells and a pick made on them."""
    from analytics_studio.controller import StudioController

    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, _memory, store = sweep.build_controllers(tmp_path, _rows(), with_memory=False)
    finally:
        sweep.HEADERS = saved
    source = str(store._active_store_candidate.source_id)
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        assert store._run_store_step("convert_type", source, "b", type_name="boolean"), store.statusMessage
        _settle(app, store)
    table = store._active_model_table_id()
    value = next(i["value"] for i in store.pageFilterValues(table, "b") if i["label"] == "TRUE")
    assert store.addPageFilter(table, "b", value), store.statusMessage
    sweep.add(store, "column", [("X-axis", "Qty"), ("Y-axis", "Amount")])
    path = tmp_path / "p.npa"
    assert store._save_to(path), store.statusMessage
    store._close_project_store()
    again = StudioController()
    (tmp_path / "again").mkdir()
    again._effective_app_data_dir = lambda: str(tmp_path / "again")  # type: ignore[method-assign]
    try:
        assert again.open_project_path(path), again.statusMessage
        series = sweep.settle(app, again, sweep.getter("column"))
        assert [point["value"] for point in series] == [350.0], again.statusMessage
    finally:
        again._close_project_store()
