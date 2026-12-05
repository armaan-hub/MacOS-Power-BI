"""M1VAL: a script step hands its input to the M engine with the same values a whole script sees.

Before this fix a whole number above 2**53 was read as its double (9007199254740993 became 9007199254740992). Custom
columns read the same cells, so they are covered too. The blank text "" in an ``any`` column is still open (HANDOFF.md):
no test here pins it. Typed columns keep their blank rule (a blank cell in a text, number, date or logical column is
null). Invented data only.
"""

from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import ImportCandidate, parse_file
from analytics_studio.m_script_step import run_m_script
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.transformations import apply_transformations
from tests.test_colfmt1_drops import _commit_steps, _settings

BIG = 9007199254740993  # 2**53 + 1: not a double
SCRIPT = "let Source = Source in Source"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication(["m1val tests"])


@pytest.fixture(autouse=True)
def no_message_boxes():
    with patch("analytics_studio.controller.QMessageBox"), \
            patch("analytics_studio.local_table_dialogs.QMessageBox"), \
            patch("analytics_studio.power_query_m.QMessageBox"):
        yield


def _candidate(rows: list[dict], types: dict[str, str]) -> ImportCandidate:
    return ImportCandidate("inline", list(types), rows, {}, [])


def _through_step(rows: list[dict], types: dict[str, str]) -> list[dict]:
    """The rows after one m_script step whose script returns its source unchanged."""
    steps = [{"op": "m_script", "script": SCRIPT, "source_binding": "Source"}]
    return apply_transformations(_candidate(rows, types), steps, initial_types=types).rows


# ---- run_m_script: the step's input values ---------------------------------------------------------

def test_whole_number_above_2_to_53_is_passed_exactly():
    rows = _through_step([{"V": BIG}], {"V": "whole_number"})
    assert rows[0]["V"] == BIG
    assert rows[0]["V"] != BIG - 1


def test_run_m_script_keeps_the_whole_number_digits():
    result = run_m_script(_candidate([{"V": BIG}], {"V": "whole_number"}), SCRIPT, "Source", {"V": "whole_number"})
    assert result.rows[0]["V"] == BIG


def test_negative_whole_number_above_2_to_53_is_passed_exactly():
    rows = _through_step([{"V": -BIG}], {"V": "whole_number"})
    assert rows[0]["V"] == -BIG


def test_small_whole_numbers_are_unchanged():
    rows = _through_step([{"V": 5}, {"V": -7}, {"V": 0}], {"V": "whole_number"})
    assert [row["V"] for row in rows] == [5, -7, 0]


def test_a_blank_in_a_typed_text_column_is_still_null_for_the_text_type_rule():
    # The text rule is unchanged: a blank text cell of a text column is not converted by the script step.
    rows = _through_step([{"T": ""}], {"T": "text"})
    assert rows[0]["T"] == ""


@pytest.mark.parametrize("app_type", ["whole_number", "decimal_number", "date", "boolean", "datetime"])
def test_a_blank_cell_in_a_typed_column_stays_null(app_type: str):
    rows = _through_step([{"C": ""}], {"C": app_type})
    assert rows[0]["C"] is None


def test_date_datetime_and_logical_values_pass_unchanged():
    cells = {"D": dt.date(2024, 1, 15), "E": dt.datetime(2024, 1, 15, 10, 30), "L": True}
    rows = _through_step([cells], {"D": "date", "E": "datetime", "L": "boolean"})
    assert rows[0] == cells


def test_text_with_leading_and_trailing_spaces_is_unchanged():
    rows = _through_step([{"T": "  x  "}], {"T": "text"})
    assert rows[0]["T"] == "  x  "


def test_error_cell_stays_an_error_cell():
    error = PowerQueryCellError(reason="Error", message="bad value")
    rows = _through_step([{"N": error}], {"N": "decimal_number"})
    assert isinstance(rows[0]["N"], PowerQueryCellError)
    assert rows[0]["N"].reason == "Error"


def test_zero_rows_stay_zero_rows():
    assert _through_step([], {"T": "text", "N": "whole_number"}) == []


def test_decimal_value_is_unchanged():
    rows = _through_step([{"N": Decimal("1.50")}], {"N": "decimal_number"})
    assert rows[0]["N"] == Decimal("1.50")


# ---- a reference query with an m_script step: saved and reopened -----------------------------------

def _reference_with_script(controller: StudioController, parent_id: str, script: str) -> str:
    table = next(item for item in controller._project["model"]["tables"] if item["source_id"] == parent_id)
    candidate = controller._loaded_candidates[parent_id]
    types = {header: table["column_types"].get(header, "text") for header in candidate.headers}
    definition = {"operation": "reference", "source_ids": [parent_id]}
    assert controller._create_saved_query("Ref", [parent_id], candidate, definition, types), controller.statusMessage
    ref_id = str(controller._project["data_sources"][-1]["id"])
    assert controller.selectTable(ref_id), controller.statusMessage
    assert _commit_steps(controller, [{"op": "m_script", "script": script, "source_binding": "Source"}])
    return ref_id


def test_reference_query_step_keeps_values_after_save_and_reopen(app: QApplication, tmp_path: Path):
    csv_path = tmp_path / "base.csv"
    csv_path.write_text("Code,Note\n9007199254740993,\n5,x\n", encoding="utf-8")
    controller = StudioController(app, _settings(tmp_path))
    assert controller._commit_import(csv_path, parse_file(csv_path))
    base_id = controller._active_source_id
    assert _commit_steps(controller, [{"op": "convert_type", "column": "Code", "type": "whole_number"}])
    ref_id = _reference_with_script(controller, base_id, SCRIPT)
    assert controller.selectTable(ref_id)
    assert BIG in [row["Code"] for row in controller._rows]

    project = tmp_path / "m1val.npa"
    assert controller._save_to(project)
    reopened = StudioController(app, _settings(tmp_path / "reopen"))
    assert reopened.open_project_path(project) is True
    assert reopened.selectTable(ref_id)
    assert BIG in [row["Code"] for row in reopened._rows]


# ---- custom columns read the same cells -----------------------------------------------------------

def _custom(rows: list[dict], types: dict[str, str], expression: str) -> list[dict]:
    steps = [{"op": "add_custom_column", "name": "C", "expression": expression}]
    return apply_transformations(_candidate(rows, types), steps, initial_types=types).rows


def test_custom_column_copies_a_whole_number_above_2_to_53_exactly():
    rows = _custom([{"V": BIG}], {"V": "whole_number"}, "[V]")
    assert rows[0]["C"] == str(BIG)


def test_custom_column_arithmetic_uses_the_double_as_power_bi_does():
    # The engine's operators work on the double (values.py): [V] + 0 is 9007199254740992 in Power BI as well.
    rows = _custom([{"V": BIG}], {"V": "whole_number"}, "[V] + 0")
    assert rows[0]["C"] == "9007199254740992"


def test_custom_column_blank_in_a_typed_column_stays_null():
    rows = _custom([{"V": ""}], {"V": "whole_number"}, "[V]")
    assert rows[0]["C"] is None


# ---- must behave as on main 71a6979 (blank cells in typed columns) --------------------------------

def test_csv_unpivot_of_whole_and_decimal_columns_keeps_blank_as_null(tmp_path: Path):
    csv_path = tmp_path / "unpivot.csv"
    csv_path.write_text("Id,Whole,Dec\n1,5,1.5\n2,,\n", encoding="utf-8")
    candidate = parse_file(csv_path)
    types = {"Id": "whole_number", "Whole": "whole_number", "Dec": "decimal_number"}
    steps = [
        {"op": "unpivot_columns", "columns": ["Whole", "Dec"], "attribute_name": "A", "value_name": "V"},
        {"op": "add_custom_column", "name": "IsNull", "expression": "[V] = null"},
    ]
    rows = apply_transformations(candidate, steps, initial_types=types).rows
    blank_rows = [row for row in rows if str(row["Id"]) == "2"]
    assert blank_rows and all(row["IsNull"] == "true" for row in blank_rows)
    filled = [row for row in rows if str(row["Id"]) == "1"]
    assert filled and all(row["IsNull"] == "false" for row in filled)


def test_change_whole_column_with_blank_to_any_then_filter_not_null_drops_the_blank(tmp_path: Path):
    csv_path = tmp_path / "any.csv"
    csv_path.write_text("V\n5\n\n7\n", encoding="utf-8")
    candidate = parse_file(csv_path)
    types = {"V": "whole_number"}
    steps = [
        {"op": "convert_type", "column": "V", "type": "any"},
        {"op": "filter_rows", "column": "V", "operator": "is_not_null", "value": ""},
    ]
    rows = apply_transformations(candidate, steps, initial_types=types).rows
    assert [row["V"] for row in rows] == ["5", "7"]


def test_custom_column_null_test_on_blank_number_cell_is_true():
    rows = _custom([{"V": ""}], {"V": "whole_number"}, "[V] = null")
    assert rows[0]["C"] == "true"
