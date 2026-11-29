"""Derived-table state kernel (analytics_studio/store/derived_state.py).

Plain asserts on observable results of the real functions, the real validate_project and a real
ProjectStore. A broken rule shows as an AssertionError.
"""

from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

from analytics_studio.project import new_project, validate_project
from analytics_studio.store import ProjectStore, pq_plan
from analytics_studio.store.base import StoreError
from analytics_studio.store.derived_state import (
    BLOCKING,
    REMAP,
    DerivedStateError,
    Reference,
    blocking_references,
    build_derived_record,
    find_column_references,
    keep_tables,
    next_derived_table_name,
    remap_after_remove,
    remap_after_rename,
)

HASH = "a" * 64
HEADERS = ["Region", "Sales", "Day", "Qty", "Cost"]


def expect_raises(exc_type: type, fn: Callable[[], Any]) -> BaseException:
    try:
        fn()
    except exc_type as exc:
        return exc
    except BaseException as exc:
        raise AssertionError(f"expected {exc_type.__name__}, got {type(exc).__name__}: {exc}")
    raise AssertionError(f"expected {exc_type.__name__}, nothing was raised")


# ------------------------------------------------------------------ project builder

def _store_record(table: str, headers: list[str], source_id: str = "s1") -> dict[str, Any]:
    return {
        "table": table,
        "row_count": 10,
        "headers": list(headers),
        "physical_types": ["text"] * len(headers),
        "column_types": {header: "Text" for header in headers},
        "source_id": source_id,
        "data_file": f"{source_id}.npa.data",
        "fingerprint": {"size": 1, "mtime_ns": 1, "head_tail_sha256": HASH},
        "generation": 1,
        "duckdb_version": "1.4.0",
    }


def base_project() -> dict[str, Any]:
    """A valid project: two store sources, two model tables, no reference to any column."""
    project = new_project("derived state")
    project["data_sources"] = [
        {"id": "s1", "name": "Sales", "kind": "csv", "path": "sales.csv",
         "store": _store_record("src_s1_g1", HEADERS)},
        {"id": "s2", "name": "Regions", "kind": "csv", "path": "regions.csv",
         "store": _store_record("src_s2_g1", ["Region", "Boss"], "s2")},
    ]
    project["model"]["tables"] = [
        {"id": "s1", "source_id": "s1", "name": "Sales",
         "column_types": {"Region": "text", "Sales": "decimal_number", "Day": "date",
                          "Qty": "whole_number", "Cost": "decimal_number"}},
        {"id": "s2", "source_id": "s2", "name": "Regions",
         "column_types": {"Region": "text", "Boss": "text"}},
    ]
    return project


def _page(project: dict[str, Any]) -> dict[str, Any]:
    return project["report"]["pages"][0]


def _table(project: dict[str, Any]) -> dict[str, Any]:
    return project["model"]["tables"][0]


def _filter(column: str, **extra: Any) -> dict[str, Any]:
    return {"table_id": "s1", "column": column, "logic": "and",
            "clauses": [{"operator": "equals", "value": "x"}], **extra}


def _visual(**extra: Any) -> dict[str, Any]:
    return {"id": "v1", "type": "column", "title": "Chart", **extra}


def _add_relationship(project: dict[str, Any]) -> None:
    project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "r1", "from": "Sales[Region]", "to": "Regions[Region]",
        "from_table_id": "s1", "from_column": "Region", "to_table_id": "s2", "to_column": "Region",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]


def _add_calc(expression: str) -> Callable[[dict[str, Any]], None]:
    return lambda p: _table(p).update(calculated_columns=[{"name": "Calc", "expression": expression}])


def _add_measure(expression: str) -> Callable[[dict[str, Any]], None]:
    return lambda p: p["model"].update(measures=[{"name": "Total", "expression": expression}])


def _set_page(**fields: Any) -> Callable[[dict[str, Any]], None]:
    return lambda p: _page(p).update(**fields)


def _set_table(**fields: Any) -> Callable[[dict[str, Any]], None]:
    return lambda p: _table(p).update(**fields)


def _top_n_filter() -> dict[str, Any]:
    return {
        "table_id": "s1", "column": "Region", "logic": "and", "visual_name": "Chart",
        "clauses": [{"operator": "top_n", "direction": "top", "count": 3,
                     "order_by": {"table_id": "s1", "column": "Qty"}}],
    }


# (id, change, table_id, queried columns, location fragment, kind)
LOCATIONS: list[tuple[str, Callable[[dict[str, Any]], None], str, list[str], str, str]] = [
    ("relationship_from", _add_relationship, "s1", ["Region"], "relationship 'r1' from_column", BLOCKING),
    ("relationship_to", _add_relationship, "s2", ["Region"], "relationship 'r1' to_column", BLOCKING),
    ("calculated_column_qualified", _add_calc("Sales[Qty] * 2"), "s1", ["Qty"], "calculated column 'Calc'", BLOCKING),
    ("calculated_column_unqualified", _add_calc("[Cost] + 1"), "s1", ["Cost"], "calculated column 'Calc'", BLOCKING),
    ("measure_qualified", _add_measure("SUM(Sales[Sales])"), "s1", ["Sales"], "measure 'Total'", BLOCKING),
    ("measure_unqualified", _add_measure("SUM([Sales])"), "s1", ["Sales"], "measure 'Total'", BLOCKING),
    ("visual_field_text", _set_page(visuals=[_visual(fields={"Axis": ["Region"]})]),
     "s1", ["Region"], "field well 'Axis'", BLOCKING),
    ("visual_field_dict", _set_page(visuals=[_visual(fields={"Values": [{"table_id": "s1", "column": "Day"}]})]),
     "s1", ["Day"], "field well 'Values'", BLOCKING),
    ("visual_field_pair", _set_page(visuals=[_visual(fields={"Values": [["s1", "Cost"]]})]),
     "s1", ["Cost"], "field well 'Values'", BLOCKING),
    ("visual_field_aggregations", _set_page(visuals=[_visual(field_aggregations={"Qty": "sum"})]),
     "s1", ["Qty"], "field_aggregations", BLOCKING),
    ("report_filter", lambda p: p["report"].update(filters=[_filter("Region")]),
     "s1", ["Region"], "report filter column", BLOCKING),
    ("page_filter", _set_page(filters=[_filter("Sales")]), "s1", ["Sales"], "page 'Overview' page filter column", BLOCKING),
    ("visual_filter", _set_page(visuals=[_visual()], visual_filters=[_filter("Day", visual_name="Chart")]),
     "s1", ["Day"], "for visual 'Chart' filter column", BLOCKING),
    ("top_n_order_by", _set_page(visuals=[_visual()], visual_filters=[_top_n_filter()]),
     "s1", ["Qty"], "Top N order_by", BLOCKING),
    ("key_column", _set_table(key_column="Region"), "s1", ["Region"], "key_column", BLOCKING),
    ("date_column", _set_table(date_column="Day"), "s1", ["Day"], "date_column", BLOCKING),
    ("sort_by_category", _set_table(column_sort_by={"Region": "Qty"}), "s1", ["Region"],
     "column_sort_by category", BLOCKING),
    ("sort_by_sort_column", _set_table(column_sort_by={"Region": "Qty"}), "s1", ["Qty"],
     "column_sort_by sort column", BLOCKING),
    ("group_by_key", _set_table(group_by_columns={"Region": ["Cost"]}), "s1", ["Region"],
     "group_by_columns key", BLOCKING),
    ("group_by_listed", _set_table(group_by_columns={"Region": ["Cost"]}), "s1", ["Cost"],
     "group_by_columns listed column", BLOCKING),
    ("model_column_types", lambda p: None, "s1", ["Cost"], "model table 'Sales' column_types", REMAP),
    ("store_column_types", lambda p: None, "s1", ["Cost"], "store.column_types", REMAP),
    ("column_summarizations", _set_table(column_summarizations={"Sales": "sum"}), "s1", ["Sales"],
     "column_summarizations", REMAP),
    ("hidden_columns", _set_table(hidden_columns=["Cost"]), "s1", ["Cost"], "hidden_columns", REMAP),
]


@pytest.mark.parametrize(
    "change,table_id,columns,fragment,kind",
    [pytest.param(*row[1:], id=row[0]) for row in LOCATIONS],
)
def test_reference_location(change, table_id, columns, fragment, kind) -> None:
    project = base_project()
    change(project)
    validate_project(copy.deepcopy(project))  # a valid project today (the real validator)
    found = [ref for ref in find_column_references(project, table_id, columns) if fragment in ref.location]
    assert len(found) == 1, f"expected one reference at {fragment!r}, got {find_column_references(project, table_id, columns)}"
    assert found[0].kind == kind
    assert columns[0] in found[0].detail


def test_validator_accepts_references_to_missing_columns_today() -> None:
    # The reason the kernel exists: the validator does not check these, so a project that names a
    # removed column still validates.
    project = base_project()
    _table(project).update(key_column="Gone", column_sort_by={"Gone": "Gone2"})
    _page(project).update(visuals=[_visual(fields={"Axis": ["Gone"]})])
    validate_project(project)
    assert [r.location for r in blocking_references(project, "s1", ["Gone"])] != []


def test_unreferenced_column_has_no_blocking_reference() -> None:
    project = base_project()
    assert find_column_references(project, "s1", ["Cost"], kinds=(BLOCKING,)) == []
    assert blocking_references(project, "s1", ["Cost"]) == []
    kinds = {ref.kind for ref in find_column_references(project, "s1", ["Cost"])}
    assert kinds == {REMAP}


def test_column_that_is_nowhere_returns_empty() -> None:
    assert find_column_references(base_project(), "s1", ["NoSuchColumn"]) == []


def test_other_table_columns_are_not_references() -> None:
    project = base_project()
    _add_relationship(project)
    _add_measure("SUM(Regions[Boss])")(project)
    assert blocking_references(project, "s1", ["Boss"]) == []
    # Region is joined on both tables; each table sees only its own side.
    assert [r.location for r in blocking_references(project, "s1", ["Region"])] == [
        "relationship 'r1' from_column"
    ]
    assert [r.location for r in blocking_references(project, "s2", ["Region"])] == [
        "relationship 'r1' to_column"
    ]


def test_qualified_measure_reference_to_another_table_is_not_a_reference() -> None:
    project = base_project()
    _add_measure("SUM(Regions[Region]) + 1")(project)
    validate_project(copy.deepcopy(project))
    assert blocking_references(project, "s1", ["Region"]) == []
    assert len(blocking_references(project, "s2", ["Region"])) == 1


def test_matching_ignores_case() -> None:
    project = base_project()
    _add_measure("SUM(Sales[sales])")(project)
    _page(project).update(visuals=[_visual(fields={"Axis": ["region"]})])
    _table(project).update(key_column="QTY")
    assert len(blocking_references(project, "s1", ["SALES"])) == 1
    assert len(blocking_references(project, "s1", ["REGION"])) == 1
    assert len(blocking_references(project, "s1", ["qty"])) == 1


def test_a_column_sharing_only_a_prefix_is_not_a_reference() -> None:
    project = base_project()
    _add_measure("SUM(Sales[Sales])")(project)
    _page(project).update(
        visuals=[_visual(fields={"Axis": ["Sales"]}, field_aggregations={"Sales": "sum"})],
        filters=[_filter("Sales")],
    )
    _table(project).update(key_column="Sales", column_sort_by={"Sales": "Sales"})
    assert find_column_references(project, "s1", ["Sal"]) == []
    assert find_column_references(project, "s1", ["Sales2"]) == []
    assert find_column_references(project, "s1", ["ales"]) == []


def test_visual_bound_to_another_table_or_a_measure_is_not_a_reference() -> None:
    project = base_project()
    _page(project).update(visuals=[
        _visual(table_id="s2", fields={"Axis": ["Region"]}, field_aggregations={"Region": "count"}),
    ])
    assert blocking_references(project, "s1", ["Region"]) == []
    assert len(blocking_references(project, "s2", ["Region"])) == 2
    _page(project).update(visuals=[_visual(fields={"Values": ["__dax_measure__:Region"]},
                                           field_aggregations={"__dax_measure__:Region": "sum"})])
    assert blocking_references(project, "s1", ["Region"]) == []
    # A measure binding names a measure, never a column: even asking for that exact text finds nothing.
    assert blocking_references(project, "s1", ["__dax_measure__:Region"]) == []


def test_visual_text_field_without_a_table_counts_for_every_table() -> None:
    project = base_project()
    _page(project).update(visuals=[_visual(fields={"Axis": ["Region"]})])
    assert len(blocking_references(project, "s1", ["Region"])) == 1
    assert len(blocking_references(project, "s2", ["Region"])) == 1


def test_calculated_column_unqualified_reference_counts_only_in_its_own_table() -> None:
    project = base_project()
    project["model"]["tables"][1]["calculated_columns"] = [{"name": "Calc", "expression": "[Region] + 1"}]
    validate_project(copy.deepcopy(project))
    assert blocking_references(project, "s1", ["Region"]) == []
    assert len(blocking_references(project, "s2", ["Region"])) == 1


def test_unparsable_expression_is_searched_as_text() -> None:
    # An expression that cannot be parsed still counts as using a column named in its text (the
    # controller's conservative rule). The validator parses expressions, so this project is built
    # without it.
    project = base_project()
    project["model"]["measures"] = [{"name": "Broken", "expression": "SUM(Sales[Qty]"}]
    found = blocking_references(project, "s1", ["Qty"])
    assert len(found) == 1 and "could not be parsed" in found[0].detail
    assert blocking_references(project, "s1", ["Cost"]) == []


def test_older_relationship_label_is_read() -> None:
    project = base_project()
    project["model"]["relationships"] = [{"from": "Sales[Region]", "to": "Regions[Boss]"}]
    validate_project(copy.deepcopy(project))
    assert [r.location for r in blocking_references(project, "s1", ["Region"])] == [
        "relationship '' from"
    ]
    assert blocking_references(project, "s1", ["Boss"]) == []
    assert len(blocking_references(project, "s2", ["Boss"])) == 1


def test_several_columns_are_reported_each_with_its_own_location() -> None:
    project = base_project()
    _add_relationship(project)
    _table(project).update(key_column="Qty")
    refs = blocking_references(project, "s1", ["Region", "Qty", "Cost"])
    assert [(r.location, r.detail) for r in refs] == [
        ("relationship 'r1' from_column", "column 'Region'"),
        ("model table 'Sales' key_column", "column 'Qty'"),
    ]


def test_reference_is_a_frozen_value() -> None:
    ref = Reference("somewhere", "column 'a'")
    assert ref.kind == BLOCKING
    expect_raises(Exception, lambda: setattr(ref, "location", "elsewhere"))
    assert ref == Reference("somewhere", "column 'a'", BLOCKING)


# ------------------------------------------------------------------ dependent query sources

def _query(query_id: str, definition: dict[str, Any], steps: list[dict[str, Any]] | None = None
           ) -> Callable[[dict[str, Any]], None]:
    def change(project: dict[str, Any]) -> None:
        project["data_sources"].append({
            "id": query_id, "name": query_id.upper(), "kind": "query",
            "query_definition": definition, "transform_steps": steps or [],
        })
        project["model"]["tables"].append(
            {"id": query_id, "source_id": query_id, "name": query_id.upper(), "column_types": {}})
    return change


_REFERENCE_S1 = {"operation": "reference", "source_ids": ["s1"]}


def _merge(left: str, right: str, left_keys: list[str], right_keys: list[str]) -> dict[str, Any]:
    return {"operation": "merge", "source_ids": [left, right], "left_keys": left_keys,
            "right_keys": right_keys, "join_kind": "inner", "right_name": "R"}


def _step_query(*steps: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    return _query("q1", _REFERENCE_S1, list(steps))


_CALC_TABLE = {"operation": "calculated_table", "source_ids": ["s1"],
               "expression": "DISTINCT(Sales[Qty])", "source_table": "Sales"}

# (id, change, columns, fragment): table s1 is asked about; one reference at the fragment is expected.
QUERY_LOCATIONS: list[tuple[str, Callable[[dict[str, Any]], None], list[str], str]] = [
    ("merge_left_keys", _query("q1", _merge("s1", "s2", ["Qty"], ["Boss"])), ["Qty"], "merge left_keys"),
    ("merge_right_keys", _query("q1", _merge("s2", "s1", ["Boss"], ["Qty"])), ["Qty"], "merge right_keys"),
    ("calculated_table_expression", _query("q1", _CALC_TABLE), ["Qty"], "calculated table expression"),
    ("step_column", _step_query({"op": "trim_text", "column": "Qty"}), ["Qty"], "(trim_text) column"),
    ("step_columns", _step_query({"op": "keep_columns", "columns": ["Region", "Qty"]}), ["Qty"],
     "(keep_columns) columns"),
    ("step_attribute_column",
     _step_query({"op": "pivot_column", "attribute_column": "Region", "value_column": "Qty", "aggregation": "sum"}),
     ["Region"], "(pivot_column) attribute_column"),
    ("step_value_column",
     _step_query({"op": "pivot_column", "attribute_column": "Region", "value_column": "Qty", "aggregation": "sum"}),
     ["Qty"], "(pivot_column) value_column"),
    ("step_filter_clauses",
     _step_query({"op": "filter_rows_advanced",
                  "clauses": [{"column": "Qty", "operator": "equals", "value": "1", "join": "and"}]}),
     ["Qty"], "(filter_rows_advanced) clauses"),
    ("step_conditional_clauses",
     _step_query({"op": "conditional_column", "name": "Flag", "else_value": "n", "else_kind": "value",
                  "clauses": [{"column": "Qty", "operator": "equals", "test_value": "1",
                               "test_value_kind": "value", "output": "y", "output_kind": "value"}]}),
     ["Qty"], "(conditional_column) clauses"),
    ("step_sorts",
     _step_query({"op": "sort_rows_by_columns", "sorts": [{"column": "Qty", "direction": "asc"}]}),
     ["Qty"], "(sort_rows_by_columns) sorts"),
    ("step_group_by_columns",
     _step_query({"op": "group_by", "columns": ["Region"],
                  "aggregations": [{"operation": "sum", "column": "Qty", "new_name": "Total"}]}),
     ["Region"], "(group_by) columns"),
    ("step_group_by_aggregations",
     _step_query({"op": "group_by", "columns": ["Region"],
                  "aggregations": [{"operation": "sum", "column": "Qty", "new_name": "Total"}]}),
     ["Qty"], "(group_by) aggregations"),
    ("step_replace_error_pairs",
     _step_query({"op": "replace_error_values", "replacements": [["Qty", "0"]]}),
     ["Qty"], "(replace_error_values) replacements"),
    ("step_custom_column_expression",
     _step_query({"op": "add_custom_column", "name": "X", "expression": "[Qty] * 2"}),
     ["Qty"], "(add_custom_column) expression"),
    ("step_m_script_text",
     _step_query({"op": "m_script", "source_binding": "Prev",
                  "script": 'let Source = Prev in Table.RemoveColumns(Source, {"Qty"})'}),
     ["Qty"], "(m_script) script"),
    ("step_on_a_query_of_a_query",
     lambda p: (_query("q1", _REFERENCE_S1)(p),
                _query("q2", {"operation": "reference", "source_ids": ["q1"]},
                       [{"op": "trim_text", "column": "Qty"}])(p)),
     ["Qty"], "query source 'q2' step 1 (trim_text) column"),
    ("merge_of_a_query_of_the_table",
     lambda p: (_query("q1", _REFERENCE_S1)(p),
                _query("q2", _merge("q1", "s2", ["Qty"], ["Boss"]))(p)),
     ["Qty"], "query source 'q2' merge left_keys"),
]


@pytest.mark.parametrize(
    "change,columns,fragment",
    [pytest.param(*row[1:], id=row[0]) for row in QUERY_LOCATIONS],
)
def test_query_source_reference(change, columns, fragment) -> None:
    project = base_project()
    change(project)
    validate_project(copy.deepcopy(project))  # a valid project today (the real validator)
    found = [r for r in blocking_references(project, "s1", columns) if fragment in r.location]
    assert len(found) == 1, f"expected one reference at {fragment!r}, got {blocking_references(project, 's1', columns)}"
    assert found[0].kind == BLOCKING and columns[0] in found[0].detail
    # Removing or renaming the column is refused, naming the query.
    exc = expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", columns))
    assert "query source" in str(exc), str(exc)
    expect_raises(DerivedStateError, lambda: remap_after_rename(project, "s1", columns[0], "Renamed"))


def test_query_sources_that_do_not_use_the_column_are_not_references() -> None:
    project = base_project()
    _query("q1", _merge("s1", "s2", ["Qty"], ["Boss"]))(project)       # keys Qty and Boss only
    _query("q2", {"operation": "reference", "source_ids": ["s2"]},     # a query of the OTHER table
           [{"op": "trim_text", "column": "Qty"}])(project)
    _query("q3", {"operation": "append", "source_ids": ["s1", "s2"]})(project)
    _query("q4", {"operation": "calendar", "source_ids": [], "start_date": "2020-01-01",
                  "end_date": "2020-12-31"})(project)
    _query("q5", _REFERENCE_S1, [{"op": "add_custom_column", "name": "X", "expression": "[Qty2] + [MyQty]"}])(project)
    validate_project(copy.deepcopy(project))
    assert [r.location for r in blocking_references(project, "s1", ["Qty"])] == ["query source 'q1' merge left_keys"]
    assert blocking_references(project, "s1", ["Region", "Cost", "Day", "Sales"]) == []
    # Table s2 sees the merge's right key, the query of s2 and the append (no names: only the step).
    assert [r.location for r in blocking_references(project, "s2", ["Boss"])] == ["query source 'q1' merge right_keys"]
    assert [r.location for r in blocking_references(project, "s2", ["Qty"])] == [
        "query source 'q2' step 1 (trim_text) column"]


def test_query_step_matching_ignores_case_and_padding_and_uses_whole_words() -> None:
    project = base_project()
    _step_query({"op": "trim_text", "column": " QTY "},
                {"op": "add_custom_column", "name": "X", "expression": "[cost] + 1"})(project)
    validate_project(copy.deepcopy(project))
    assert len(blocking_references(project, "s1", ["qty"])) == 1
    assert len(blocking_references(project, "s1", ["Cost"])) == 1
    assert blocking_references(project, "s1", ["Cos", "Sal", "Qt"]) == []


def test_the_model_table_of_a_dependent_query_counts_as_the_same_table() -> None:
    # A column carried through a query keeps blocking when the QUERY's table is used elsewhere.
    project = base_project()
    _query("q1", _REFERENCE_S1)(project)
    project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "r9", "from": "Q1[Qty]", "to": "Regions[Boss]",
        "from_table_id": "q1", "from_column": "Qty", "to_table_id": "s2", "to_column": "Boss",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]
    project["model"]["measures"] = [{"name": "Total", "expression": "SUM(Q1[Cost])"}]
    _page(project).update(visuals=[_visual(table_id="q1", fields={"Axis": ["Day"]})])
    validate_project(copy.deepcopy(project))
    assert [r.location for r in blocking_references(project, "s1", ["Qty"])] == ["relationship 'r9' from_column"]
    assert [r.location for r in blocking_references(project, "s1", ["Cost"])] == ["measure 'Total'"]
    assert len(blocking_references(project, "s1", ["Day"])) == 1
    # The other table does not see them.
    assert blocking_references(project, "s2", ["Qty", "Cost", "Day"]) == []


def test_a_dependent_model_table_with_its_own_id_counts_as_the_same_table() -> None:
    # The model table of the query has an id that differs from the query source id.
    project = base_project()
    _query("q1", _REFERENCE_S1)(project)
    project["model"]["tables"][-1]["id"] = "t_q1"
    project["model"]["relationships"] = [{
        "relationship_version": 1, "id": "r8", "from": "Q1[Cost]", "to": "Regions[Boss]",
        "from_table_id": "t_q1", "from_column": "Cost", "to_table_id": "s2", "to_column": "Boss",
        "cardinality": "many_to_one", "cross_filter_direction": "single", "is_active": True,
    }]
    _page(project).update(filters=[{**_filter("Day"), "table_id": "t_q1"}])
    validate_project(copy.deepcopy(project))
    assert [r.location for r in blocking_references(project, "s1", ["Cost"])] == ["relationship 'r8' from_column"]
    assert [r.location for r in blocking_references(project, "s1", ["Day"])] == ["page 'Overview' page filter column"]


# ------------------------------------------------------------------ remap

def test_remap_after_remove_drops_bookkeeping_keys_and_leaves_the_original() -> None:
    project = base_project()
    _table(project).update(column_summarizations={"Cost": "sum", "Sales": "sum"}, hidden_columns=["cost", "Day"])
    before = copy.deepcopy(project)
    result = remap_after_remove(project, "s1", ["cost"])
    assert project == before, "the input project was changed"
    assert "Cost" not in _table(result)["column_types"]
    assert "Cost" not in result["data_sources"][0]["store"]["column_types"]
    assert _table(result)["column_summarizations"] == {"Sales": "sum"}
    assert _table(result)["hidden_columns"] == ["Day"]
    assert "Cost" in project["model"]["tables"][0]["column_types"]
    # Other keys and the other table stay.
    assert _table(result)["column_types"]["Sales"] == "decimal_number"
    assert result["model"]["tables"][1] == project["model"]["tables"][1]
    assert result["data_sources"][1] == project["data_sources"][1]
    assert find_column_references(result, "s1", ["Cost"]) == []
    validate_project(result)


def test_remap_after_remove_raises_naming_the_first_location() -> None:
    project = base_project()
    _add_relationship(project)
    _add_measure("SUM(Sales[Region])")(project)
    exc = expect_raises(DerivedStateError, lambda: remap_after_remove(project, "s1", ["Region"]))
    assert "relationship 'r1' from_column" in str(exc) and "Region" in str(exc), str(exc)


def test_remap_after_remove_refuses_each_blocking_location() -> None:
    for location in LOCATIONS:
        name, change, table_id, columns, _fragment, kind = location
        if kind != BLOCKING:
            continue
        project = base_project()
        change(project)
        expect_raises(DerivedStateError, lambda: remap_after_remove(project, table_id, columns))
        expect_raises(DerivedStateError, lambda: remap_after_rename(project, table_id, columns[0], "Renamed"))


def test_remap_after_rename_renames_keys_in_place() -> None:
    project = base_project()
    _table(project).update(column_summarizations={"Cost": "sum", "Sales": "average"}, hidden_columns=["Cost"])
    before = copy.deepcopy(project)
    result = remap_after_rename(project, "s1", "cost", "Price")
    assert project == before, "the input project was changed"
    assert list(_table(result)["column_types"]) == ["Region", "Sales", "Day", "Qty", "Price"]
    assert _table(result)["column_types"]["Price"] == "decimal_number"
    assert list(result["data_sources"][0]["store"]["column_types"]) == ["Region", "Sales", "Day", "Qty", "Price"]
    assert _table(result)["column_summarizations"] == {"Price": "sum", "Sales": "average"}
    assert _table(result)["hidden_columns"] == ["Price"]
    assert result["model"]["tables"][1] == project["model"]["tables"][1]
    validate_project(result)


def test_rename_refuses_a_name_that_collides_under_ascii_case_folding() -> None:
    project = base_project()
    for taken in ("Sales", "SALES", "sales"):
        exc = expect_raises(DerivedStateError, lambda taken=taken: remap_after_rename(project, "s1", "Qty", taken))
        assert "Sales" in str(exc), str(exc)


def test_rename_collision_with_a_calculated_column_name() -> None:
    project = base_project()
    _add_calc("Sales[Sales] + 1")(project)
    expect_raises(DerivedStateError, lambda: remap_after_rename(project, "s1", "Cost", "CALC"))


def test_rename_collision_uses_ascii_folding_only() -> None:
    # The store folds ASCII letters only, so "É" and "é" are two different names.
    project = base_project()
    project["data_sources"][0]["store"]["headers"] = ["Region", "Sales", "Day", "Qty", "é"]
    project["data_sources"][0]["store"]["column_types"] = {h: "Text" for h in project["data_sources"][0]["store"]["headers"]}
    validate_project(copy.deepcopy(project))
    try:
        result = remap_after_rename(project, "s1", "Qty", "É")
    except DerivedStateError as exc:
        raise AssertionError(f"a name that differs under ASCII folding was refused: {exc}")
    assert "É" in result["data_sources"][0]["store"]["column_types"]


def test_rename_only_changing_the_case_of_the_same_column_is_allowed() -> None:
    result = remap_after_rename(base_project(), "s1", "Qty", "QTY")
    assert "QTY" in _table(result)["column_types"] and "Qty" not in _table(result)["column_types"]


def test_rename_to_an_empty_name_is_refused() -> None:
    for bad in ("", "   ", None):
        expect_raises(DerivedStateError, lambda bad=bad: remap_after_rename(base_project(), "s1", "Qty", bad))


def test_rename_with_a_padded_new_name_stores_the_stripped_name() -> None:
    # The engine strips the new name, so the stored name must be the stripped one.
    result = remap_after_rename(base_project(), "s1", "Qty", "  Count \t")
    assert list(_table(result)["column_types"]) == ["Region", "Sales", "Day", "Count", "Cost"]
    assert list(result["data_sources"][0]["store"]["column_types"]) == ["Region", "Sales", "Day", "Count", "Cost"]
    validate_project(result)


def test_rename_collision_check_uses_the_stripped_new_name() -> None:
    for padded in (" Sales", "sales  ", "\tSALES\t"):
        exc = expect_raises(DerivedStateError, lambda padded=padded: remap_after_rename(base_project(), "s1", "Qty", padded))
        assert "'Sales'" in str(exc), str(exc)
    # A name that is only padding is empty once stripped.
    expect_raises(DerivedStateError, lambda: remap_after_rename(base_project(), "s1", "Qty", " \t "))


def _record_first(project: dict[str, Any], step: dict[str, Any], headers: list[str]) -> dict[str, Any]:
    """The order E1a-1 uses: rebuild the store record, then remap the bookkeeping maps."""
    record = build_derived_record(
        project["data_sources"][0]["store"], step=step, new_table="src_s1_g1_d1",
        new_headers=headers, new_physical_types=["text"] * len(headers), new_row_count=10)
    moved = copy.deepcopy(project)
    moved["data_sources"][0]["store"] = record
    if step["op"] == "remove_column":
        return remap_after_remove(moved, "s1", [step["column"]])
    return remap_after_rename(moved, "s1", step["column"], step["new_name"])


def _remap_first(project: dict[str, Any], step: dict[str, Any], headers: list[str]) -> dict[str, Any]:
    remapped = (
        remap_after_remove(project, "s1", [step["column"]]) if step["op"] == "remove_column"
        else remap_after_rename(project, "s1", step["column"], step["new_name"]))
    remapped["data_sources"][0]["store"] = build_derived_record(
        remapped["data_sources"][0]["store"], step=step, new_table="src_s1_g1_d1",
        new_headers=headers, new_physical_types=["text"] * len(headers), new_row_count=10)
    return remapped


def test_record_first_then_remap_leaves_correct_keys_after_a_remove() -> None:
    project = base_project()
    step = {"op": "remove_column", "column": "Cost"}
    headers = [h for h in HEADERS if h != "Cost"]
    result = _record_first(project, step, headers)
    record = result["data_sources"][0]["store"]
    assert record["headers"] == headers and record["table"] == "src_s1_g1_d1"
    assert list(record["column_types"]) == headers
    assert list(_table(result)["column_types"]) == headers
    assert record["derived"]["raw_headers"] == HEADERS and record["derived"]["steps"] == [step]
    assert result == _remap_first(project, step, headers), "the two orders give different projects"
    validate_project(result)


def test_record_first_then_remap_leaves_correct_keys_after_a_rename() -> None:
    project = base_project()
    _table(project).update(column_summarizations={"Qty": "sum"})
    step = {"op": "rename_column", "column": "Qty", "new_name": "Count"}
    headers = ["Region", "Sales", "Day", "Count", "Cost"]
    try:
        result = _record_first(project, step, headers)
    except DerivedStateError as exc:
        raise AssertionError(f"the record-first order was refused: {exc}")
    record = result["data_sources"][0]["store"]
    assert record["headers"] == headers
    assert list(record["column_types"]) == headers
    assert list(_table(result)["column_types"]) == headers
    assert _table(result)["column_summarizations"] == {"Count": "sum"}
    assert record["derived"]["raw_headers"] == HEADERS
    assert result == _remap_first(project, step, headers), "the two orders give different projects"
    validate_project(result)


def test_record_first_order_still_refuses_a_real_name_clash() -> None:
    # Headers already hold the new name once (the renamed column); a SECOND column with that name is a clash.
    project = base_project()
    step = {"op": "rename_column", "column": "Qty", "new_name": "Sales"}
    expect_raises(DerivedStateError, lambda: _record_first(project, step, ["Region", "Sales", "Day", "Sales", "Cost"]))
    expect_raises(DerivedStateError, lambda: _remap_first(project, step, ["Region", "Sales", "Day", "Sales", "Cost"]))


# ------------------------------------------------------------------ keep_tables

def test_keep_tables_without_derived() -> None:
    assert keep_tables(base_project()) == ["src_s1_g1", "src_s2_g1"]


def test_keep_tables_adds_the_raw_table_of_a_derived_source_once() -> None:
    project = base_project()
    project["data_sources"][0]["store"] = build_derived_record(
        project["data_sources"][0]["store"], step={"op": "remove_column", "column": "Cost"},
        new_table="src_s1_g1_d1", new_headers=HEADERS[:-1], new_physical_types=["text"] * 4, new_row_count=10)
    assert keep_tables(project) == ["src_s1_g1_d1", "src_s1_g1", "src_s2_g1"]
    project["data_sources"][1]["store"]["derived"] = {"raw_table": "src_s1_g1"}  # a duplicate name
    assert keep_tables(project).count("src_s1_g1") == 1


def test_keep_tables_ignores_sources_without_a_store_and_keeps_original_case() -> None:
    project = base_project()
    project["data_sources"].append({"id": "i1", "name": "Inline", "kind": "inline"})
    project["data_sources"][0]["store"]["table"] = "Src_S1_G1"
    assert keep_tables(project) == ["Src_S1_G1", "src_s2_g1"]
    assert keep_tables({"data_sources": []}) == []


# ------------------------------------------------------------------ name allocator

def test_first_derived_name_uses_the_given_generation() -> None:
    assert next_derived_table_name("s1", ["src_s1_g1"], generation=1) == "src_s1_g1_d1"
    # The generation is never guessed from the table names: g3 exists, the record says 1.
    assert next_derived_table_name("s1", ["src_s1_g1", "src_s1_g3"], generation=1) == "src_s1_g1_d1"
    assert next_derived_table_name("s1", ["src_s1_g1", "src_s1_g3"], generation=3) == "src_s1_g3_d1"
    assert next_derived_table_name("s1", [], generation=2) == "src_s1_g2_d1"


def test_generation_is_a_required_argument() -> None:
    expect_raises(TypeError, lambda: next_derived_table_name("s1", ["src_s1_g1"]))  # type: ignore[call-arg]


def test_next_name_is_one_above_the_highest_existing_derived_number() -> None:
    existing = ["src_s1_g1", "src_s1_g1_d1", "src_s1_g1_d7", "src_s1_g1_d3"]
    assert next_derived_table_name("s1", existing, generation=1) == "src_s1_g1_d8"


def test_next_name_ignores_strays_that_do_not_match_exactly() -> None:
    existing = ["src_s1_g1", "src_s1_g1_dx", "src_s1_g1_d", "src_s1_g1_d2_bak", "src_s1_g1_d-5",
                "src_s1_g1_d٣", "src_s10_g1_d9", "src_s1_g1x_d9", "tmp_src_s1_g1_d9", "src_s1_g1_D"]
    assert next_derived_table_name("s1", existing, generation=1) == "src_s1_g1_d1"


def test_next_name_compares_without_case() -> None:
    existing = ["SRC_S1_G1", "Src_S1_G1_D4"]
    assert next_derived_table_name("s1", existing, generation=1) == "src_s1_g1_d5"
    assert next_derived_table_name("S1", existing, generation=1) == "src_s1_g1_d5"


def test_next_name_counts_only_the_given_generation_and_source() -> None:
    existing = ["src_s1_g1", "src_s1_g1_d6", "src_s1_g2", "src_s2_g2_d9"]
    assert next_derived_table_name("s1", existing, generation=2) == "src_s1_g2_d1"
    assert next_derived_table_name("s1", existing, generation=1) == "src_s1_g1_d7"
    assert next_derived_table_name("s2", ["src_s2_g2", "src_s2_g2_d9"], generation=2) == "src_s2_g2_d10"


def test_next_name_sanitises_the_source_id_like_the_store() -> None:
    assert next_derived_table_name("A-b c", ["src_a_b_c_g4"], generation=4) == "src_a_b_c_g4_d1"
    assert next_derived_table_name("a-b c", ["src_a_b_c_g4"], generation=4) == ProjectStore.table_name("a-b c", 4) + "_d1"


def test_next_name_refuses_a_bad_source_id_or_generation() -> None:
    expect_raises(DerivedStateError, lambda: next_derived_table_name("", ["src_s1_g1"], generation=1))
    expect_raises(DerivedStateError, lambda: next_derived_table_name("s1", [], generation=-1))
    expect_raises(DerivedStateError, lambda: next_derived_table_name("s1", [], generation="1"))  # type: ignore[arg-type]
    expect_raises(DerivedStateError, lambda: next_derived_table_name("s1", [], generation=True))  # type: ignore[arg-type]


def test_derived_names_never_move_the_reload_generation_counter() -> None:
    # The reload computes the next generation from the table names with exactly this loop
    # (StudioController.reloadLargeTable); a derived name must not count as a generation.
    def reload_generation(source_id: str, tables: list[str], store_generation: int) -> int:
        sanitized_id = "".join(
            c if ("a" <= c <= "z" or "0" <= c <= "9" or c == "_") else "_" for c in source_id.lower()
        )
        prefix = f"src_{sanitized_id}_g"
        highest = 0
        for tbl in tables:
            tbl_lower = tbl.lower()
            if tbl_lower.startswith(prefix):
                suffix = tbl_lower[len(prefix):]
                if suffix.isdigit():
                    highest = max(highest, int(suffix))
        return max(store_generation, highest) + 1

    tables = ["src_s1_g2"]
    assert reload_generation("s1", tables, 2) == 3
    for _ in range(4):
        tables.append(next_derived_table_name("s1", tables, generation=2))
    assert tables[-1] == "src_s1_g2_d4"
    assert reload_generation("s1", tables, 2) == 3
    assert reload_generation("s1", tables + ["src_s1_g3"], 2) == 4


# ------------------------------------------------------------------ build_derived_record

def test_first_derive_records_the_raw_table_and_the_step() -> None:
    record = _store_record("src_s1_g1", HEADERS)
    record["physical_types"] = ["text", "decimal", "datetime", "whole", "decimal"]
    before = copy.deepcopy(record)
    step = {"op": "remove_column", "column": "Cost"}
    new = build_derived_record(record, step=step, new_table="src_s1_g1_d1", new_headers=HEADERS[:-1],
                               new_physical_types=["text", "decimal", "datetime", "whole"], new_row_count=9)
    assert record == before, "the previous record was changed"
    assert new["table"] == "src_s1_g1_d1"
    assert new["headers"] == HEADERS[:-1]
    assert new["physical_types"] == ["text", "decimal", "datetime", "whole"]
    assert new["row_count"] == 9
    assert new["derived"] == {
        "raw_table": "src_s1_g1", "raw_headers": HEADERS,
        "raw_physical_types": ["text", "decimal", "datetime", "whole", "decimal"],
        "raw_row_count": 10, "steps": [step],
    }
    # Every other field is carried over unchanged and no field lives outside the store record.
    assert {k: v for k, v in new.items() if k not in {"table", "headers", "physical_types", "row_count", "derived"}} == \
        {k: v for k, v in record.items() if k not in {"table", "headers", "physical_types", "row_count"}}
    step["column"] = "changed"
    assert new["derived"]["steps"][0]["column"] == "Cost", "the record shares the step object"


def test_second_derive_keeps_the_raw_fields_and_appends_the_step() -> None:
    first = build_derived_record(
        _store_record("src_s1_g1", HEADERS), step={"op": "remove_column", "column": "Cost"},
        new_table="src_s1_g1_d1", new_headers=HEADERS[:-1], new_physical_types=["text"] * 4, new_row_count=10)
    before = copy.deepcopy(first)
    second_step = {"op": "rename_column", "column": "Qty", "new_name": "Count"}
    second = build_derived_record(
        first, step=second_step, new_table="src_s1_g1_d2", new_headers=["Region", "Sales", "Day", "Count"],
        new_physical_types=["text"] * 4, new_row_count=10)
    assert first == before, "the previous record was changed"
    assert second["table"] == "src_s1_g1_d2"
    assert second["derived"]["raw_table"] == "src_s1_g1"
    assert second["derived"]["raw_headers"] == HEADERS
    assert second["derived"]["steps"] == [{"op": "remove_column", "column": "Cost"}, second_step]
    assert first["derived"]["steps"] == [{"op": "remove_column", "column": "Cost"}]


def test_built_record_goes_through_the_real_validator() -> None:
    project = base_project()
    project["data_sources"][0]["store"] = build_derived_record(
        project["data_sources"][0]["store"], step={"op": "remove_column", "column": "Cost"},
        new_table="src_s1_g1_d1", new_headers=HEADERS[:-1], new_physical_types=["text"] * 4, new_row_count=10)
    # store.column_types still has Cost until the remap runs; the validator does not mind.
    validated = validate_project(remap_after_remove(project, "s1", ["Cost"]))
    assert validated["data_sources"][0]["store"]["derived"]["raw_table"] == "src_s1_g1"
    assert validated["data_sources"][0]["store"]["table"] == "src_s1_g1_d1"


def test_build_refuses_bad_steps_and_arrow_typed_records() -> None:
    record = _store_record("src_s1_g1", HEADERS)
    common = dict(new_table="src_s1_g1_d1", new_headers=HEADERS, new_physical_types=["text"] * 5, new_row_count=1)
    for step in ({"op": "sort_rows"}, {"op": "remove_column"}, {"op": "remove_column", "column": "a", "x": 1}, "x"):
        expect_raises(DerivedStateError, lambda step=step: build_derived_record(record, step=step, **common))
    expect_raises(DerivedStateError, lambda: build_derived_record(
        record, step={"op": "remove_column", "column": "Cost"}, new_table="d", new_headers=["a"],
        new_physical_types=[], new_row_count=1))
    arrow = dict(record, source_arrow_types=["string"] * 5)
    expect_raises(DerivedStateError, lambda: build_derived_record(
        arrow, step={"op": "remove_column", "column": "Cost"}, **common))


# ------------------------------------------------------------------ the module has no Qt

def test_module_runs_without_qt() -> None:
    # Load the module file in a fresh interpreter where any PySide6 import fails, and run every
    # kernel function (including the expression reader) so a hidden Qt import would be hit.
    code = r"""
import importlib.abc, importlib.util, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("PySide6", "shiboken6"):
            raise ImportError("Qt is blocked: " + name)
sys.meta_path.insert(0, Block())
sys.path.insert(0, sys.argv[2])
spec = importlib.util.spec_from_file_location("derived_state_alone", sys.argv[1])
module = importlib.util.module_from_spec(spec)
sys.modules["derived_state_alone"] = module
spec.loader.exec_module(module)
project = {
    "data_sources": [{"id": "s1", "store": {"table": "src_s1_g1", "headers": ["a", "b"], "column_types": {"a": "x"}}}],
    "model": {"tables": [{"id": "s1", "name": "T", "column_types": {"a": "text"}}],
              "measures": [{"name": "M", "expression": "SUM(T[a])"}], "relationships": []},
    "report": {"pages": [], "filters": []},
}
assert [r.kind for r in module.find_column_references(project, "s1", ["a"])] == ["blocking", "remap", "remap"]
assert module.next_derived_table_name("s1", ["src_s1_g1"], generation=1) == "src_s1_g1_d1"
assert module.keep_tables(project) == ["src_s1_g1"]
assert module.remap_after_remove(project, "s1", ["b"])["model"]["tables"][0]["column_types"] == {"a": "text"}
print("NO-QT-OK")
"""
    from analytics_studio.store import derived_state

    repo_root = str(Path(derived_state.__file__).resolve().parents[2])
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, derived_state.__file__, repo_root],
        capture_output=True, text=True, timeout=120,
        env={"ANALYTICS_STUDIO_NO_REAP": "1"},
    )
    assert "NO-QT-OK" in done.stdout, f"stdout={done.stdout!r} stderr={done.stderr[-800:]!r}"


# ------------------------------------------------------------------ kernel end to end on a real store

def _make_raw(tmp_path) -> tuple[ProjectStore, str]:
    store = ProjectStore.open_unsaved(str(tmp_path))
    raw = ProjectStore.table_name("s1", 1)
    store.store.create_table(raw, [("Region", "text"), ("Qty", "whole"), ("Note", "text")])
    store.store.append_rows(raw, [["east", 1, "a"], ["west", 2, "b"], ["north", 3, "c"], ["south", 4, "d"]])
    return store, raw


def _derive(ps: ProjectStore, source_table: str, headers: list[str], step: dict[str, Any], new_name: str):
    plan = pq_plan.plan_step(source_table, headers, step)
    assert isinstance(plan, pq_plan.PlanSql), plan
    ps.store.create_table_as_select(new_name, plan.select_sql, expected_headers=plan.out_headers)
    columns = ps.store.columns(new_name)
    return [name for name, _ in columns], [kind for _, kind in columns], ps.store.row_count(new_name)


def test_kernel_end_to_end_on_a_real_store(tmp_path) -> None:
    ps, raw = _make_raw(tmp_path)
    try:
        raw_columns = ps.store.columns(raw)
        record = {
            **_store_record(raw, [n for n, _ in raw_columns]),
            "physical_types": [k for _, k in raw_columns], "row_count": 4,
        }
        project = new_project("end to end")
        project["data_sources"] = [{"id": "s1", "name": "T", "kind": "csv", "path": "t.csv", "store": record}]
        project["model"]["tables"] = [{"id": "s1", "source_id": "s1", "name": "T",
                                       "column_types": {"Region": "text", "Qty": "whole_number", "Note": "text"}}]
        validate_project(project)

        # First derive: remove Note.
        d1_name = next_derived_table_name("s1", ps.call(lambda s: s.table_names()), generation=1)
        assert d1_name == "src_s1_g1_d1"
        step1 = {"op": "remove_column", "column": "Note"}
        headers, types, rows = _derive(ps, raw, ["Region", "Qty", "Note"], step1, d1_name)
        assert (headers, rows) == (["Region", "Qty"], 4)
        assert find_column_references(project, "s1", ["Note"], kinds=(BLOCKING,)) == []
        project = remap_after_remove(project, "s1", ["Note"])
        project["data_sources"][0]["store"] = build_derived_record(
            project["data_sources"][0]["store"], step=step1, new_table=d1_name,
            new_headers=headers, new_physical_types=types, new_row_count=rows)
        project = validate_project(project)
        store_record = project["data_sources"][0]["store"]
        ps.validate_table(store_record["table"], store_record["headers"], store_record["physical_types"], store_record["row_count"])
        derived = store_record["derived"]
        ps.validate_table(derived["raw_table"], derived["raw_headers"], derived["raw_physical_types"], derived["raw_row_count"])
        assert sorted(keep_tables(project)) == sorted([d1_name, raw])

        # A stray derived table (a crashed run) is in the store; the second derive skips past d1 and d2... d9.
        ps.store.create_table("src_s1_g1_d9", [("x", "text")])
        d2_name = next_derived_table_name("s1", ps.call(lambda s: s.table_names()), generation=1)
        assert d2_name == "src_s1_g1_d10"
        step2 = {"op": "rename_column", "column": "Qty", "new_name": "Count"}
        headers2, types2, rows2 = _derive(ps, d1_name, headers, step2, d2_name)
        assert headers2 == ["Region", "Count"]
        project = remap_after_rename(project, "s1", "Qty", "Count")
        project["data_sources"][0]["store"] = build_derived_record(
            project["data_sources"][0]["store"], step=step2, new_table=d2_name,
            new_headers=headers2, new_physical_types=types2, new_row_count=rows2)
        project = validate_project(project)
        assert project["data_sources"][0]["store"]["derived"]["steps"] == [step1, step2]
        assert project["data_sources"][0]["store"]["derived"]["raw_headers"] == ["Region", "Qty", "Note"]

        # A save-shaped round trip, then the open-time checks on both tables.
        import json
        reopened = validate_project(json.loads(json.dumps(project)))
        record2 = reopened["data_sources"][0]["store"]
        ps.validate_table(record2["table"], record2["headers"], record2["physical_types"], record2["row_count"])
        raw_part = record2["derived"]
        ps.validate_table(raw_part["raw_table"], raw_part["raw_headers"], raw_part["raw_physical_types"], raw_part["raw_row_count"])

        # Reclaim: the raw table and the current derived table stay; d1 (old) and d9 (stray) go.
        ps.store.create_table("scratch_not_ours", [("x", "text")])
        dropped = ps.drop_unreferenced(keep=keep_tables(reopened))
        assert sorted(dropped) == ["src_s1_g1_d1", "src_s1_g1_d9"]
        remaining = sorted(ps.call(lambda s: s.table_names()))
        assert remaining == sorted([raw, d2_name, "scratch_not_ours"])
        ps.validate_table(record2["table"], record2["headers"], record2["physical_types"], record2["row_count"])
        ps.validate_table(raw_part["raw_table"], raw_part["raw_headers"], raw_part["raw_physical_types"], raw_part["raw_row_count"])
        # After the reclaim the next name still moves past the highest d number that is left.
        assert next_derived_table_name("s1", remaining, generation=1) == "src_s1_g1_d11"
    finally:
        ps.shutdown()


def test_keeping_only_store_table_would_lose_the_raw_table(tmp_path) -> None:
    # Why keep_tables must include raw_table: a keep list of only store.table reclaims the raw table.
    ps, raw = _make_raw(tmp_path)
    try:
        headers, types, rows = _derive(ps, raw, ["Region", "Qty", "Note"],
                                       {"op": "remove_column", "column": "Note"}, "src_s1_g1_d1")
        project = base_project()
        project["data_sources"] = project["data_sources"][:1]
        project["data_sources"][0]["store"] = build_derived_record(
            {**_store_record(raw, ["Region", "Qty", "Note"]), "physical_types": ["text", "whole", "text"], "row_count": 4},
            step={"op": "remove_column", "column": "Note"}, new_table="src_s1_g1_d1",
            new_headers=headers, new_physical_types=types, new_row_count=rows)
        assert ps.drop_unreferenced(keep=keep_tables(project)) == []
        names = ps.call(lambda s: s.table_names())
        assert raw in names and "src_s1_g1_d1" in names
        assert ps.drop_unreferenced(keep=[project["data_sources"][0]["store"]["table"]]) == [raw]
    finally:
        ps.shutdown()


def test_open_time_check_catches_a_derived_record_with_wrong_columns_or_rows(tmp_path) -> None:
    ps, raw = _make_raw(tmp_path)
    try:
        headers, types, rows = _derive(ps, raw, ["Region", "Qty", "Note"],
                                       {"op": "remove_column", "column": "Note"}, "src_s1_g1_d1")
        ps.validate_table("src_s1_g1_d1", headers, types, rows)
        expect_raises(StoreError, lambda: ps.validate_table("src_s1_g1_d1", ["Region", "Qty", "Note"], ["text", "whole", "text"], rows))
        expect_raises(StoreError, lambda: ps.validate_table("src_s1_g1_d1", headers, types, rows + 1))
        expect_raises(StoreError, lambda: ps.validate_table("src_s1_g1_d2", headers, types, rows))
    finally:
        ps.shutdown()
