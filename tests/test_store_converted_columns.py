"""E2b-2b-1: converted_columns replays a step log and names the columns that hold converted cells.

Pure unit tests of the function on plain step dicts: no store, no controller.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.project import STORE_DERIVED_STEP_FIELDS
from analytics_studio.store.derived_state import converted_columns

TYPES = ["date", "datetime", "whole_number", "decimal_number", "boolean"]


def conv(column: str, kind: str) -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": kind}


def ren(column: str, new_name: str) -> dict[str, Any]:
    return {"op": "rename_column", "column": column, "new_name": new_name}


def dup(column: str, new_name: str) -> dict[str, Any]:
    return {"op": "duplicate_column", "column": column, "new_name": new_name}


def rem(column: str) -> dict[str, Any]:
    return {"op": "remove_column", "column": column}


def keep(*columns: str) -> dict[str, Any]:
    return {"op": "keep_columns", "columns": list(columns)}


# ----------------------------------------------------------------------------- bad input

BAD_SHAPES = {
    "empty log": ([], {}),
    "none": (None, {}),
    "a number": (5, {}),
    "a string": ("convert_type", {}),
    "a dict": ({"op": "convert_type", "column": "A", "type": "date"}, {}),
    "a set of names": ({"A", "B"}, {}),
    "a generator": ((s for s in [conv("A", "date")]), {}),
    "steps that are not dicts": ([None, 3, "x", ["op"], ("convert_type", "A", "date"), conv("A", "date")], {"A": "date"}),
    "convert without column": ([{"op": "convert_type", "type": "date"}], {}),
    "convert without type": ([{"op": "convert_type", "column": "A"}], {}),
    "convert with number column": ([{"op": "convert_type", "column": 5, "type": "date"}], {}),
    "convert with list type": ([{"op": "convert_type", "column": "A", "type": ["date"]}], {}),
    "convert with unhashable column": ([{"op": "convert_type", "column": ["A"], "type": "date"}], {}),
    "op is a list": ([{"op": ["convert_type"], "column": "A", "type": "date"}], {}),
    "op is missing": ([{"column": "A", "type": "date"}], {}),
    "rename without new_name": ([conv("A", "date"), {"op": "rename_column", "column": "A"}], {"A": "date"}),
    "rename with number new_name": ([conv("A", "date"), {"op": "rename_column", "column": "A", "new_name": 7}], {"A": "date"}),
    "rename with list column": ([conv("A", "date"), {"op": "rename_column", "column": ["A"], "new_name": "B"}], {"A": "date"}),
    "duplicate without new_name": ([conv("A", "date"), {"op": "duplicate_column", "column": "A"}], {"A": "date"}),
    "duplicate with none new_name": ([conv("A", "date"), {"op": "duplicate_column", "column": "A", "new_name": None}], {"A": "date"}),
    "remove without column": ([conv("A", "date"), {"op": "remove_column"}], {"A": "date"}),
    "remove with number column": ([conv("A", "date"), {"op": "remove_column", "column": 1}], {"A": "date"}),
    "keep without columns": ([conv("A", "date"), {"op": "keep_columns"}], {"A": "date"}),
    "keep with a string instead of a list": ([conv("A", "date"), {"op": "keep_columns", "columns": "B"}], {"A": "date"}),
    "keep with a tuple": ([conv("A", "date"), {"op": "keep_columns", "columns": ("B",)}], {"A": "date"}),
    "keep with a non-string name": ([conv("A", "date"), {"op": "keep_columns", "columns": ["A", 3]}], {"A": "date"}),
    "keep with a none name": ([conv("A", "date"), {"op": "keep_columns", "columns": [None]}], {"A": "date"}),
    "unknown op": ([conv("A", "date"), {"op": "explode_everything", "column": "A"}], {"A": "date"}),
}


@pytest.mark.parametrize("name", list(BAD_SHAPES))
def test_bad_shapes_never_raise_and_ignore_only_the_bad_step(name: str) -> None:
    steps, expected = BAD_SHAPES[name]
    try:
        result = converted_columns(steps)
    except Exception as error:  # the function must ignore bad steps, never raise
        raise AssertionError(f"converted_columns raised {type(error).__name__} for {name}: {error}") from error
    assert result == expected


# ----------------------------------------------------------------------------- convert

@pytest.mark.parametrize("kind", TYPES)
def test_each_of_the_five_types_sets_the_entry(kind: str) -> None:
    assert converted_columns([conv("Amount", kind)]) == {"Amount": kind}


def test_the_type_is_stored_as_written() -> None:
    assert converted_columns([conv("A", "Whole_Number")]) == {"A": "Whole_Number"}


def test_text_on_an_untracked_column_does_nothing() -> None:
    assert converted_columns([conv("A", "text")]) == {}
    assert converted_columns([conv("B", "date"), conv("A", "text")]) == {"B": "date"}


@pytest.mark.parametrize("kind", TYPES)
def test_text_on_a_tracked_column_keeps_it_and_sets_text(kind: str) -> None:
    assert converted_columns([conv("A", kind), conv("A", "text")]) == {"A": "text"}


def test_convert_again_overwrites_the_type_and_log_order_wins() -> None:
    assert converted_columns([conv("A", "date"), conv("A", "boolean")]) == {"A": "boolean"}
    assert converted_columns([conv("A", "boolean"), conv("A", "date")]) == {"A": "date"}
    assert converted_columns([conv("A", "date"), conv("A", "text"), conv("A", "whole_number")]) == {"A": "whole_number"}


def test_a_column_that_went_back_to_text_can_be_converted_again() -> None:
    assert converted_columns([conv("A", "date"), conv("A", "text"), conv("A", "text")]) == {"A": "text"}


# ----------------------------------------------------------------------------- rename

def test_rename_moves_the_entry_and_removes_the_old_key() -> None:
    result = converted_columns([conv("A", "date"), ren("A", "B")])
    assert result == {"B": "date"}
    assert "A" not in result


def test_rename_of_an_untracked_column_changes_nothing() -> None:
    assert converted_columns([conv("A", "date"), ren("X", "Y")]) == {"A": "date"}
    assert converted_columns([ren("A", "B")]) == {}


def test_rename_of_an_untracked_column_onto_a_tracked_name_leaves_the_target() -> None:
    assert converted_columns([conv("T", "decimal_number"), ren("U", "T")]) == {"T": "decimal_number"}


def test_rename_of_a_tracked_column_onto_a_tracked_name_replaces_the_target() -> None:
    assert converted_columns([conv("S", "date"), conv("T", "boolean"), ren("S", "T")]) == {"T": "date"}


def test_rename_chain() -> None:
    assert converted_columns([conv("a", "date"), ren("a", "b"), ren("b", "c")]) == {"c": "date"}


def test_rename_then_convert_on_the_new_name() -> None:
    assert converted_columns([conv("a", "date"), ren("a", "b"), conv("b", "boolean")]) == {"b": "boolean"}
    assert converted_columns([conv("a", "date"), ren("a", "b"), conv("b", "text")]) == {"b": "text"}
    assert converted_columns([conv("a", "date"), ren("a", "b"), conv("a", "boolean")]) == {"b": "date", "a": "boolean"}


def test_rename_to_the_same_name_keeps_the_entry() -> None:
    assert converted_columns([conv("a", "date"), ren("a", "a")]) == {"a": "date"}


# ----------------------------------------------------------------------------- duplicate

def test_duplicate_copies_and_keeps_the_old_key() -> None:
    assert converted_columns([conv("A", "date"), dup("A", "A copy")]) == {"A": "date", "A copy": "date"}


def test_duplicate_of_an_untracked_column_adds_nothing() -> None:
    assert converted_columns([dup("A", "A copy")]) == {}
    assert converted_columns([conv("B", "date"), dup("A", "A copy")]) == {"B": "date"}


def test_duplicate_then_remove_the_original_leaves_the_copy() -> None:
    assert converted_columns([conv("A", "boolean"), dup("A", "A2"), rem("A")]) == {"A2": "boolean"}


def test_the_copy_is_tracked_on_its_own() -> None:
    steps = [conv("A", "date"), dup("A", "A2"), conv("A2", "boolean")]
    assert converted_columns(steps) == {"A": "date", "A2": "boolean"}


# ----------------------------------------------------------------------------- remove

def test_remove_drops_the_entry() -> None:
    assert converted_columns([conv("A", "date"), conv("B", "boolean"), rem("A")]) == {"B": "boolean"}


def test_remove_of_an_untracked_or_missing_column_changes_nothing() -> None:
    assert converted_columns([conv("A", "date"), rem("Z")]) == {"A": "date"}
    assert converted_columns([rem("Z")]) == {}


def test_remove_then_a_later_convert_to_the_same_name_tracks_it_again() -> None:
    assert converted_columns([conv("A", "date"), rem("A"), conv("A", "boolean")]) == {"A": "boolean"}


def test_remove_then_text_convert_does_not_track() -> None:
    assert converted_columns([conv("A", "date"), rem("A"), conv("A", "text")]) == {}


# ----------------------------------------------------------------------------- keep

def test_keep_keeps_only_listed_tracked_names_and_drops_the_others() -> None:
    steps = [conv("A", "date"), conv("B", "boolean"), conv("C", "whole_number"), keep("A", "C")]
    assert converted_columns(steps) == {"A": "date", "C": "whole_number"}


def test_keep_names_not_in_the_table_or_untracked_add_nothing() -> None:
    steps = [conv("A", "date"), keep("A", "Untracked", "Missing")]
    assert converted_columns(steps) == {"A": "date"}
    assert converted_columns([keep("A", "B")]) == {}


def test_keep_with_an_empty_list_drops_everything() -> None:
    assert converted_columns([conv("A", "date"), keep()]) == {}


def test_keep_with_repeated_names_keeps_the_entry_once() -> None:
    assert converted_columns([conv("A", "date"), keep("A", "A")]) == {"A": "date"}


def test_keep_then_convert_tracks_again() -> None:
    assert converted_columns([conv("A", "date"), keep("B"), conv("A", "boolean")]) == {"A": "boolean"}


# ----------------------------------------------------------------------------- steps that change nothing

NO_CHANGE_STEPS = {
    "reorder_columns": {"op": "reorder_columns", "columns": ["B", "A"]},
    "keep_top_rows": {"op": "keep_top_rows", "count": 3},
    "remove_top_rows": {"op": "remove_top_rows", "count": 2},
    "filter_rows": {"op": "filter_rows", "column": "A", "operator": "equals", "value": "x"},
    "remove_duplicates": {"op": "remove_duplicates"},
    "remove_duplicates with columns": {"op": "remove_duplicates", "columns": ["A"]},
    "remove_blank_rows": {"op": "remove_blank_rows"},
    "trim_text": {"op": "trim_text", "column": "A"},
    "clean_text": {"op": "clean_text", "column": "A"},
    "replace_value": {"op": "replace_value", "column": "A", "value": "x", "replacement": "y"},
    "sort_rows": {"op": "sort_rows", "column": "A", "direction": "asc"},
    "fill_down": {"op": "fill_down", "columns": ["A"]},
    "fill_up": {"op": "fill_up", "columns": ["A"]},
}


def test_the_no_change_cases_cover_every_real_step_shape() -> None:
    covered = {step["op"] for step in NO_CHANGE_STEPS.values()}
    changing = {"convert_type", "rename_column", "duplicate_column", "remove_column", "keep_columns"}
    assert covered | changing == set(STORE_DERIVED_STEP_FIELDS)


@pytest.mark.parametrize("name", list(NO_CHANGE_STEPS))
def test_reorder_and_row_or_value_steps_change_nothing(name: str) -> None:
    step = NO_CHANGE_STEPS[name]
    assert converted_columns([step]) == {}
    assert converted_columns([conv("A", "date"), conv("B", "boolean"), step]) == {"A": "date", "B": "boolean"}
    assert converted_columns([step, conv("A", "date"), step]) == {"A": "date"}


# ----------------------------------------------------------------------------- exact names

def test_names_are_exact_and_distinct_keys() -> None:
    names = ["Amount", "amount", "AMOUNT", "Amount ", "É", "é"]
    steps = [conv(name, kind) for name, kind in zip(names, TYPES + ["date"])]
    result = converted_columns(steps)
    assert len(result) == 6
    assert result == dict(zip(names, TYPES + ["date"]))


def test_a_rename_or_remove_with_another_case_does_not_match() -> None:
    assert converted_columns([conv("Amount", "date"), ren("amount", "x")]) == {"Amount": "date"}
    assert converted_columns([conv("Amount", "date"), rem("AMOUNT")]) == {"Amount": "date"}
    assert converted_columns([conv("Amount", "date"), dup("Amount ", "x")]) == {"Amount": "date"}
    assert converted_columns([conv("É", "date"), rem("é")]) == {"É": "date"}
    assert converted_columns([conv("Amount", "date"), keep("amount")]) == {}
    assert converted_columns([conv("Amount", "date"), conv("amount", "text")]) == {"Amount": "date"}


# ----------------------------------------------------------------------------- purity

def test_the_input_is_not_changed() -> None:
    steps = [conv("A", "date"), dup("A", "B"), ren("B", "C"), keep("A", "C"), rem("A"), conv("C", "text"),
             {"op": "sort_rows", "column": "C", "direction": "asc"}, {"junk": 1}, None]
    before = copy.deepcopy(steps)
    converted_columns(steps)
    assert steps == before
    assert all(a is b or a == b for a, b in zip(steps, before))


def test_two_calls_return_equal_but_not_identical_dicts() -> None:
    steps = [conv("A", "date")]
    first = converted_columns(steps)
    second = converted_columns(steps)
    assert first == second == {"A": "date"}
    assert first is not second
    first["Z"] = "boolean"
    assert converted_columns(steps) == {"A": "date"}
    assert converted_columns([]) == {}


def test_empty_results_are_not_shared_either() -> None:
    first = converted_columns([])
    first["Z"] = "date"
    assert converted_columns([]) == {}
    assert converted_columns(None) == {}  # type: ignore[arg-type]
    assert converted_columns([]) is not converted_columns([])


def test_a_tuple_of_steps_works() -> None:
    assert converted_columns((conv("A", "date"), ren("A", "B"))) == {"B": "date"}


# ----------------------------------------------------------------------------- order

def test_order_matters_convert_then_remove_against_remove_then_convert() -> None:
    assert converted_columns([conv("A", "date"), rem("A")]) == {}
    assert converted_columns([rem("A"), conv("A", "date")]) == {"A": "date"}


def test_order_matters_rename_then_convert_against_convert_then_rename() -> None:
    assert converted_columns([ren("A", "B"), conv("A", "date")]) == {"A": "date"}
    assert converted_columns([conv("A", "date"), ren("A", "B")]) == {"B": "date"}


def test_order_matters_text_then_convert_against_convert_then_text() -> None:
    assert converted_columns([conv("A", "text"), conv("A", "date")]) == {"A": "date"}
    assert converted_columns([conv("A", "date"), conv("A", "text")]) == {"A": "text"}


def test_order_matters_keep_then_convert_against_convert_then_keep() -> None:
    assert converted_columns([keep("B"), conv("A", "date")]) == {"A": "date"}
    assert converted_columns([conv("A", "date"), keep("B")]) == {}


# ----------------------------------------------------------------------------- realistic log

def test_a_realistic_log_of_ten_mixed_steps() -> None:
    steps = [
        {"op": "remove_top_rows", "count": 2},                                         # 1 rows
        conv("Amount", "decimal_number"),                                              # 2 tracked: Amount
        conv("Date", "date"),                                                          # 3 tracked: Amount, Date
        ren("Amount", "Net"),                                                          # 4 Net, Date
        dup("Net", "Net copy"),                                                        # 5 Net, Date, Net copy
        {"op": "filter_rows", "column": "Net", "operator": "equals", "value": "1"},    # 6 rows
        conv("Flag", "text"),                                                          # 7 untracked text: nothing
        conv("Net copy", "text"),                                                      # 8 Net copy -> text
        rem("Date"),                                                                   # 9 Net, Net copy
        keep("Net", "Net copy", "Flag", "Region"),                                     # 10 keeps both
    ]
    assert len(steps) == 10
    assert converted_columns(steps) == {"Net": "decimal_number", "Net copy": "text"}
    assert converted_columns(steps[:5]) == {"Net": "decimal_number", "Date": "date", "Net copy": "decimal_number"}
    assert converted_columns(steps + [keep("Net copy")]) == {"Net copy": "text"}


# ----------------------------------------------------------------------------- fix pass 1 (Team-Thinker TASK 62)

def test_keep_matches_the_listed_names_exactly_not_after_stripping_or_collapsing_spaces() -> None:
    tracked = [conv("a", "date"), conv("a ", "boolean"), conv("x y", "whole_number"), conv("x  y", "decimal_number")]
    assert converted_columns(tracked + [keep("a ", "x  y")]) == {"a ": "boolean", "x  y": "decimal_number"}
    assert converted_columns(tracked + [keep("a", "x y")]) == {"a": "date", "x y": "whole_number"}
    assert converted_columns(tracked + [keep("a")]) == {"a": "date"}
    assert converted_columns(tracked + [keep(" a", "x   y")]) == {}


def test_a_partial_reorder_that_omits_tracked_columns_changes_nothing() -> None:
    tracked = [conv("a", "date"), conv("b", "boolean"), conv("c", "decimal_number")]
    expected = {"a": "date", "b": "boolean", "c": "decimal_number"}
    assert converted_columns(tracked + [{"op": "reorder_columns", "columns": ["c", "a"]}]) == expected
    assert converted_columns(tracked + [{"op": "reorder_columns", "columns": []}]) == expected
    assert converted_columns(tracked + [{"op": "reorder_columns", "columns": ["z"]}]) == expected


def test_a_full_reorder_changes_nothing() -> None:
    tracked = [conv("a", "date"), conv("b", "boolean"), conv("c", "decimal_number")]
    expected = {"a": "date", "b": "boolean", "c": "decimal_number"}
    assert converted_columns(tracked + [{"op": "reorder_columns", "columns": ["c", "b", "a"]}]) == expected


def test_rename_strips_the_new_name() -> None:
    assert converted_columns([conv("x", "date"), ren("x", " y ")]) == {"y": "date"}
    assert converted_columns([conv("x", "date"), ren("x", "\ty\n")]) == {"y": "date"}


def test_duplicate_strips_the_new_name() -> None:
    assert converted_columns([conv("x", "date"), dup("x", "z ")]) == {"x": "date", "z": "date"}
    assert converted_columns([conv("x", "date"), dup("x", " z")]) == {"x": "date", "z": "date"}


def test_a_stripped_new_name_is_used_by_later_steps() -> None:
    steps = [conv("x", "date"), ren("x", " y "), dup("y", " z "), rem("y")]
    assert converted_columns(steps) == {"z": "date"}


@pytest.mark.parametrize("blank", ["", " ", "   ", "\t\n"])
def test_a_rename_or_duplicate_with_a_blank_new_name_is_ignored(blank: str) -> None:
    assert converted_columns([conv("x", "date"), ren("x", blank)]) == {"x": "date"}
    assert converted_columns([conv("x", "date"), dup("x", blank)]) == {"x": "date"}


def test_keep_with_a_long_list_gives_the_right_result() -> None:
    count = 5000
    steps = [conv(f"col{i}", "date" if i % 2 else "boolean") for i in range(count)]
    listed = [f"col{i}" for i in range(0, count, 2)] + [f"other{i}" for i in range(count)]
    result = converted_columns(steps + [keep(*listed)])
    assert result == {f"col{i}": "boolean" for i in range(0, count, 2)}
    assert len(result) == 2500
