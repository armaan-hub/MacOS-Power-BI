"""UX25.B1: a NEW csv / Excel import carries ``power_bi_typed``: a cleaning step reads the cells of a typed column as
values. Expected values are plain Python on the synthetic rows, or the saved Power BI answers
tests/pq_change_type_answers.json c0603."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook
from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import transformations as T
from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.query_engine import append_candidates, merge_candidates
from ux25_b1_options import new_import_options
from test_controller_store_remove_column import wait_for_job
from test_ux24_b6_replace_dialog import replace as dialog_replace

FIXTURES = Path(__file__).parent / "fixtures"
CSV = ("id,flag,at,d,n,x,t\n1,true,2026-01-05 08:30:00,2026-01-05,5,1.50,13:05:00\n2,false,2026-12-31 00:00:00,"
       "2026-12-31,8,2.25,09:00:00\n3,,,,,,\n4,true,2026-01-07 13:45:30,2026-01-07,5,1.50,13:05:00\n")
OLD = {"power_bi_cells": True, "power_bi_merge": True, "power_bi_dates": True}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(["b1"])


def make(tmp_path, options=None, text=CSV):
    path = tmp_path / "t.csv"
    path.write_text(text)
    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    options = new_import_options() if options is None else options
    assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    return controller


def rows_of(controller, name):
    return [row[name] for row in controller._loaded_candidates[controller._active_source_id].rows]


def editor(controller, monkeypatch, drive):
    failure = []

    def run(dialog):
        try:
            drive(dialog)
        except BaseException as exc:  # noqa: BLE001 - raised again outside the editor
            failure.append(exc)
        return dialog.result()

    monkeypatch.setattr(TransformDataDialog, "exec", run)
    controller.transform_data_dialog()
    if failure:
        raise failure[0]


def test_a_new_import_has_the_option(app) -> None:
    for suffix in (".csv", ".xlsx"):
        assert new_import_options(suffix)["power_bi_typed"] is True


@pytest.mark.parametrize("column,target,expected", [
    ("flag", "whole_number", [1, 0, None, 1]),
    ("flag", "decimal_number", [Decimal(1), Decimal(0), None, Decimal(1)]),
    ("at", "date", [date(2026, 1, 5), date(2026, 12, 31), None, date(2026, 1, 7)]),
])
def test_report_view_change_type_on_a_new_import(app, tmp_path, column, target, expected) -> None:
    controller = make(tmp_path)
    assert controller.setColumnType(column, target), controller.statusMessage
    assert rows_of(controller, column) == expected


def test_an_edited_advanced_step_without_a_mark_reads_the_cells(app, tmp_path) -> None:
    candidate = parse_file(_csv(tmp_path), new_import_options())
    out = T.apply_transformations(candidate, [{"op": "transform_column_types", "columns": [["flag", "whole_number"]]}])
    assert [r["flag"] for r in out.rows] == [1, 0, None, 1]


def _csv(tmp_path, text=CSV):
    path = tmp_path / "s.csv"
    path.write_text(text)
    return path


def test_a_step_marked_power_bi_reads_an_old_import(tmp_path) -> None:
    candidate = parse_file(_csv(tmp_path), OLD)
    step = {"op": "convert_type", "column": "flag", "type": "whole_number", "cells": "power_bi"}
    assert T.validate_steps([step]) == [step]
    assert [r["flag"] for r in T.apply_transformations(candidate, [step]).rows] == [1, 0, None, 1]
    plain = {k: v for k, v in step.items() if k != "cells"}
    old = T.apply_transformations(candidate, [plain]).rows
    assert [r["flag"] for r in old] != [1, 0, None, 1]  # without the mark an old table behaves as before


@pytest.mark.parametrize("step,column,expected", [
    ({"op": "remove_duplicates", "columns": ["x"]}, "x", [Decimal("1.50"), Decimal("2.25"), None]),
    ({"op": "fill_down", "columns": ["n"]}, "n", [5, 8, 8, 5]),
    ({"op": "sort_rows", "column": "n", "direction": "desc"}, "n", [8, 5, 5, None]),
    ({"op": "filter_rows", "column": "flag", "operator": "equals", "value": "TRUE"}, "flag", [True, True]),
    ({"op": "filter_rows", "column": "x", "operator": "equals", "value": "1.50"}, "id", [1, 4]),
    ({"op": "filter_rows", "column": "at", "operator": "equals", "value": "2026-01-05 08:30:00"}, "id", [1]),
    ({"op": "filter_rows_advanced", "clauses": [
        {"column": "at", "operator": "not_equals", "value": "2026-01-05 08:30:00", "join": "and"}]}, "id", [2, 3, 4]),
    ({"op": "filter_rows", "column": "flag", "operator": "contains", "value": "true"}, "id", [1, 4]),
])
def test_value_steps_read_the_cells(tmp_path, step, column, expected) -> None:
    candidate = parse_file(_csv(tmp_path), new_import_options())
    got = [r[column] for r in T.apply_transformations(candidate, [step]).rows]
    if column == "id":
        got = [int(v) for v in got]
    assert got == expected


def test_a_text_message_quotes_a_value_as_before(tmp_path) -> None:
    candidate = parse_file(_csv(tmp_path), new_import_options())
    for column, shown in (("flag", "true"), ("at", "2026-01-05 08:30:00"), ("n", "5")):
        plain = T.apply_transformations(candidate, [{"op": "uppercase_text", "column": column}]).rows[0][column]
        read = T.apply_transformations(candidate, [
            {"op": "sort_rows", "column": column, "direction": "asc"},
            {"op": "uppercase_text", "column": column}]).rows
        messages = {str(r[column]) for r in read if r[column] is not None}
        assert any(str(plain) == m for m in messages), (str(plain), messages, shown)


def test_replace_through_the_dialog_on_a_new_import(app, tmp_path, monkeypatch) -> None:
    controller = make(tmp_path)

    def drive(dialog):
        assert dialog_replace(dialog, "n", "5", "50") == ""
        assert dialog_replace(dialog, "x", "1.5", "4.5") == ""
        assert dialog_replace(dialog, "flag", "true", "false") == ""
        assert dialog_replace(dialog, "d", "null", "2026-02-01") == ""
        dialog.apply_button.click()

    editor(controller, monkeypatch, drive)
    # UX26.B2 OI-681: the cells the step does not replace show their values; a replaced cell is the step's own replacement
    assert rows_of(controller, "n") == ["50", 8, None, "50"]
    assert rows_of(controller, "x") == ["4.5", Decimal("2.25"), None, "4.5"]
    assert rows_of(controller, "flag") == ["false", False, None, "false"]
    assert rows_of(controller, "d") == [date(2026, 1, 5), date(2026, 12, 31), "2026-02-01", date(2026, 1, 7)]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_open_and_apply_without_a_change_changes_nothing(app, tmp_path, monkeypatch, kind) -> None:
    if kind == "csv":
        controller = make(tmp_path)
    else:
        book = Workbook()
        book.active.title = "S"
        for row in (["id", "flag", "at", "n", "m"], [1, True, datetime(2026, 1, 5, 8, 30), 5, "a"],
                    [2, False, datetime(2026, 1, 6), None, 2], [3, None, None, 7, True]):
            book.active.append(row)
        path = tmp_path / "t.xlsx"
        book.save(path)
        controller = StudioController()
        controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
        options = {**new_import_options(".xlsx"), "sheet_name": "S"}
        assert controller._commit_import(path, parse_file(path, options)), controller.statusMessage
    source = controller._project["data_sources"][0]
    before = [dict(r) for r in controller._loaded_candidates[controller._active_source_id].rows]
    steps = list(source.get("transform_steps", []))
    shown = []

    def look(dialog):
        shown.extend(step["op"] for step in dialog._steps)
        dialog.apply_button.click()

    editor(controller, monkeypatch, look)
    assert shown and shown[-1] == "transform_column_types"  # the import's own steps are still shown
    assert source.get("transform_steps", []) == steps
    after = controller._loaded_candidates[controller._active_source_id].rows
    assert [dict(r) for r in after] == before
    assert [[type(v) for v in r.values()] for r in after] == [[type(v) for v in r.values()] for r in before]


@pytest.mark.xfail(strict=True, reason=(
    "UX25.B1 leftover: append / merge (and reference) results do not carry power_bi_typed; the editor builds their "
    "inputs with options={} (local_table_dialogs._query_input), so carrying it in query_engine alone breaks Close & "
    "Apply of an append query (tests/test_ux4_transfer.py)"))
def test_append_and_merge_carry_the_option_only_when_every_input_has_it(tmp_path) -> None:
    new = parse_file(_csv(tmp_path), new_import_options())
    old = parse_file(_csv(tmp_path), OLD)
    assert append_candidates([new, new]).options["power_bi_typed"] is True
    assert "power_bi_typed" not in append_candidates([new, old]).options
    merged = merge_candidates(new, new, left_keys=["id"], right_keys=["id"], join_kind="inner")
    assert merged.options["power_bi_typed"] is True
    assert "power_bi_typed" not in merge_candidates(new, old, left_keys=["id"], right_keys=["id"],
                                                    join_kind="inner").options
    step = {"op": "convert_type", "column": "flag", "type": "whole_number"}
    out = T.apply_transformations(append_candidates([new, new]), [step])
    assert [r["flag"] for r in out.rows] == [1, 0, None, 1] * 2
    reference = ImportCandidate(kind=new.kind, headers=new.headers, rows=new.rows, options=dict(new.options),
                                notices=[])  # a reference copies the options
    assert [r["flag"] for r in T.apply_transformations(reference, [step]).rows] == [1, 0, None, 1]


def test_large_import_still_works(app, tmp_path) -> None:
    path = _csv(tmp_path, "id,n\n1,5\n2,\n3,7\n")
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    controller = StudioController()
    controller._store_async = False
    controller._effective_app_data_dir = lambda: str(appdata)  # type: ignore[method-assign]
    assert controller._import_large(path, {"kind": "csv", "options": new_import_options()}) is True
    wait_for_job(controller)
    assert controller._active_store_candidate is not None, controller.statusMessage
    assert controller._project["data_sources"][0]["store"]["row_count"] == 3


def test_old_project_is_unchanged_by_open_refresh_and_save(app, tmp_path, monkeypatch) -> None:
    """tests/fixtures/ux25_b1_fix37_project.npa was written by the code before UX25.B1; the expected cells below are
    what that code gave on it (``repr`` of each cell)."""
    boxes: list = []
    for name in ("critical", "warning"):
        monkeypatch.setattr(QMessageBox, name, lambda *args, **kwargs: boxes.append(args[1:]))
    (tmp_path / "ux25_b1.csv").write_text((FIXTURES / "ux25_b1.csv").read_text())
    path = tmp_path / "p.npa"
    path.write_text((FIXTURES / "ux25_b1_fix37_project.npa").read_text().replace(
        '"path": "ux25_b1.csv"', f'"path": {json.dumps(str((tmp_path / "ux25_b1.csv").resolve()))}'))
    expected = [
        ["'1'", "1", "'2026-01-05 08:30:00'", "'a'", "'n'", "'50'"],
        ["'1'", "1", "'2026-01-05 08:30:00'", "'a'", "'x'", "'1.50'"],
        ["'2'", "0", "None", "'a'", "'x'", "'2.25'"],
        ["'4'", "None", "'2026-01-07 13:00:00'", "''", "'n'", "'9'"],
        ["'4'", "None", "'2026-01-07 13:00:00'", "''", "'x'", "'2.25'"],
    ]

    def cells(controller):
        return [[repr(v) for v in row.values()]
                for row in controller._loaded_candidates[controller._active_source_id].rows]

    controller = StudioController()
    controller._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert controller.open_project_path(path), controller.statusMessage
    assert cells(controller) == expected
    controller.refresh_source()
    assert cells(controller) == expected, controller.statusMessage
    saved = tmp_path / "q.npa"
    assert controller._save_to(saved), controller.statusMessage
    second = StudioController()
    second._effective_app_data_dir = lambda: str(tmp_path)  # type: ignore[method-assign]
    assert second.open_project_path(saved), second.statusMessage
    assert cells(second) == expected and boxes == []
