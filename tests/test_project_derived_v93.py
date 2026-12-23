"""Format v93: a convert_type step ({op, column, type}) in a store.derived record may name text, date, datetime,
whole_number, decimal_number or boolean.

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
    STORE_CONVERT_TYPES,
    STORE_CONVERT_TYPES_NOT_STORED,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store

SIX = ["text", "date", "datetime", "whole_number", "decimal_number", "boolean"]


def _step(column: Any = "Region", type_name: Any = "date") -> dict[str, Any]:
    return {"op": "convert_type", "column": column, "type": type_name}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _refused_step(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ the version


def test_the_project_format_is_93() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


def test_the_constants_list_the_six_types_and_the_one_not_stored_type() -> None:
    assert list(STORE_CONVERT_TYPES) == [*SIX, "duration"]
    assert STORE_CONVERT_TYPES_NOT_STORED == ("time", "fixed_decimal", "percentage")  # UX12.3 OI-102: duration is stored now (expectation change). UX7.3 C: two new engine types (UX8.3 B: expectation change, duration added), named and refused for store tables
    # every type the engine knows is accepted, or named and refused ("number" is an alias, never recorded)
    assert set(transformations._CONVERT_TYPES) == set(STORE_CONVERT_TYPES) | set(STORE_CONVERT_TYPES_NOT_STORED) | {
        "number", "any"}
    assert set(STORE_CONVERT_TYPES) <= set(transformations.SUPPORTED_COLUMN_TYPES)


# ------------------------------------------------------------------ the validator


@pytest.mark.parametrize("type_name", SIX)
def test_every_one_of_the_six_types_is_accepted_and_kept_verbatim(type_name: str) -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, _step("Region", type_name), _step("Sales", type_name)]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


@pytest.mark.parametrize("type_name", SIX)
def test_the_step_shape_of_each_type_is_op_column_type_only(type_name: str) -> None:
    _refused_step({**_step("Region", type_name), "culture": "en-US"}, "missing or unsupported fields for convert_type")
    _refused_step({"op": "convert_type", "column": "Region"}, "missing or unsupported fields for convert_type")
    _refused_step({"op": "convert_type", "type": type_name}, "missing or unsupported fields for convert_type")
    _refused_step(_step("", type_name), "column to be a non-empty text name")
    _refused_step(_step(5, type_name), "column to be a non-empty text name")


def test_all_six_types_in_one_log_survive_a_json_round_trip() -> None:
    steps = [_step("Region", t) for t in SIX]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


def test_the_validator_does_not_check_the_order_or_a_repeated_convert() -> None:
    steps = [_step("Region", "date"), _step("Region", "date"), _step("Region", "text"), _step("Region", "boolean")]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_type_number_is_refused_by_name() -> None:
    _refused_step(_step("Region", "number"), "the type 'number' is not stored")


def test_the_type_any_is_refused_by_name() -> None:
    _refused_step(_step("Region", "any"), "the type 'any' is not stored")


def test_the_type_time_is_refused_by_name() -> None:
    _refused_step(_step("Region", "time"), "converting to 'time' is not available for large tables yet")


@pytest.mark.parametrize("type_name", ["Date", "DATE", " date", "date ", "Whole_Number", "decimal", "integer", "bool",
                                      "Boolean", "string", "", "txt", "date_time"])
def test_a_type_that_is_not_an_exact_accepted_spelling_is_refused_and_the_message_lists_the_spellings(
    type_name: str,
) -> None:
    _refused_step(_step("Region", type_name), "type to be one of text, date, datetime, whole_number, decimal_number, boolean, duration.")


@pytest.mark.parametrize("type_name", [5, None, ["date"], True, {"a": 1}])
def test_a_type_that_is_not_text_at_all_is_refused(type_name: Any) -> None:
    _refused_step(_step("Region", type_name), "type to be text.")


def test_the_second_step_is_checked_too() -> None:
    _refused(_with([_step("Region", "date"), _step("Qty", "time")]), "derived step 2 type to be one of text,")


# ------------------------------------------------------------------ the migration


def test_the_v92_to_v93_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v92_to_v93

    document = _document(_store(_derived()), version=92)
    before = copy.deepcopy(document)
    migrated = _migrate_v92_to_v93(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 93
    assert migrated == expected


def test_a_v92_project_loads_validates_and_saves_as_93(tmp_path) -> None:
    document = _document(_store(_derived()), version=92)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 93
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()
    path = tmp_path / "old.aproj"
    path.write_text(json.dumps(before), encoding="utf-8")
    loaded, recovered = load_project(path)
    assert recovered is False and loaded["format_version"] == 95
    save_project(path, loaded)
    assert json.loads(path.read_text(encoding="utf-8"))["format_version"] == 95


@pytest.mark.parametrize("version", [92, 91, 90, 89, 88, 87, 86])
def test_every_older_version_walks_all_the_way_to_93(version: int) -> None:
    migrated = _accepted(_document(_store(_derived()), version=version))
    assert migrated["format_version"] == 95, version


# ------------------------------------------------------------------ files


def test_a_project_saved_by_this_build_with_a_date_convert_reopens_in_this_build(tmp_path) -> None:
    steps = [_step("Region", "date"), {"op": "trim_text", "column": "Region"}, _step("Qty", "whole_number")]
    path = tmp_path / "typed.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_92_refuses_a_93_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [_step("Region", "date")]
    path = tmp_path / "typed.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "typed.aproj.bak").is_file()
    assert json.loads((tmp_path / "typed.aproj.bak").read_text(encoding="utf-8"))["format_version"] == 95
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 92)  # the build before this slice
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 92)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 92" in str(exc), str(exc)
        return
    raise AssertionError("a format 93 file was opened by a format 92 build (or fell back to the backup copy)")


def test_a_format_94_file_is_refused_by_this_build() -> None:
    document = _with([_step()])
    document["format_version"] = 101  # UX4.7: 100 is now the newest version this build reads (a file above it is refused)
    with pytest.raises(UnsupportedProjectVersion):
        project_module.validate_project(document)
