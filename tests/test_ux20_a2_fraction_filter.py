"""UX20.A2 OI-427: a comparison value may be a fraction on a whole-number column, in the pane and in the match.

Expected values are plain Python (Decimal) over the synthetic rows; a blank cell passes no comparison."""

from __future__ import annotations

import csv
import operator
import os
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from analytics_studio import file_import  # noqa: E402
from analytics_studio.controller import StudioController  # noqa: E402

BIG = 10**12  # 16 digits or more would make the column text
QTY = [-3, -2, -1, 0, 1, 2, 3, None, BIG, BIG + 1]
DATA = [["" if QTY[i % 10] is None else str(QTY[i % 10]), "xy"[(i // 10) % 2]] for i in range(700)]
COMPARE = {"equals": operator.eq, "not_equals": operator.ne, "greater_than": operator.gt,
           "greater_than_or_equal": operator.ge, "less_than": operator.lt, "less_than_or_equal": operator.le}
VALUES = ["1.5", "-1.5", "0.5", "2.0", "1000000000000000000.5"]


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app = QApplication.instance() or QApplication(["a2"])
    work = tmp_path_factory.mktemp("a2_fraction")
    path = work / "sales.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["q", "t"])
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
    for controller in (memory, store):
        controller.create_measure("Rows", "COUNTROWS(sales)")
    yield app, memory, store
    store._close_project_store()


def expected(clauses, logic):
    out = {}
    for q, t in DATA:
        if q == "":
            continue
        hits = [COMPARE[op](Decimal(q), Decimal(value)) for op, value in clauses]
        if all(hits) if logic == "and" else any(hits):
            out[t] = out.get(t, 0) + 1
    return out


def run(app, controller, level, clauses, logic):
    sweep.reset(controller)
    sweep.add(controller, "column", [("X-axis", "t"), ("Y-axis", "__dax_measure__:Rows")])
    table = controller._active_model_table_id()
    second = clauses[1] if len(clauses) > 1 else ("", "")
    args = (table, "q", clauses[0][0], clauses[0][1], second[0], second[1], logic)
    ok = controller.addPageFilterRule(*args) if level == "page" else controller.addVisualFilterRule("v", *args)
    assert ok, controller.statusMessage
    series = sweep.settle(app, controller, lambda c: c.visualSeries("v"))
    return {p["label"]: int(p["value"]) for p in series}


CASES = [([(op, value)], "and") for op in COMPARE for value in VALUES] + [
    ([("greater_than", "-1.5"), ("less_than", "1.5")], "and"),
    ([("less_than", "-1.5"), ("greater_than", "1.5")], "or"),
    ([("equals", "1.5"), ("equals", "2.0")], "or"),
    ([("greater_than", "0.5"), ("not_equals", "2.5")], "and"),
]


@pytest.mark.parametrize("level", ["visual", "page"])
def test_memory_matches_plain_python(pair, level):
    app, memory, _store = pair
    wrong = [(c, logic, got, expected(c, logic)) for c, logic in CASES
             if (got := run(app, memory, level, c, logic)) != expected(c, logic)]
    assert not wrong, f"{len(wrong)} of {len(CASES)} differ, first {wrong[0]}"


@pytest.mark.parametrize("level", ["visual", "page"])
def test_large_matches_plain_python(pair, level):
    app, _memory, store = pair
    wrong = [(c, logic, got, expected(c, logic), store.statusMessage) for c, logic in CASES
             if (got := run(app, store, level, c, logic)) != expected(c, logic)]
    assert not wrong, f"{len(wrong)} of {len(CASES)} differ, first {wrong[0]}"


@pytest.mark.parametrize("text", ["abc", "nan", "Infinity", "-inf"])
def test_no_number_is_still_refused(pair, text):
    _app, memory, store = pair
    for controller in (memory, store):
        sweep.reset(controller)
        assert not controller.addPageFilterRule(
            controller._active_model_table_id(), "q", "greater_than", text, "", "", "and")
        assert "is not a whole number" in controller.statusMessage
        assert controller._active_page()["filters"] == []
