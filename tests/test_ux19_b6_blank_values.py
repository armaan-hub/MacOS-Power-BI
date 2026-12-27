"""UX19.B6 OI-425: the Page filters value list of a large table names a blank number, date or yes/no cell as memory does.

Expected rows are plain Python over the synthetic rows."""

from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from analytics_studio import file_import  # noqa: E402
from analytics_studio.controller import StudioController  # noqa: E402

HEADERS = ["n", "d", "b", "t"]
DATA = [["" if i % 7 == 0 else str(i % 5), "" if i % 11 == 0 else f"2024-01-0{1 + i % 4}",
         "" if i % 13 == 0 else ("true", "false")[i % 2], "" if i % 9 == 0 else "xy"[i % 2]] for i in range(1, 701)]


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app = QApplication.instance() or QApplication(["b6"])
    work = tmp_path_factory.mktemp("b6_blank")
    path = work / "sales.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        writer.writerows(DATA)

    def fresh(name):
        controller = StudioController()
        (work / name).mkdir()
        controller._effective_app_data_dir = lambda: str(work / name)
        return controller

    class LargeDialog:
        def __init__(self, source, **_kwargs):
            self.candidate, self.selected_action = None, "load"
            self.large_request = {"path": str(Path(source).resolve()), "kind": "csv",
                                  "options": {"delimiter": ",", "has_header": True}, "limit_kind": "rows"}

        def exec(self):
            return 1

    memory, store = fresh("memory"), fresh("store")
    errors = []
    with patch.object(QMessageBox, "critical", lambda *args: errors.append(str(args[2]))):
        assert memory._commit_import(path, file_import.parse_file(path)), errors
    with patch.object(file_import, "MAX_DATA_ROWS", 500), \
            patch("analytics_studio.import_preview_dialog.FileImportPreviewDialog", new=LargeDialog), \
            patch.object(QMessageBox, "critical", lambda *args: errors.append(str(args[2]))):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
            assert store._import_file_path(path) is True, errors
            deadline = time.monotonic() + 60
            while store._large_import_job is not None:
                assert time.monotonic() < deadline
                app.processEvents()
                time.sleep(0.01)
    assert store._store_tables_loaded(), errors
    yield app, memory, store
    store._close_project_store()


def labels(items):
    return [item["label"] for item in items]


@pytest.mark.parametrize("column", HEADERS)
def test_the_list_and_the_search_are_those_of_memory(pair, column):
    _app, memory, store = pair
    ids = [(c, c._active_model_table_id()) for c in (memory, store)]
    want, got = [labels(c.pageFilterValues(t, column)) for c, t in ids]
    assert got == want
    for word in ("null", "empty"):
        want, got = [labels(c.searchPageFilterValues(t, column, word)) for c, t in ids]
        assert got == want, word


@pytest.mark.parametrize("column", HEADERS)
def test_picking_the_blank_entry_finds_the_blank_rows(pair, column):
    app, memory, store = pair
    at = HEADERS.index(column)
    want = sum(1 for row in DATA if row[at] == "")
    for controller in (memory, store):
        sweep.reset(controller)
        if not any(m["name"] == "Rows" for m in controller._project["model"].get("measures", [])):
            controller.create_measure("Rows", "COUNTROWS(sales)")
        sweep.add(controller, "column", [("X-axis", "t"), ("Y-axis", "__dax_measure__:Rows")])
        table = controller._active_model_table_id()
        value = next(i["value"] for i in controller.pageFilterValues(table, column)
                     if i["label"] in ("(Null)", "(Empty text)"))
        assert controller.addPageFilter(table, column, value), controller.statusMessage
        series = sweep.settle(app, controller, lambda c: c.visualSeries("v"))
        assert sum(point["value"] for point in series) == want, controller.statusMessage


# after Change type a blank number (or date) cell is null in memory: the large list must say so too
def convert(app, memory, store, column, type_name):
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes):
        assert memory.setColumnType(column, type_name), memory.statusMessage
        assert store.convertActiveStoreColumnType(column, type_name), store.statusMessage
        deadline = time.monotonic() + 60
        while store._large_import_job is not None or store._project_store.busy:
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.01)
        for _ in range(20):
            app.processEvents()
            time.sleep(0.01)


@pytest.mark.parametrize("column,type_name", [("n", "decimal_number"), ("d", "datetime"), pytest.param(
    "b", "text", marks=pytest.mark.xfail(strict=True, reason=(
        'OI-608: a large table keeps "" for a blank of a typed column changed to Text; memory now gives null')))])
def test_after_change_type_the_list_and_the_pick_are_those_of_memory(pair, column, type_name):
    app, memory, store = pair
    for controller in (memory, store):
        sweep.reset(controller)
    convert(app, memory, store, column, type_name)
    test_the_list_and_the_search_are_those_of_memory(pair, column)
    at = HEADERS.index(column)
    want = sum(1 for row in DATA if row[at] == "")
    for controller in (memory, store):
        sweep.reset(controller)
        if not any(m["name"] == "Rows" for m in controller._project["model"].get("measures", [])):
            controller.create_measure("Rows", "COUNTROWS(sales)")
        sweep.add(controller, "column", [("X-axis", "t"), ("Y-axis", "__dax_measure__:Rows")])
        table = controller._active_model_table_id()
        value = next(i["value"] for i in controller.pageFilterValues(table, column)
                     if i["label"] in ("(Null)", "(Empty text)"))
        assert controller.addPageFilter(table, column, value), controller.statusMessage
        series = sweep.settle(app, controller, lambda c: c.visualSeries("v"))
        assert sum(point["value"] for point in series) == want, (controller is store, controller.statusMessage)
