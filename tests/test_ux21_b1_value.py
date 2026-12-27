"""UX21.B1 OI-009: a Custom Column whose branches give different kinds keeps its numbers (type Any).

Expected: briefs/UX19_pbi_answers.md oi009_mixed (Power BI): a = 1, 5 and `if [a] > 1 then "x" else 2` is type Any,
first cell the NUMBER 2, second the text x. Other expected values are plain Python on the two rows."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_m import infer_custom_column_output_type as infer
from analytics_studio.transformations import apply_transformations, column_types_after_steps

MIXED = 'if [a] > 1 then "x" else 2'
TYPED = {"op": "convert_type", "column": "a", "type": "whole_number"}


def _source() -> ImportCandidate:
    return ImportCandidate("inline", ["a"], [{"a": "1"}, {"a": "5"}], {}, [])


@pytest.mark.parametrize("expression,types,expected", [
    (MIXED, {"a": "whole_number"}, "any"),
    ('if [a] > 1 then 2 else "x"', {"a": "whole_number"}, "any"),
    ('if [a] > 1 then "x" else if [a] > 0 then 2 else null', {"a": "whole_number"}, "any"),
    ("if [a] > 1 then true else 2", {"a": "whole_number"}, "text"),  # not measured: as before
    ('[b] ?? 2', {"b": "text"}, "any"),
    ('if [a] > 1 then [a] else 2', {"a": "whole_number"}, "text"),  # not measured: as before
    ('if [a] > 1 then "x" else if [a] > 0 then 2 else true', {"a": "whole_number"}, "text"),
    ('if [a] > 1 then "x" else "y"', {"a": "whole_number"}, "text"),
    ('if [a] > 1 then "x" else [unknown] & 1', {"a": "whole_number"}, "text"),  # a branch of no known kind: as before
    ('if [a] > 1 then "x" else null', {"a": "whole_number"}, "text"),
    ("[a] * 2", {"a": "whole_number"}, "whole_number"),
])
def test_output_type_of_a_new_column(expression, types, expected) -> None:
    assert infer(expression, types) == expected


def test_any_step_keeps_the_number_and_the_text() -> None:
    steps = [TYPED, {"op": "add_custom_column", "name": "c", "expression": MIXED, "output_type": "any"}]
    result = apply_transformations(_source(), steps)
    cells = [row["c"] for row in result.rows]
    assert cells == [Decimal(2), "x"] and isinstance(cells[0], Decimal)
    assert column_types_after_steps(["a"], steps)["c"] == "any"


@pytest.mark.parametrize("output_type", [None, "text"])
def test_old_step_gives_the_same_cells(output_type) -> None:
    step = {"op": "add_custom_column", "name": "c", "expression": MIXED}
    if output_type:
        step["output_type"] = output_type
    assert [row["c"] for row in apply_transformations(_source(), [TYPED, step]).rows] == ["2", "x"]


def test_project_saved_before_this_change_opens_unchanged(tmp_path: Path) -> None:
    """tests/fixtures/ux21_b1_old_* were written by the code before UX21.B1 (synthetic, a = 1, 5)."""
    from analytics_studio.controller import StudioController

    fixtures = Path(__file__).resolve().parent / "fixtures"
    for name in ("ux21_b1_old_project.npa", "ux21_b1_old_source.csv"):
        shutil.copy(fixtures / name, tmp_path / name)
    expected = json.loads((fixtures / "ux21_b1_old_expected.json").read_text(encoding="utf-8"))
    controller = StudioController()
    assert controller.open_project_path(tmp_path / "ux21_b1_old_project.npa"), controller.statusMessage
    table = controller._project["model"]["tables"][0]
    candidate = controller._loaded_candidates[table["source_id"]]
    assert [{h: row[h] for h in candidate.headers} for row in candidate.rows] == expected["rows"]
    assert table["column_types"] == expected["types"]
    assert controller._project["data_sources"][0]["transform_steps"] == expected["steps"]
