"""E1a-1 Part 0: gaps in find_column_references for query-source steps (derived_state.py).

Every project goes through the real validate_project first. A removed rule shows as an
AssertionError from the real kernel functions.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

import pytest

from analytics_studio.project import validate_project
from analytics_studio.store.derived_state import (
    BLOCKING,
    DerivedStateError,
    blocking_references,
    remap_after_remove,
)
from tests.test_store_derived_state import (
    _REFERENCE_S1,
    _merge,
    _query,
    _step_query,
    base_project,
    expect_raises,
)


def _conditional(**clause_fields: Any) -> dict[str, Any]:
    clause = {"column": "Region", "operator": "equals", "test_value": "x",
              "test_value_kind": "value", "output": "y", "output_kind": "value"}
    clause.update(clause_fields)
    return {"op": "conditional_column", "name": "Flag", "clauses": [clause],
            "else_value": "n", "else_kind": "value"}


def _locations(project: dict[str, Any], column: str) -> list[str]:
    return [r.location for r in blocking_references(project, "s1", [column])]


# ------------------------------------------------------------------ (a) conditional_column column kinds

def test_conditional_comparison_column_blocks() -> None:
    project = base_project()
    _step_query(_conditional(test_value="Qty", test_value_kind="column"))(project)
    validate_project(copy.deepcopy(project))
    found = _locations(project, "Qty")
    assert len(found) == 1 and "(conditional_column) clauses test_value" in found[0], found
    expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", ["Qty"]))


def test_conditional_output_column_blocks() -> None:
    project = base_project()
    _step_query(_conditional(output="Cost", output_kind="column"))(project)
    validate_project(copy.deepcopy(project))
    found = _locations(project, "Cost")
    assert len(found) == 1 and "(conditional_column) clauses output" in found[0], found
    expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", ["Cost"]))


def test_conditional_else_column_blocks() -> None:
    project = base_project()
    step = _conditional()
    step.update(else_value="Day", else_kind="column")
    _step_query(step)(project)
    validate_project(copy.deepcopy(project))
    found = _locations(project, "Day")
    assert len(found) == 1 and "(conditional_column) else_value" in found[0], found
    expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", ["Day"]))


def test_conditional_values_of_kind_value_do_not_block() -> None:
    # The same text as a column name, but typed as a plain value: not a column reference.
    project = base_project()
    step = _conditional(test_value="Qty", output="Cost")
    step.update(else_value="Day")
    _step_query(step)(project)
    validate_project(copy.deepcopy(project))
    for column in ("Qty", "Cost", "Day"):
        assert _locations(project, column) == [], column


def test_conditional_two_clauses_each_reported() -> None:
    project = base_project()
    step = _conditional(test_value="Qty", test_value_kind="column")
    step["clauses"].append(dict(step["clauses"][0], output="Qty", output_kind="column", test_value_kind="value"))
    _step_query(step)(project)
    validate_project(copy.deepcopy(project))
    found = _locations(project, "Qty")
    assert sorted(found) == sorted([
        "query source 'q1' step 1 (conditional_column) clauses test_value",
        "query source 'q1' step 1 (conditional_column) clauses output",
    ]), found


# ------------------------------------------------------------------ (b) padding, one per field kind

def _padded_cases() -> list[tuple[str, Callable[[dict[str, Any]], None], str, str]]:
    cond_test = _conditional(test_value=" Qty ", test_value_kind="column")
    cond_out = _conditional(output="\tQty\t", output_kind="column")
    cond_else = _conditional()
    cond_else.update(else_value="  Qty", else_kind="column")
    return [
        ("column", _step_query({"op": "trim_text", "column": "  Qty  "}), "Qty", "(trim_text) column"),
        ("columns", _step_query({"op": "keep_columns", "columns": ["Region", " Qty "]}), "Qty", "(keep_columns) columns"),
        ("attribute_column",
         _step_query({"op": "pivot_column", "attribute_column": " Qty ", "value_column": "Cost", "aggregation": "sum"}),
         "Qty", "(pivot_column) attribute_column"),
        ("value_column",
         _step_query({"op": "pivot_column", "attribute_column": "Region", "value_column": " Qty\t", "aggregation": "sum"}),
         "Qty", "(pivot_column) value_column"),
        ("filter_clause_column",
         _step_query({"op": "filter_rows_advanced",
                      "clauses": [{"column": " Qty ", "operator": "equals", "value": "1", "join": "and"}]}),
         "Qty", "(filter_rows_advanced) clauses"),
        ("conditional_clause_column", _step_query(_conditional(column=" Qty ")), "Qty", "(conditional_column) clauses"),
        ("conditional_test_value", _step_query(cond_test), "Qty", "clauses test_value"),
        ("conditional_output", _step_query(cond_out), "Qty", "clauses output"),
        ("conditional_else", _step_query(cond_else), "Qty", "(conditional_column) else_value"),
        ("sort_column",
         _step_query({"op": "sort_rows_by_columns", "sorts": [{"column": " Qty ", "direction": "asc"}]}),
         "Qty", "(sort_rows_by_columns) sorts"),
        ("aggregation_column",
         _step_query({"op": "group_by", "columns": ["Region"],
                      "aggregations": [{"operation": "sum", "column": " Qty ", "new_name": "Total"}]}),
         "Qty", "(group_by) aggregations"),
        ("replace_error_pair",
         _step_query({"op": "replace_error_values", "replacements": [[" Qty ", "0"]]}),
         "Qty", "(replace_error_values) replacements"),
        ("merge_left_key", _query("q1", _merge("s1", "s2", [" Qty "], ["Boss"])), "Qty", "merge left_keys"),
        ("merge_right_key", _query("q1", _merge("s2", "s1", ["Boss"], ["\tQty "])), "Qty", "merge right_keys"),
    ]


@pytest.mark.parametrize(
    "change,column,fragment",
    [pytest.param(*row[1:], id=row[0]) for row in _padded_cases()],
)
def test_padded_names_are_matched_after_strip(change, column, fragment) -> None:
    project = base_project()
    change(project)
    validate_project(copy.deepcopy(project))
    found = [loc for loc in _locations(project, column) if fragment in loc]
    assert len(found) == 1, (fragment, _locations(project, column))
    assert blocking_references(project, "s1", [column])[0].kind == BLOCKING


# ------------------------------------------------------------------ (c) closure over chains

def _bare_query(query_id: str, source_id: str, steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A query source with no model table."""
    return {"id": query_id, "name": query_id.upper(), "kind": "query",
            "query_definition": {"operation": "reference", "source_ids": [source_id]},
            "transform_steps": steps or []}


def test_out_of_order_chain_is_followed_to_its_end() -> None:
    # q3 -> q2 -> q1 -> s1, listed in the opposite order: one pass over the list would miss q3.
    project = base_project()
    project["data_sources"] += [
        _bare_query("q3", "q2", [{"op": "trim_text", "column": "Qty"}]),
        _bare_query("q2", "q1"),
        _bare_query("q1", "s1"),
    ]
    validate_project(copy.deepcopy(project))
    assert _locations(project, "Qty") == ["query source 'q3' step 1 (trim_text) column"]
    exc = expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", ["Qty"]))
    assert "query source 'q3'" in str(exc), str(exc)


def test_chain_without_model_tables_is_followed() -> None:
    project = base_project()
    project["data_sources"] += [
        _bare_query("q1", "s1"),
        _bare_query("q2", "q1", [{"op": "keep_columns", "columns": ["Qty"]}]),
    ]
    validate_project(copy.deepcopy(project))
    assert [t["id"] for t in project["model"]["tables"]] == ["s1", "s2"]
    assert _locations(project, "Qty") == ["query source 'q2' step 1 (keep_columns) columns"]


def test_chain_of_another_table_does_not_block() -> None:
    project = base_project()
    project["data_sources"] += [
        _bare_query("q2", "q1", [{"op": "trim_text", "column": "Qty"}]),
        _bare_query("q1", "s2"),
    ]
    validate_project(copy.deepcopy(project))
    assert _locations(project, "Qty") == []
    assert [r.location for r in blocking_references(project, "s2", ["Qty"])] == [
        "query source 'q2' step 1 (trim_text) column"]


def test_dependent_added_late_still_brings_its_own_model_table() -> None:
    # q2 (listed first) depends on q1; the model table of q2 has a different id and a relationship.
    project = base_project()
    _query("q2", {"operation": "reference", "source_ids": ["q1"]})(project)
    _query("q1", _REFERENCE_S1)(project)
    project["model"]["tables"][2]["id"] = "t_q2"
    project["model"]["measures"] = [{"name": "M", "expression": "SUM(Q2[Cost])"}]
    validate_project(copy.deepcopy(project))
    assert _locations(project, "Cost") == ["measure 'M'"]
