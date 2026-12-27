"""UX25.B1 MUST 2: a true/false that a step left as a value is still the text true/false to the text filters and Merge
Columns (saved answer c0561). Expected values are plain Python."""
from __future__ import annotations

import pytest

from analytics_studio import transformations as T
from analytics_studio.file_import import parse_file
from ux25_b1_options import new_import_options

BEFORE = {
    "sort": {"op": "sort_rows", "column": "flag", "direction": "desc"},
    "change_type": {"op": "convert_type", "column": "flag", "type": "boolean"},
    "replace": {"op": "replace_value", "column": "flag", "value": False, "replacement": False, "replacer": "value"},
    "unpivot": {"op": "unpivot_columns", "columns": ["flag"], "attribute_name": "a", "value_name": "flag"},
}


def run(tmp_path, name, *steps):
    path = tmp_path / "s.csv"
    path.write_text("id,flag\n1,true\n2,false\n")
    return T.apply_transformations(parse_file(path, new_import_options()), [BEFORE[name], *steps]).rows


@pytest.mark.parametrize("name", list(BEFORE))
@pytest.mark.parametrize("operator,value,ids", [
    ("contains", "true", [1]), ("does_not_contain", "true", [2]), ("begins_with", "tr", [1]),
    ("ends_with", "lse", [2]),
])
def test_text_filters_after_a_value_step(tmp_path, name, operator, value, ids) -> None:
    for step in ({"op": "filter_rows", "column": "flag", "operator": operator, "value": value},
                 {"op": "filter_rows_advanced", "clauses": [
                     {"column": "flag", "operator": operator, "value": value, "join": "and"}]}):
        assert [int(row["id"]) for row in run(tmp_path, name, step)] == ids


@pytest.mark.parametrize("name", list(BEFORE))
def test_merge_columns_after_a_value_step(tmp_path, name) -> None:
    step = {"op": "merge_columns", "columns": ["id", "flag"], "separator": "-", "new_name": "m"}
    assert sorted(row["m"] for row in run(tmp_path, name, step)) == ["1-true", "2-false"]
