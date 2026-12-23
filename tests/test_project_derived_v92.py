"""Format v92: a convert_type step ({op, column, type}, the type exactly "text" for now) in a store.derived record.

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
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from analytics_studio.store import pq_plan
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store


def _step(column: Any = "Region", type_name: Any = "text") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _refused_step(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ accept cases


def test_the_project_format_is_92() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


def test_a_convert_to_text_step_is_accepted_and_kept_verbatim() -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, _step("Region"), _step("Sales")]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_validator_table_and_the_plan_agree_on_the_step_shape_and_the_supported_ops() -> None:
    assert STORE_DERIVED_STEP_FIELDS["convert_type"] == frozenset(("op", "column", "type"))
    assert "convert_type" in pq_plan._SUPPORTED_OPS and not pq_plan._PLAN_ONLY_OPS
    assert set(STORE_DERIVED_STEP_FIELDS) == pq_plan._SUPPORTED_OPS
    assert "text" in transformations.SUPPORTED_COLUMN_TYPES
    assert project_module.STORE_CONVERT_TYPES[0] == "text"
    # every type the engine knows is one the validator accepts, or names and refuses
    engine_types = set(transformations._CONVERT_TYPES)
    named = set(project_module.STORE_CONVERT_TYPES) | set(project_module.STORE_CONVERT_TYPES_NOT_STORED) | {"number", "any"}
    assert engine_types == named


def test_a_chain_with_a_convert_step_survives_a_json_round_trip() -> None:
    steps = [
        _step("Region"),
        {"op": "filter_rows", "column": "Region", "operator": "contains", "value": "x"},
        {"op": "trim_text", "column": "Region"},
        {"op": "sort_rows", "column": "Qty", "direction": "desc"},
    ]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


# ------------------------------------------------------------------ one test per rule


def test_rule_the_type_number_is_refused_with_its_own_message() -> None:
    _refused_step(_step("Region", "number"), "the type 'number' is not stored")


def test_rule_the_type_any_is_refused_with_its_own_message() -> None:
    _refused_step(_step("Region", "any"), "the type 'any' is not stored")


@pytest.mark.parametrize("type_name", ["time"])
def test_rule_every_other_engine_type_is_refused_by_name(type_name: str) -> None:
    _refused_step(_step("Region", type_name), f"converting to '{type_name}' is not available for large tables yet")


@pytest.mark.parametrize("type_name", ["Text", "TEXT", " text", "text ", "string", "", "txt", "integer"])
def test_rule_a_type_that_is_not_the_exact_word_text_is_refused(type_name: str) -> None:
    _refused_step(_step("Region", type_name), "type to be one of text,")


@pytest.mark.parametrize("type_name", [5, None, ["text"], True, {"a": 1}])
def test_rule_a_type_that_is_not_text_is_refused(type_name: Any) -> None:
    _refused_step(_step("Region", type_name), "type to be text.")


def test_rule_a_step_without_a_type_is_refused() -> None:
    _refused_step({"op": "convert_type", "column": "Region"}, "missing or unsupported fields for convert_type")


def test_rule_a_step_without_a_column_is_refused() -> None:
    _refused_step({"op": "convert_type", "type": "text"}, "missing or unsupported fields for convert_type")


def test_rule_a_step_with_an_extra_field_is_refused() -> None:
    _refused_step({**_step(), "culture": "en-US"}, "missing or unsupported fields for convert_type")


@pytest.mark.parametrize("column", ["", "   ", 5, None])
def test_rule_the_column_must_be_a_non_empty_text_name(column: Any) -> None:
    _refused_step(_step(column), "column to be a non-empty text name")


def test_rule_the_second_step_is_checked_too() -> None:
    _refused(_with([_step("Region"), _step("Qty", "time")]), "derived step 2 type to be one of text,")


def test_the_other_step_rules_are_unchanged() -> None:
    _refused_step({"op": "sort_rows", "column": "Qty", "direction": "up"}, "direction to be one of asc or desc")
    _refused_step({"op": "convert_type_using_locale", "column": "Qty", "type": "date", "culture": "en-US"},
                  "unsupported operation")


# ------------------------------------------------------------------ versions


def test_the_v91_to_v92_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v91_to_v92

    document = _document(_store(_derived()), version=91)
    before = copy.deepcopy(document)
    migrated = _migrate_v91_to_v92(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 92
    assert migrated == expected


def test_a_v91_project_walks_to_v92_with_only_the_version_changed() -> None:
    document = _document(_store(_derived()), version=91)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 92
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()


def test_older_projects_walk_all_the_way_to_v92() -> None:
    for version in (90, 89, 88):
        migrated = _accepted(_document(_store(_derived()), version=version))
        assert migrated["format_version"] == 95, version


def test_a_project_saved_by_this_build_with_a_convert_step_reopens_in_this_build(tmp_path) -> None:
    steps = [_step("Region"), {"op": "trim_text", "column": "Region"}]
    path = tmp_path / "typed.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_91_refuses_the_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [_step("Region")]
    path = tmp_path / "typed.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "typed.aproj.bak").is_file()
    assert json.loads((tmp_path / "typed.aproj.bak").read_text(encoding="utf-8"))["format_version"] == 95
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 91)  # the build before this slice
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 91)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 91" in str(exc), str(exc)
        return
    raise AssertionError("a format 93 file was opened by a format 91 build (or fell back to the backup copy)")


def test_a_format_94_file_is_refused_by_this_build() -> None:
    document = _with([_step()])
    document["format_version"] = 101  # UX4.7: 100 is now the newest version this build reads (a file above it is refused)
    with pytest.raises(UnsupportedProjectVersion):
        project_module.validate_project(document)
