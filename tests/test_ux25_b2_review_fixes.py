"""UX25.B2 review round, OI-604/608: a step inserted equal to a saved one is the new one (marked), the saved one keeps
no mark; report view follows the column types through an Unpivot."""
from __future__ import annotations

import json

import pytest

from tests.test_ux25_b2_writers import FIXTURES, OLD, app, edit, open_fixture, studio  # noqa: F401

SAVED_SORT = {"op": "sort_rows", "column": "n", "direction": "asc"}


@pytest.mark.parametrize("writer", ["_add_step", "_insert_step_after_selection"])
def test_an_inserted_twin_of_a_saved_step_gets_the_mark(studio, tmp_path, writer) -> None:
    project = json.loads(OLD.read_text())
    project["data_sources"][0]["transform_steps"] += [
        {"op": "convert_type", "column": "n", "type": "whole_number"}, SAVED_SORT]
    fixture = tmp_path / "twin.npa"
    fixture.write_text(json.dumps(project))
    controller = open_fixture(studio, tmp_path, fixture)

    def then(dialog):
        at = dialog._steps.index(SAVED_SORT)
        dialog._select_step_row(at - 1)
        if writer == "_add_step":
            dialog._insert_at = at
        assert getattr(dialog, writer)(dict(SAVED_SORT)), dialog.error_label.text()
        assert dialog._steps[at:at + 2] == [{**SAVED_SORT, "cells": "power_bi"}, SAVED_SORT]

    edit(controller, then)


def test_report_view_change_type_marks_a_column_unpivoted_after_transpose(studio, tmp_path) -> None:
    from analytics_studio.file_import import parse_file
    from tests.test_ux25_b2_writers import steps_of

    path = tmp_path / "t.csv"
    path.write_text("a,b,c\n1,2,3\n4,5,6\n7,8,9\n")
    controller = studio()
    assert controller._commit_import(path, parse_file(path)), controller.statusMessage
    steps = [{"op": "transpose_table"},
             *({"op": "convert_type", "column": f"Column{i}", "type": "whole_number"} for i in (1, 2, 3)),
             {"op": "unpivot_other_columns", "columns": ["Column1"], "attribute_name": "A", "value_name": "V"}]
    edit(controller, lambda dialog: [dialog._add_step(dict(step)) for step in steps])
    assert controller.setColumnType("V", "text"), controller.statusMessage
    assert steps_of(controller)[-1].get("cells") == "pbi_decimal"  # UX32.A2 mark rule (briefs/Q_UX32_A2_text.md): a to-text step added now is marked pbi_decimal
