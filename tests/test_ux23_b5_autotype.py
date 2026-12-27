"""UX23.B5 OI-568: a column auto-typed at a new CSV or Excel import gives the same cell as Change type on that column.

One unconvertible value blocks the auto type, so a column with a value Change type calls an error stays text. The error
texts are saved Power BI answers (tests/pq_convert_answers.json). A large table imports CSV only, so there is no
{xlsx, large} case."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import Workbook
from PySide6.QtWidgets import QApplication, QDialog

from analytics_studio import transformations as T
from analytics_studio.local_table_dialogs import TransformDataDialog
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from tests.test_ux22_a2_mixed import _import, studio  # noqa: F401
from tests.test_ux23_b4_dates import _large

ANSWERS = {(a["target"], a["text"]): a["power_bi"]
           for a in json.loads((Path(__file__).parent / "pq_convert_answers.json").read_text("utf-8"))}
SOURCES = [("csv", False), ("xlsx", False), ("csv", True)]
SOURCE_IDS = ["csv-memory", "xlsx-memory", "csv-large"]

# family: (answer target, model type, 8 good texts, their maximum as a card shows it; None: MAX has no answer)
FAMILY = {
    "date": ("date", "date", [f"2026-01-0{i}" for i in range(1, 9)], "1/8/2026"),
    "datetime": ("datetime", "datetime", [f"2026-01-0{i} 10:00" for i in range(1, 9)], "1/8/2026 10:00:00 AM"),
    "whole": ("whole_number", "whole_number", [str(i) for i in range(1, 9)], "8"),
    "decimal": ("decimal_number", "decimal_number", [f"{i}.5" for i in range(1, 9)], "8.50"),
    "logical": ("boolean", "boolean", ["true", "false"] * 4, None),
}
BAD = [("date", "2026-01-05 24:00"), ("datetime", "2026-01-05 24:00"), ("datetime", "20260105"),
       ("whole", "2026-01-05"), ("decimal", "2026-01-05"), ("logical", "yes")]


def _import_excel(controller, path):
    """``_import`` for a workbook: its preview is read in the background, so Load waits for it."""
    def choose(dialog):
        deadline = time.monotonic() + 30
        while dialog._preview_candidate is None:
            assert time.monotonic() < deadline, dialog.error_label.text()
            QApplication.instance().processEvents()
            time.sleep(0.01)
        dialog._accept_candidate("load")
        return QDialog.DialogCode.Accepted

    with patch.object(FileImportPreviewDialog, "exec", new=choose):
        assert controller._import_file_path(path), controller.statusMessage


def _load(studio, tmp_path, texts, fmt, large):  # noqa: F811
    """Import ``texts`` as column d (n numbers the rows); the controller, table, d's type, d's cells and the options."""
    path = tmp_path / f"t.{fmt}"
    if fmt == "csv":
        path.write_text("d,n\n" + "".join(f"{text},{i}\n" for i, text in enumerate(texts)), encoding="utf-8")
    else:
        book = Workbook()
        book.active.append(["d", "n"])
        for i, text in enumerate(texts):
            book.active.append([text, i])
        book.save(path)
    controller = studio()
    controller._effective_app_data_dir = lambda: str(tmp_path / "appdata")
    (tmp_path / "appdata").mkdir()
    (_large if large else _import_excel if fmt == "xlsx" else _import)(controller, path)
    table = controller._project["model"]["tables"][0]
    if large:
        stored = controller._active_store_candidate.store_table
        cells = [row[0] for row in controller._project_store.call(
            lambda store: store.execute(f'SELECT d FROM "{stored}" ORDER BY CAST(n AS INTEGER)'))]
    else:
        cells = [row["d"] for row in controller._loaded_candidates[controller.activeTableId].rows]
    options = controller._project["data_sources"][0]["parser_options"]
    return controller, table["name"], table["column_types"]["d"], cells, options


def _change_type_errors(cells, target, options):
    """The cells Change type to ``target`` makes errors, under the rules of the import."""
    with T.date_rules(options):
        return [cell for cell in cells if T.count_conversion_errors([cell], target)]


def _card(controller, function, table):
    return controller._preview_measure_expression("m", f"{function}('{table}'[d])")


@pytest.mark.parametrize("fmt, large", SOURCES, ids=SOURCE_IDS)
@pytest.mark.parametrize("family, bad", BAD)
def test_one_value_change_type_rejects_keeps_the_column_text(studio, tmp_path, family, bad, fmt, large):  # noqa: F811
    target, model_type, good, _ = FAMILY[family]
    assert ANSWERS[(target, bad)] == "error"
    texts = [*good, bad]
    controller, table, column_type, cells, options = _load(studio, tmp_path, texts, fmt, large)
    try:
        assert _change_type_errors(cells, model_type, options) == [bad]
        assert column_type == "text"
        assert cells == texts
        assert _card(controller, "COUNTA", table) == str(len(texts))
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("fmt, large", SOURCES, ids=SOURCE_IDS)
@pytest.mark.parametrize("family", list(FAMILY))
def test_a_column_of_good_values_keeps_its_type(studio, tmp_path, family, fmt, large):  # noqa: F811
    _, model_type, good, maximum = FAMILY[family]
    controller, table, column_type, cells, options = _load(studio, tmp_path, good, fmt, large)
    try:
        assert column_type == model_type
        assert _change_type_errors(cells, model_type, options) == []
        if large and model_type == "datetime":
            return  # a large table computes no measure on a Date/Time column
        assert _card(controller, "COUNTA", table) == str(len(good))
        if maximum is not None:
            assert _card(controller, "MAX", table) == maximum
    finally:
        controller._close_project_store()


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_text_column_stays_text_after_reopen_and_refresh(studio, tmp_path, fmt):  # noqa: F811
    texts = [*FAMILY["datetime"][2], "2026-01-05 24:00"]
    controller, table, _, _, _ = _load(studio, tmp_path, texts, fmt, False)
    path = tmp_path / "p.npa"
    assert controller._save_to(path), controller.statusMessage
    controller._close_project_store()
    again = studio("again")
    assert again.open_project_path(path), again.statusMessage
    try:
        for step in (lambda: None, again.refresh_source):
            step()
            assert again._project["model"]["tables"][0]["column_types"]["d"] == "text", again.statusMessage
            assert [row["d"] for row in again._loaded_candidates[again.activeTableId].rows] == texts
            assert _card(again, "COUNTA", table) == str(len(texts))
    finally:
        again._close_project_store()


def _close_and_apply(controller):
    """Open Power Query and Close and Apply with no change; the ops of the steps it showed."""
    ops = []

    def accept(dialog):
        ops.extend(step.get("op") for step in dialog._steps)
        dialog._accept_candidate()
        return QDialog.DialogCode.Accepted

    with patch.object(TransformDataDialog, "exec", new=accept):
        assert controller.transform_data_dialog(), controller.statusMessage
    return ops


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_close_and_apply_with_no_change_keeps_the_column_text(studio, tmp_path, fmt):  # noqa: F811
    texts = [*FAMILY["datetime"][2], "2026-01-05 24:00"]
    controller, table, _, _, _ = _load(studio, tmp_path, texts, fmt, False)
    try:
        ops = _close_and_apply(controller)
        assert "transform_column_types" in ops  # the import steps are still shown
        assert controller._project["model"]["tables"][0]["column_types"]["d"] == "text"
        assert [row["d"] for row in controller._loaded_candidates[controller.activeTableId].rows] == texts
        assert _card(controller, "COUNTA", table) == str(len(texts))
    finally:
        controller._close_project_store()


def test_a_large_table_is_refused_by_power_query_and_stays_text(studio, tmp_path):  # noqa: F811
    texts = [*FAMILY["datetime"][2], "2026-01-05 24:00"]
    controller, _, _, _, _ = _load(studio, tmp_path, texts, "csv", True)
    try:
        assert not controller.transform_data_dialog()
        assert "Power Query transformations" in controller.statusMessage
        assert controller._project["model"]["tables"][0]["column_types"]["d"] == "text"
    finally:
        controller._close_project_store()
