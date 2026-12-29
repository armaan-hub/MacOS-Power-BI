"""UX21.B1 OI-009: steps after an Any custom column work, or refuse in words. Expected values are plain Python on the
rows a = 1, 5 -> c = 2 (number), "x" (text)."""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.transformations import TransformationError, apply_transformations, is_cell_error

BASE = [
    {"op": "convert_type", "column": "a", "type": "whole_number"},
    {"op": "add_custom_column", "name": "c", "expression": 'if [a] > 1 then "x" else 2', "output_type": "any"},
]


def _run(step: dict) -> list[list]:
    source = ImportCandidate("inline", ["a"], [{"a": "1"}, {"a": "5"}], {}, [])
    result = apply_transformations(source, [*BASE, step])
    return [["Error" if is_cell_error(v) else None if v is None else str(v) for v in row.values()] for row in result.rows]


@pytest.mark.parametrize("target", ["whole_number", "decimal_number"])
def test_change_type_to_a_number_keeps_2_and_gives_an_error_for_x(target) -> None:
    assert _run({"op": "convert_type", "column": "c", "type": target}) == [["1", "2"], ["5", "Error"]]


@pytest.mark.parametrize("step,expected", [
    ({"op": "convert_type", "column": "c", "type": "text"}, [["1", "2"], ["5", "x"]]),
    ({"op": "filter_rows", "column": "c", "operator": "equals", "value": "2"}, [["1", "2"]]),
    ({"op": "filter_rows", "column": "c", "operator": "contains", "value": "x"}, [["5", "x"]]),
    ({"op": "replace_value", "column": "c", "value": "x", "replacement": "y"}, [["1", "2"], ["5", "y"]]),
    # UX28.B2 OI-732: runs as the app marks it; Text.Upper of the number is an error (saved answer OI-519 (2))
    ({"op": "uppercase_text", "column": "c", "cells": "power_bi"}, [["1", "Error"], ["5", "X"]]),
    ({"op": "remove_column", "column": "c"}, [["1"], ["5"]]),
    ({"op": "rename_column", "column": "c", "new_name": "d"}, [["1", "2"], ["5", "x"]]),
    ({"op": "split_column", "column": "c", "delimiter": ","}, [["1", "2", None], ["5", "x", None]]),
    ({"op": "merge_columns", "columns": ["a", "c"], "separator": "-", "new_name": "m"}, [["1-2"], ["5-x"]]),
    ({"op": "group_by", "columns": ["c"], "aggregations": [{"operation": "count_rows", "new_name": "n"}]},
     [["2", "1"], ["x", "1"]]),
    ({"op": "sort_rows", "column": "c", "direction": "asc"}, [["1", "2"], ["5", "x"]]),  # through text, as before
    ({"op": "sort_rows", "column": "c", "direction": "desc"}, [["5", "x"], ["1", "2"]]),
])
def test_step_works(step, expected) -> None:
    assert _run(step) == expected


@pytest.mark.parametrize("step,words", [
    ({"op": "replace_value", "column": "c", "value": "2", "replacement": "9"}, "holds numbers and text"),
    ({"op": "filter_rows", "column": "c", "operator": "greater_than", "value": "1"}, "not a valid number"),
])
def test_step_refuses_in_words(step, words) -> None:
    with pytest.raises(TransformationError, match=words):
        _run(step)
