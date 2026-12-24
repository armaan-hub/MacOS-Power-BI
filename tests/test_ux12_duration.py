"""UX12.3 / OI-102: Duration on a large table. Expected values: the in-memory path and plain Python."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from test_ux12_store_tables import large_first

from analytics_studio import file_import
from analytics_studio.controller import StudioController

WAITS = ["0.06:00:00", "1.12:00:00", "00:00:01", "abc", "12.00:00:00", "", "999.23:59:59",
         "23:59:59", "25:61:00", "3.00:00:00"]
# the cells a Duration column shows for WAITS, written out by hand (d.hh:mm:ss, no "0." day part; text that is no duration is blank)
CELLS = ["06:00:00", "1.12:00:00", "00:00:01", "", "12.00:00:00", "", "999.23:59:59", "23:59:59", "", "3.00:00:00"]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["ux12 duration"])


def seconds(text: str) -> float:
    days, _, clock = text.rpartition(":")[0].rpartition(":")[0].rpartition(".")
    head = text.split(":")
    day, _, hours = head[0].rpartition(".")
    return int(day or 0) * 86400 + int(hours) * 3600 + int(head[1]) * 60 + float(head[2])


def cells(app, controller, column: str) -> list[str]:
    app.processEvents()
    model = controller.dataModel
    at = [model.headerData(i, Qt.Orientation.Horizontal) for i in range(model.columnCount())]
    index = next(i for i, name in enumerate(at) if str(name).split("\n")[0] == column)
    return [model.data(model.index(row, index)) for row in range(len(WAITS))]


def large(app, work, values) -> StudioController:
    import test_ux12_store_tables as tables

    saved = tables.SALES
    tables.SALES = [["C1", "Web", value] for value in values] * 60
    try:
        return large_first(app, work)
    finally:
        tables.SALES = saved


def convert(app, controller, column: str) -> bool:
    ok = controller.setColumnType(column, "duration")
    deadline = time.monotonic() + 30
    while controller._large_import_job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return ok


def test_large_duration_matches_memory_and_python(app, tmp_path):
    values = [v for v in WAITS]
    path = tmp_path / "m.csv"
    path.write_text("Amount,Keep\n" + "".join(f'"{v}",1\n' for v in values), encoding="utf-8")
    memory = StudioController()
    memory._effective_app_data_dir = lambda: str(tmp_path / "memory")  # type: ignore[method-assign]
    assert memory._commit_import(path, file_import.parse_file(path))
    assert memory.setColumnType("Amount", "duration"), memory.statusMessage
    model_days = [r["Amount"] for r in memory._loaded_candidates[memory._active_source_id].rows]
    controller = large(app, tmp_path, values)
    assert convert(app, controller, "Amount"), controller.statusMessage
    shown = cells(app, controller, "Amount")
    query = memory._query_candidates[memory._active_source_id].rows
    from analytics_studio.power_query_values import duration_cell_text, is_cell_error

    want = [
        "" if r["Amount"] is None or is_cell_error(r["Amount"]) else duration_cell_text(r["Amount"]) for r in query
    ]
    assert shown == want, controller.statusMessage
    assert shown == CELLS, controller.statusMessage
    assert {"column": "Amount", "type": "duration"} in controller.columnTypes
    controller.create_measure("Days", "SUM(sales[Amount])")
    total = sum(float(v) for v in model_days if v is not None) * 60
    plain = sum(seconds(v) for v in values if v and v[0].isdigit() and v.split(":")[1].isdigit()
                and int(v.split(":")[1]) < 60) / 86400 * 60
    assert total == pytest.approx(plain)
    answer = controller._route_store_measure("Days", budget_s=30)
    assert float(answer.value) == pytest.approx(total), answer


@pytest.mark.parametrize("odd", ["-1.06:00:00", "00:00:00.0000001", "null"])
def test_a_form_the_store_cannot_hold_as_memory_does_is_refused_in_words(app, tmp_path, odd):
    controller = large(app, tmp_path, ["0.06:00:00", odd])
    convert(app, controller, "Amount")
    assert {"column": "Amount", "type": "duration"} not in controller.columnTypes
    assert controller.statusMessage


def test_large_duration_survives_save_and_reopen(app, tmp_path):
    controller = large(app, tmp_path, ["0.06:00:00", "1.12:00:00"])
    assert convert(app, controller, "Amount"), controller.statusMessage
    project = tmp_path / "p.npa"
    assert controller._save_to(project), controller.statusMessage
    controller._close_project_store()
    again = StudioController()
    again._effective_app_data_dir = lambda: str(tmp_path / "again")  # type: ignore[method-assign]
    assert again.open_project_path(project), again.statusMessage
    again.selectTable(again._table_catalog[0]["sourceId"])
    assert cells(app, again, "Amount")[:2] == ["06:00:00", "1.12:00:00"]
    assert {"column": "Amount", "type": "duration"} in again.columnTypes
