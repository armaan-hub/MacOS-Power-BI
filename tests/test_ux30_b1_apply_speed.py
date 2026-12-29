"""UX30.B1 OI-728, OI-657: one step and Close & Apply do each piece of work once; the cells do not change.

Expected cells are plain Python on the source rows."""
from __future__ import annotations

import gc
from datetime import date, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from analytics_studio import controller as controller_module, file_import, local_table_dialogs
from analytics_studio.controller import StudioController

_APP = QApplication.instance() or QApplication([])
OPTIONS = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True}
# blanks in n and dt, ties and repeated rows
ROWS = [(f"g{i % 3}", "" if i % 11 == 3 else str(i % 17), "" if i % 13 == 5 else
         (date(2025, 1, 1) + timedelta(days=i % 40)).isoformat()) for i in range(200)]


def _write(path: Path, rows) -> None:
    path.write_text("t,n,dt\n" + "".join(",".join(row) + "\n" for row in rows))


def _controller(tmp_path: Path) -> StudioController:
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path / "data")
    return controller


@pytest.fixture
def appended(tmp_path: Path, monkeypatch):
    """Two CSV files and their Append, as the timing scripts of the rows build it."""
    for box in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, box, lambda *a, **k: None)
    controller = _controller(tmp_path)
    for name, rows in (("left", ROWS[:100]), ("right", ROWS[100:])):
        path = tmp_path / f"{name}.csv"
        _write(path, rows)
        assert controller._commit_import(path, file_import.parse_file(path, dict(OPTIONS))), controller.statusMessage

    def accept(dialog):
        dialog._accept_query()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(local_table_dialogs.AppendQueriesDialog, "exec", accept)
    assert controller.append_queries_dialog(), controller.statusMessage
    return controller, str(controller._active_source_id), tmp_path


def _apply(monkeypatch, controller, query_id, steps, before_apply=lambda: None) -> bool:
    def run(dialog):
        dialog.show()
        dialog.query_list.setCurrentRow(dialog._query_order.index(query_id))
        for step in steps:
            assert dialog._add_step(dict(step)), dialog.error_label.text()
            assert gc.isenabled()
        before_apply()
        dialog.apply_button.click()
        result = dialog.result()
        dialog.hide()
        return result

    monkeypatch.setattr(local_table_dialogs.TransformDataDialog, "exec", run)
    applied = controller.transform_data_dialog()
    assert gc.isenabled()
    return applied


def _cells(controller, query_id):
    table = controller._loaded_candidates[query_id]
    return table.headers, [[row[h] for h in table.headers] for row in table.rows]


TYPES = [{"op": "convert_type", "column": "n", "type": "whole_number"},
         {"op": "convert_type", "column": "dt", "type": "date"}]
TYPED = [(t, int(n) if n else None, date.fromisoformat(d) if d else None) for t, n, d in ROWS]


@pytest.mark.parametrize("step, headers, expected", [
    ({"op": "add_custom_column", "name": "C", "expression": "[n] * 2"}, ["t", "n", "dt", "C"],
     [[t, n, d, None if n is None else str(n * 2)] for t, n, d in TYPED]),
    ({"op": "add_custom_column", "name": "Year", "expression": "Date.Year([dt])", "output_type": "whole_number"},
     ["t", "n", "dt", "Year"],
     [[t, n, d, None if d is None else d.year] for t, n, d in TYPED]),
    ({"op": "unpivot_columns", "columns": ["n"], "attribute_name": "A", "value_name": "V"}, ["t", "dt", "A", "V"],
     [[t, d, "n", n] for t, n, d in TYPED if n is not None]),
])
def test_the_cells_after_apply_are_plain_python(appended, monkeypatch, step, headers, expected) -> None:
    controller, query_id, _ = appended
    assert _apply(monkeypatch, controller, query_id, [*TYPES, step]), controller.statusMessage
    assert _cells(controller, query_id) == (headers, expected)


def test_apply_parses_each_file_once_per_set_of_options(appended, monkeypatch) -> None:
    controller, query_id, _ = appended
    reads: list[tuple[str, str]] = []
    parse = controller_module.parse_file

    def counted(path, *args, **kwargs):
        reads.append((Path(path).name, repr(kwargs.get("options"))))
        return parse(path, *args, **kwargs)

    start = []

    def count_from_here():
        monkeypatch.setattr(controller_module, "parse_file", counted)
        start.append(True)

    assert _apply(monkeypatch, controller, query_id, TYPES, before_apply=count_from_here), controller.statusMessage
    assert start and len(reads) == len(set(reads)), reads


@pytest.mark.parametrize("name", ["left", "right"])
def test_a_file_changed_during_the_session_is_still_refused(appended, monkeypatch, name) -> None:
    controller, query_id, folder = appended
    before = _cells(controller, query_id)
    assert not _apply(monkeypatch, controller, query_id, TYPES,
                      before_apply=lambda: _write(folder / f"{name}.csv", [("z", "1", "2025-01-01")]))
    assert "changed during the Power Query session" in controller.statusMessage
    assert _cells(controller, query_id) == before


def test_a_file_changed_inside_apply_is_read_again(appended, monkeypatch) -> None:
    controller, query_id, folder = appended
    before = _cells(controller, query_id)
    normalise = StudioController._normalise_presented_imports

    def change_after(self, *args, **kwargs):
        out = normalise(self, *args, **kwargs)
        _write(folder / "left.csv", [("z", "1", "2025-01-01")])
        return out

    monkeypatch.setattr(StudioController, "_normalise_presented_imports", change_after)
    assert not _apply(monkeypatch, controller, query_id, TYPES)
    assert "changed during the Power Query session" in controller.statusMessage
    assert _cells(controller, query_id) == before
