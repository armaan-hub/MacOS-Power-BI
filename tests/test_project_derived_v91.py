"""Format v91: the six date filter operators (date_before, date_after, date_on_or_after, date_on_or_before with a date or
datetime value; is_earliest and is_latest with none) in a store.derived filter_rows step.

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
    STORE_DATE_FILTER_OPERATORS,
    STORE_FILTER_OPERATORS_WITHOUT_VALUE,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from analytics_studio.store import pq_plan
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store

VALUE_OPERATORS = ("date_before", "date_after", "date_on_or_after", "date_on_or_before")
NO_VALUE_OPERATORS = ("is_earliest", "is_latest")


def _step(operator: Any, value: Any) -> dict[str, Any]:
    return {"op": "filter_rows", "column": "Region", "operator": operator, "value": value}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _refused_step(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ accept cases


def test_the_project_format_is_91() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
@pytest.mark.parametrize("value", ["2026-01-05", "2026-01-05 10:00", "2026-01-05T10:00:00", "2026-01-05 10:00:00.250",
                                   "  2026-01-05  ", "2026-01-06T00:00:00Z", "2026-01-05T10:00:00+04:00", "20260105",
                                   "2026-W01-1"])
def test_each_value_operator_accepts_every_value_the_engines_date_reader_accepts(operator: str, value: str) -> None:
    assert transformations._parse_row_date_or_datetime(value) is not None, "the engine reads this value"
    steps = [{"op": "remove_column", "column": "Qty"}, _step(operator, value)]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


@pytest.mark.parametrize("operator", NO_VALUE_OPERATORS)
def test_earliest_and_latest_are_accepted_with_the_empty_value_and_kept_verbatim(operator: str) -> None:
    steps = [_step(operator, "")]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_the_validator_copy_matches_the_plan_and_the_engine() -> None:
    assert STORE_DATE_FILTER_OPERATORS == pq_plan.DATE_FILTER_OPERATORS
    assert set(STORE_DATE_FILTER_OPERATORS) == transformations._DATE_FILTER_OPERATORS | {"is_earliest", "is_latest"}
    assert set(NO_VALUE_OPERATORS) <= STORE_FILTER_OPERATORS_WITHOUT_VALUE
    assert not set(VALUE_OPERATORS) & STORE_FILTER_OPERATORS_WITHOUT_VALUE
    assert STORE_FILTER_OPERATORS_WITHOUT_VALUE == (
        (set(pq_plan.TEXT_FILTER_OPERATORS) | set(pq_plan.DATE_FILTER_OPERATORS))
        & transformations.FILTER_OPERATORS_WITHOUT_VALUE
    )
    assert "filter_rows" in pq_plan._SUPPORTED_OPS and not pq_plan._PLAN_ONLY_OPS


def test_a_chain_of_text_numeric_and_date_filters_and_a_sort_survives_a_json_round_trip() -> None:
    steps = [
        _step("date_before", "2026-01-05"),
        {"op": "filter_rows", "column": "Region", "operator": "greater_than", "value": "3"},
        _step("is_earliest", ""),
        {"op": "sort_rows", "column": "Qty", "direction": "desc"},
        {"op": "filter_rows", "column": "Region", "operator": "contains", "value": "x"},
        _step("date_on_or_after", "2026-01-01 08:00"),
    ]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


# ------------------------------------------------------------------ one test per rule


@pytest.mark.parametrize("operator", ["Date_Before", "date-before", "before", "is_Earliest", "date_between", "", "earliest"])
def test_rule_an_unknown_date_operator_is_refused_and_the_message_names_the_date_operators(operator: str) -> None:
    _refused_step(_step(operator, "2026-01-05"), "operator to be one of the text filter operators")
    _refused_step(_step(operator, "2026-01-05"), "or the date ones (date_before, date_after")


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_rule_a_value_operator_without_a_value_is_refused(operator: str) -> None:
    _refused_step(_step(operator, ""), f"to have a comparison value for the operator {operator}")


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
@pytest.mark.parametrize("value", ["tomorrow", "2026-1-5", "2026-02-30", "2026-13-01", "5", "1e5", "0000-01-01", "٢٠٢٦-٠١-٠٥",
                                   "2026-01-05 25:00"])
def test_rule_a_value_the_engines_date_reader_refuses_is_refused(operator: str, value: str) -> None:
    assert transformations._parse_row_date_or_datetime(value) is None, "the engine refuses this value too"
    _refused_step(_step(operator, value), f"value to be a date (yyyy-mm-dd) or datetime for the operator {operator}")


@pytest.mark.parametrize("operator", NO_VALUE_OPERATORS)
@pytest.mark.parametrize("value", ["x", "2026-01-05", " ", "0"])
def test_rule_earliest_and_latest_need_the_empty_value(operator: str, value: str) -> None:
    _refused_step(_step(operator, value), f"value to be empty for the operator {operator}")


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
@pytest.mark.parametrize("value", [5, None, ["2026-01-05"], True])
def test_rule_a_value_that_is_not_text_is_refused(operator: str, value: Any) -> None:
    _refused_step(_step(operator, value), "value to be text")


@pytest.mark.parametrize("operator", VALUE_OPERATORS)
def test_rule_a_date_value_may_not_hold_a_nul_character(operator: str) -> None:
    # the engine's date reader refuses a NUL character, so the date rule is the one that speaks (as for the numbers)
    _refused_step(_step(operator, "2026-01-05\x00"), f"value to be a date (yyyy-mm-dd) or datetime for the operator {operator}")


@pytest.mark.parametrize("operator", VALUE_OPERATORS + NO_VALUE_OPERATORS)
def test_rule_a_date_step_with_an_extra_or_missing_field_is_refused(operator: str) -> None:
    extra = {**_step(operator, "" if operator in NO_VALUE_OPERATORS else "2026-01-05"), "parameter": "x"}
    _refused_step(extra, "missing or unsupported fields for filter_rows")
    short = _step(operator, "")
    del short["value"]
    _refused_step(short, "missing or unsupported fields for filter_rows")


def test_rule_the_second_step_is_checked_too() -> None:
    steps = [_step("date_before", "2026-01-05"), _step("date_after", "not a date")]
    _refused(_with(steps), "derived step 2 value to be a date (yyyy-mm-dd) or datetime for the operator date_after")


@pytest.mark.parametrize("operator", ["greater_than", "equals", "is_blank"])
def test_the_text_and_numeric_rules_are_unchanged(operator: str) -> None:
    value = "x" if operator == "is_blank" else ("abc" if operator == "greater_than" else "2026-01-05")
    if operator == "is_blank":
        _refused_step(_step(operator, value), "value to be empty for the operator is_blank")
    elif operator == "greater_than":
        _refused_step(_step(operator, value), "value to be a number for the operator greater_than")
    else:
        assert _accepted(_with([_step(operator, value)]))


# ------------------------------------------------------------------ versions


def test_the_v90_to_v91_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v90_to_v91

    document = _document(_store(_derived()), version=90)
    before = copy.deepcopy(document)
    migrated = _migrate_v90_to_v91(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 91
    assert migrated == expected


def test_a_v90_project_walks_to_v91_with_only_the_version_changed() -> None:
    document = _document(_store(_derived()), version=90)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 91
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()


def test_a_v89_and_a_v88_project_walk_all_the_way_to_v91() -> None:
    for version in (89, 88):
        migrated = _accepted(_document(_store(_derived()), version=version))
        assert migrated["format_version"] == 95, version


def test_a_project_saved_by_this_build_with_date_steps_reopens_in_this_build(tmp_path) -> None:
    steps = [_step("date_before", "2026-01-05 10:00"), _step("is_latest", "")]
    path = tmp_path / "dated.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_90_refuses_the_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [_step("date_after", "2026-01-05")]
    path = tmp_path / "dated.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "dated.aproj.bak").is_file()
    assert json.loads((tmp_path / "dated.aproj.bak").read_text(encoding="utf-8"))["format_version"] == 95
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 90)  # the build before this slice
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 90)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 90" in str(exc), str(exc)
        return
    raise AssertionError("a format 91 file was opened by a format 90 build (or fell back to the backup copy)")
