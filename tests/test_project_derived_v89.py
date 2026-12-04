"""Format v89: the four numeric filter operators (greater_than, greater_than_or_equal, less_than, less_than_or_equal) in a
filter_rows step of a store.derived record.

Every rule is checked by calling the real validate_project (or load_project / save_project); a broken rule shows as an
AssertionError (a project that should be refused was accepted, or the wrong reason was given).
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from analytics_studio import project as project_module
from analytics_studio.project import (
    FORMAT_VERSION,
    STORE_FILTER_OPERATORS_WITHOUT_VALUE,
    STORE_NUMERIC_FILTER_OPERATORS,
    STORE_TEXT_FILTER_OPERATORS,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from analytics_studio.store import pq_plan
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store

NUMERIC = ("greater_than", "greater_than_or_equal", "less_than", "less_than_or_equal")


def _step(operator: str, value: Any = "5", column: str = "Region") -> dict[str, Any]:
    return {"op": "filter_rows", "column": column, "operator": operator, "value": value}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _refused_step(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ accept cases


def test_the_project_format_is_89() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


@pytest.mark.parametrize("operator", NUMERIC)
@pytest.mark.parametrize("value", ["5", "-3.5", " 7 ", "+.5", "5.", "1e5", "1_000", "0.1234567890123456789",
                                   "1e999999", "٣", "-0", "00012"])
def test_each_numeric_operator_is_accepted_with_a_value_the_engine_reads_as_a_number(operator: str, value: str) -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, _step(operator, value)]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_numeric_operators_are_a_separate_set_from_the_twelve_text_operators() -> None:
    assert STORE_NUMERIC_FILTER_OPERATORS == NUMERIC == pq_plan.NUMERIC_FILTER_OPERATORS
    assert STORE_TEXT_FILTER_OPERATORS == pq_plan.TEXT_FILTER_OPERATORS and len(STORE_TEXT_FILTER_OPERATORS) == 12
    assert not set(STORE_TEXT_FILTER_OPERATORS) & set(STORE_NUMERIC_FILTER_OPERATORS)
    assert not set(STORE_NUMERIC_FILTER_OPERATORS) & STORE_FILTER_OPERATORS_WITHOUT_VALUE


def test_all_sixteen_operators_in_one_project_survive_a_json_round_trip() -> None:
    steps = [
        _step(operator, "" if operator in STORE_FILTER_OPERATORS_WITHOUT_VALUE else "7")
        for operator in STORE_TEXT_FILTER_OPERATORS + STORE_NUMERIC_FILTER_OPERATORS
    ]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


# ------------------------------------------------------------------ one test per rule


@pytest.mark.parametrize("operator", NUMERIC)
def test_rule_a_numeric_operator_needs_a_value(operator: str) -> None:
    _refused_step(_step(operator, ""), f"to have a comparison value for the operator {operator}")


@pytest.mark.parametrize("operator", NUMERIC)
@pytest.mark.parametrize("value", ["abc", "NaN", "Infinity", "-Infinity", "1,5", " ", "5 5", "0x10", "1e", "--5", "."])
def test_rule_a_numeric_operator_needs_a_value_the_engine_reads_as_a_number(operator: str, value: str) -> None:
    _refused_step(_step(operator, value), f"value to be a number for the operator {operator}")


@pytest.mark.parametrize("operator", NUMERIC)
@pytest.mark.parametrize("value", [5, None, 5.5, True, ["5"]])
def test_rule_the_value_of_a_numeric_step_must_be_text(operator: str, value: Any) -> None:
    _refused_step(_step(operator, value), "value to be text")


@pytest.mark.parametrize("operator", NUMERIC)
def test_rule_a_numeric_step_without_a_value_field_is_refused(operator: str) -> None:
    step = _step(operator)
    del step["value"]
    _refused_step(step, "missing or unsupported fields for filter_rows")


@pytest.mark.parametrize("operator", ("Greater_Than", "greater-than", "gt", "", "Date_Before"))  # v91: the six date operators are valid
def test_rule_other_operators_are_still_refused(operator: str) -> None:
    _refused_step(_step(operator, "5"), "operator to be one of the text filter operators")


@pytest.mark.parametrize("operator", NUMERIC)
def test_rule_the_numeric_operators_do_not_join_the_operators_without_a_value(operator: str) -> None:
    assert operator not in STORE_FILTER_OPERATORS_WITHOUT_VALUE
    _refused_step(_step(operator, ""), "comparison value")


@pytest.mark.parametrize("operator", NUMERIC)
def test_rule_a_numeric_value_may_not_hold_a_nul_character(operator: str) -> None:
    _refused_step(_step(operator, "5\x00"), "value to be a number for the operator")


# ------------------------------------------------------------------ versions


def test_the_v88_to_v89_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v88_to_v89

    document = _document(_store(_derived()), version=88)
    before = copy.deepcopy(document)
    migrated = _migrate_v88_to_v89(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 89
    assert migrated == expected


def test_a_v88_project_walks_to_v89_with_only_the_version_changed() -> None:
    document = _document(_store(_derived()), version=88)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 89
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()


def test_a_v87_project_walks_all_the_way_to_v89() -> None:
    migrated = _accepted(_document(_store(_derived()), version=87))
    assert migrated["format_version"] == 95


def test_a_project_saved_by_this_build_with_numeric_filters_reopens_in_this_build(tmp_path) -> None:
    steps = [_step(operator, "12.5") for operator in NUMERIC]
    path = tmp_path / "numbers.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_88_refuses_the_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [_step(operator, "12.5") for operator in NUMERIC]
    path = tmp_path / "numbers.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "numbers.aproj.bak").is_file()
    assert json.loads((tmp_path / "numbers.aproj.bak").read_text(encoding="utf-8"))["format_version"] == 95
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 88)  # the build before this part
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 88)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 88" in str(exc), str(exc)
        return
    raise AssertionError("a format 89 file was opened by a format 88 build (or fell back to the backup copy)")
