"""UX27.B2 OI-570: a new import does not read "1_000", a full-width digit or "falſe" as a number or logical (Power BI:
tests/pq_convert_answers.json). A saved project without the option keeps the cells and types it had."""
from __future__ import annotations

import json

from PySide6.QtWidgets import QApplication

from analytics_studio.file_import import parse_file
from analytics_studio.import_preview_dialog import FileImportPreviewDialog
from analytics_studio.power_query_values import PowerQueryCellError

from tests.test_ux25_b2_writers import add, app, edit, studio  # noqa: F401

TEXT = "u,w,b\n1_000,５,falſe\n2,6,true\n"


def new_candidate(path):
    dialog = FileImportPreviewDialog(path, replacing=False)
    for _ in range(500):
        if dialog._preview_candidate is not None:
            break
        QApplication.processEvents()
        dialog.thread().msleep(10)
    dialog.transform_button.click()
    assert dialog.candidate is not None
    return dialog.candidate


def types(controller):
    return controller._project["model"]["tables"][-1]["column_types"]


def test_a_new_import_keeps_such_columns_as_text_and_change_type_gives_errors(studio, tmp_path) -> None:
    path = tmp_path / "t.csv"
    path.write_text(TEXT, encoding="utf-8")
    controller = studio()
    assert controller._commit_import(path, new_candidate(path)), controller.statusMessage
    assert types(controller) == {"u": "text", "w": "text", "b": "text"}

    def then(dialog):
        for column, kind in (("u", "whole_number"), ("w", "whole_number"), ("b", "boolean")):
            add(dialog, {"op": "convert_type", "column": column, "type": kind})
        first = dialog._preview_candidate.rows[0]
        assert [isinstance(first[c], PowerQueryCellError) for c in "uwb"] == [True, True, True]

    edit(controller, then)


def test_a_project_saved_without_the_option_keeps_its_types(studio, tmp_path) -> None:
    path = tmp_path / "t.csv"
    path.write_text(TEXT, encoding="utf-8")
    old = {"power_bi_cells": True, "power_bi_dates": True, "power_bi_typed": True, "power_bi_word_ids": True}
    controller = studio()
    assert controller._commit_import(path, parse_file(path, old)), controller.statusMessage
    before = types(controller)
    assert "text" not in before.values()  # read as numbers and a logical, as before
    assert controller._save_to(tmp_path / "p.npa"), controller.statusMessage
    assert "power_bi_numbers" not in (tmp_path / "p.npa").read_text()
    again = studio("again")
    assert again.open_project_path(tmp_path / "p.npa"), again.statusMessage
    assert types(again) == before
