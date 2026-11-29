"""E1a-3 Part 0 item 3: the public remap_after_duplicate in derived_state.py (Qt-free).

Projects go through the real validate_project. A removed rule shows as an AssertionError from the real kernel function.
"""

from __future__ import annotations

import copy

from analytics_studio.project import validate_project
from analytics_studio.store.derived_state import remap_after_duplicate
from tests.test_store_derived_state import _add_calc, _add_measure, _table, base_project


def test_the_copy_gets_the_model_type_of_its_source_in_every_type_map() -> None:
    project = base_project()
    before = copy.deepcopy(project)
    result = remap_after_duplicate(project, "s1", "Cost", "Cost copy")
    assert project == before, "the input project was changed"
    assert _table(result)["column_types"]["Cost copy"] == "decimal_number"
    store_types = result["data_sources"][0]["store"]["column_types"]
    assert store_types["Cost copy"] == store_types["Cost"] == "Text"  # the store map keeps its own labels
    # Every other map and the other table are as they were.
    assert list(_table(result)["column_types"])[:5] == list(_table(project)["column_types"])
    assert result["model"]["tables"][1] == project["model"]["tables"][1]
    assert result["data_sources"][1] == project["data_sources"][1]
    validate_project(result)


def test_the_source_column_is_found_without_regard_to_case_and_a_missing_source_adds_nothing() -> None:
    project = base_project()
    result = remap_after_duplicate(project, "s1", "qty", "Qty again")
    assert _table(result)["column_types"]["Qty again"] == "whole_number"
    unchanged = remap_after_duplicate(project, "s1", "Nothing", "Nothing copy")
    assert unchanged == project


def test_a_duplicate_is_never_blocked_by_a_reference_to_its_source() -> None:
    project = base_project()
    _add_measure("SUM(Sales[Cost])")(project)
    _add_calc("Sales[Cost] + 1")(project)
    result = remap_after_duplicate(project, "s1", "Cost", "Cost copy")
    assert result["model"]["measures"] == project["model"]["measures"]
    assert _table(result)["calculated_columns"] == _table(project)["calculated_columns"]
    validate_project(result)
