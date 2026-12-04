"""Format v90: the sort_rows step (a column and the direction "asc" or "desc") in a store.derived record.

Every rule is checked by calling the real validate_project (or load_project / save_project); a broken rule shows as an
AssertionError (a project that should be refused was accepted, or the wrong reason was given).
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from analytics_studio import project as project_module
from analytics_studio import transformations
from analytics_studio.project import (
    FORMAT_VERSION,
    STORE_DERIVED_STEP_FIELDS,
    STORE_SORT_DIRECTIONS,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from analytics_studio.store import pq_plan
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store


def _step(column: Any = "Region", direction: Any = "asc") -> dict[str, Any]:
    return {"op": "sort_rows", "column": column, "direction": direction}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _refused_step(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ accept cases


def test_the_project_format_is_90() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_each_direction_is_accepted_and_kept_verbatim(direction: str) -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, _step("Region", direction)]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_validator_copy_matches_the_engine_and_the_plan() -> None:
    assert set(STORE_DERIVED_STEP_FIELDS["sort_rows"]) == set(transformations._STEP_FIELDS["sort_rows"])
    assert "sort_rows" in pq_plan._SUPPORTED_OPS and "sort_rows" not in pq_plan._PLAN_ONLY_OPS
    assert STORE_SORT_DIRECTIONS == ("asc", "desc")


def test_a_sort_in_a_chain_with_filters_and_other_sorts_survives_a_json_round_trip() -> None:
    steps = [
        _step("Region", "desc"),
        {"op": "filter_rows", "column": "Region", "operator": "greater_than", "value": "3"},
        _step("Qty", "asc"),
        {"op": "keep_top_rows", "count": 5},
    ]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


# ------------------------------------------------------------------ one test per rule


@pytest.mark.parametrize("direction", ["ascending", "descending", "ASC", "Desc", "", " asc", "up", None, 1, True, ["asc"]])
def test_rule_the_direction_must_be_asc_or_desc(direction: Any) -> None:
    _refused_step(_step("Region", direction), "direction to be one of asc or desc")


def test_rule_a_sort_step_without_a_direction_is_refused() -> None:
    step = _step()
    del step["direction"]
    _refused_step(step, "missing or unsupported fields for sort_rows")


def test_rule_a_sort_step_without_a_column_is_refused() -> None:
    step = _step()
    del step["column"]
    _refused_step(step, "missing or unsupported fields for sort_rows")


def test_rule_a_sort_step_with_an_extra_field_is_refused() -> None:
    _refused_step({**_step(), "case_sensitive": True}, "missing or unsupported fields for sort_rows")


@pytest.mark.parametrize("column", ["", "   ", None, 5, ["Region"]])
def test_rule_the_column_must_be_a_non_empty_text_name(column: Any) -> None:
    _refused_step(_step(column), "column to be a non-empty text name")


def test_rule_a_sort_by_several_columns_is_still_refused() -> None:
    _refused_step({"op": "sort_rows_by_columns", "sorts": [{"column": "Region", "direction": "asc"}]},
                  "unsupported operation")


def test_rule_the_second_step_is_checked_too() -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, _step("Region", "sideways")]
    _refused(_with(steps), "derived step 2 direction to be one of asc or desc")


# ------------------------------------------------------------------ versions


def test_the_v89_to_v90_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v89_to_v90

    document = _document(_store(_derived()), version=89)
    before = copy.deepcopy(document)
    migrated = _migrate_v89_to_v90(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 90
    assert migrated == expected


def test_a_v89_project_walks_to_v90_with_only_the_version_changed() -> None:
    document = _document(_store(_derived()), version=89)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 90
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()


def test_a_v88_project_walks_all_the_way_to_v90() -> None:
    migrated = _accepted(_document(_store(_derived()), version=88))
    assert migrated["format_version"] == 95


def test_a_project_saved_by_this_build_with_sort_steps_reopens_in_this_build(tmp_path) -> None:
    steps = [_step("Region", "asc"), _step("Qty", "desc")]
    path = tmp_path / "sorted.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_89_refuses_the_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [_step("Region", "asc")]
    path = tmp_path / "sorted.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "sorted.aproj.bak").is_file()
    assert json.loads((tmp_path / "sorted.aproj.bak").read_text(encoding="utf-8"))["format_version"] == 95
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 89)  # the build before this slice
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 89)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 89" in str(exc), str(exc)
        return
    raise AssertionError("a format 90 file was opened by a format 89 build (or fell back to the backup copy)")
