"""Format v88: the six value steps (filter_rows, remove_duplicates, remove_blank_rows, trim_text, clean_text and
replace_value) in a store.derived record.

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
    STORE_DERIVED_STEP_FIELDS,
    STORE_FILTER_OPERATORS_WITHOUT_VALUE,
    STORE_TEXT_FILTER_OPERATORS,
    UnsupportedProjectVersion,
    load_project,
    new_project,
    save_project,
)
from analytics_studio.store import pq_plan
from tests.test_project_derived_v86 import _accepted, _derived, _document, _edit, _refused, _store

VALUE_OPS = ("filter_rows", "remove_duplicates", "remove_blank_rows", "trim_text", "clean_text", "replace_value")

GOOD_STEPS: dict[str, dict[str, Any]] = {
    "filter_rows": {"op": "filter_rows", "column": "Region", "operator": "contains", "value": "North"},
    "remove_duplicates": {"op": "remove_duplicates"},
    "remove_blank_rows": {"op": "remove_blank_rows"},
    "trim_text": {"op": "trim_text", "column": "Region"},
    "clean_text": {"op": "clean_text", "column": "Region"},
    "replace_value": {"op": "replace_value", "column": "Region", "value": "N", "replacement": "North"},
}


def _with(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return _edit(lambda derived: derived.update(steps=steps))


def _step_refused(step: dict[str, Any], fragment: str) -> None:
    _refused(_with([step]), fragment)


# ------------------------------------------------------------------ accept cases


def test_the_project_format_is_88() -> None:
    assert FORMAT_VERSION == 95
    assert new_project()["format_version"] == 95


@pytest.mark.parametrize("op", VALUE_OPS)
def test_each_value_step_is_accepted_and_kept_verbatim(op: str) -> None:
    steps = [{"op": "remove_column", "column": "Qty"}, copy.deepcopy(GOOD_STEPS[op])]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_remove_duplicates_with_key_columns_is_accepted_and_every_text_operator_too() -> None:
    steps = [{"op": "remove_duplicates", "columns": ["Region", "Sales"]}]
    steps += [
        {"op": "filter_rows", "column": "Region", "operator": operator,
         "value": "" if operator in STORE_FILTER_OPERATORS_WITHOUT_VALUE else "x"}
        for operator in STORE_TEXT_FILTER_OPERATORS
    ]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_texts_with_quotes_unicode_spaces_and_empty_strings_are_accepted() -> None:
    steps = [
        {"op": "replace_value", "column": "Region", "value": "", "replacement": "it's \"x\" é \U0001f600 "},
        {"op": "filter_rows", "column": "Region", "operator": "equals", "value": ""},
        {"op": "filter_rows", "column": "Region", "operator": "begins_with", "value": "  padded  "},
    ]
    assert _accepted(_with(steps))["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_project_with_the_value_steps_survives_a_json_round_trip() -> None:
    steps = [copy.deepcopy(GOOD_STEPS[op]) for op in VALUE_OPS]
    first = _accepted(_with(steps))
    text = json.dumps(first, sort_keys=True)
    second = _accepted(json.loads(text))
    assert second["data_sources"][0]["store"]["derived"]["steps"] == steps
    assert json.dumps(second, sort_keys=True) == text


def test_the_local_tables_match_the_plan_and_the_engine() -> None:
    from analytics_studio import transformations

    assert STORE_TEXT_FILTER_OPERATORS == pq_plan.TEXT_FILTER_OPERATORS
    assert len(STORE_TEXT_FILTER_OPERATORS) == 12
    # (v91: the two date operators without a value, is_earliest and is_latest, join the four text ones)
    assert STORE_FILTER_OPERATORS_WITHOUT_VALUE == (
        (set(pq_plan.TEXT_FILTER_OPERATORS) | set(pq_plan.DATE_FILTER_OPERATORS))
        & transformations.FILTER_OPERATORS_WITHOUT_VALUE
    )
    assert set(STORE_DERIVED_STEP_FIELDS) == pq_plan._SUPPORTED_OPS
    for op in VALUE_OPS:
        # the engine's required fields; "columns" of remove_duplicates is the one optional field
        assert set(STORE_DERIVED_STEP_FIELDS[op]) == set(transformations._STEP_FIELDS[op]), op


# ------------------------------------------------------------------ one test per rule


@pytest.mark.parametrize("op", ("filter_rows", "trim_text", "clean_text", "replace_value"))
def test_rule_a_step_without_one_of_its_required_fields_is_refused(op: str) -> None:
    required = [key for key in STORE_DERIVED_STEP_FIELDS[op] if key != "op"]
    assert required
    for key in required:
        step = copy.deepcopy(GOOD_STEPS[op])
        del step[key]
        _step_refused(step, f"missing or unsupported fields for {op}")


@pytest.mark.parametrize("op", VALUE_OPS)
def test_rule_a_step_with_an_unknown_extra_key_is_refused(op: str) -> None:
    step = {**copy.deepcopy(GOOD_STEPS[op]), "extra": 1}
    _step_refused(step, f"missing or unsupported fields for {op}")


def test_rule_filter_rows_with_a_parameter_instead_of_a_value_is_refused() -> None:
    step = {"op": "filter_rows", "column": "Region", "operator": "equals", "parameter": "P"}
    _step_refused(step, "missing or unsupported fields for filter_rows")


def test_rule_replace_value_with_a_replacer_is_refused() -> None:
    step = {**GOOD_STEPS["replace_value"], "replacer": "text"}
    _step_refused(step, "missing or unsupported fields for replace_value")


def test_rule_remove_duplicates_allows_only_columns_as_an_extra_key() -> None:
    _step_refused({"op": "remove_duplicates", "column": "Region"}, "missing or unsupported fields for remove_duplicates")
    _step_refused({"op": "remove_blank_rows", "columns": ["Region"]}, "missing or unsupported fields for remove_blank_rows")


@pytest.mark.parametrize("operator", ("Equals", "", "nope", "Is_Earliest", "date-before"))  # v91: the six date operators are valid
def test_rule_filter_operator_must_be_a_text_operator(operator: str) -> None:
    step = {"op": "filter_rows", "column": "Region", "operator": operator, "value": ""}
    _step_refused(step, "operator to be one of the text filter operators")


@pytest.mark.parametrize("operator", (5, None, ["equals"], True))
def test_rule_filter_operator_must_be_text(operator: Any) -> None:
    step = {"op": "filter_rows", "column": "Region", "operator": operator, "value": ""}
    _step_refused(step, "operator to be one of the text filter operators")


@pytest.mark.parametrize("operator", sorted(STORE_FILTER_OPERATORS_WITHOUT_VALUE))
def test_rule_an_operator_without_a_comparison_value_needs_an_empty_value(operator: str) -> None:
    step = {"op": "filter_rows", "column": "Region", "operator": operator, "value": "x"}
    _step_refused(step, f"value to be empty for the operator {operator}")
    _accepted(_with([{**step, "value": ""}]))


@pytest.mark.parametrize("bad", (5, None, True, 1.5, ["a"], {"a": 1}))
@pytest.mark.parametrize("field_step", ("filter_value", "replace_value", "replace_replacement"))
def test_rule_values_must_be_text(field_step: str, bad: Any) -> None:
    if field_step == "filter_value":
        step = {"op": "filter_rows", "column": "Region", "operator": "equals", "value": bad}
        field = "value"
    elif field_step == "replace_value":
        step = {**GOOD_STEPS["replace_value"], "value": bad}
        field = "value"
    else:
        step = {**GOOD_STEPS["replace_value"], "replacement": bad}
        field = "replacement"
    _step_refused(step, f"derived step 1 {field} to be text.")


@pytest.mark.parametrize("bad", ("a\x00b", "\x00", "x\ud800", "\udfffy", "\ud83d"))
@pytest.mark.parametrize("field_step", ("filter_value", "replace_value", "replace_replacement"))
def test_rule_values_must_not_hold_a_nul_or_a_lone_surrogate(field_step: str, bad: str) -> None:
    if field_step == "filter_value":
        step = {"op": "filter_rows", "column": "Region", "operator": "equals", "value": bad}
        field = "value"
    elif field_step == "replace_value":
        step = {**GOOD_STEPS["replace_value"], "value": bad}
        field = "value"
    else:
        step = {**GOOD_STEPS["replace_value"], "replacement": bad}
        field = "replacement"
    _step_refused(step, f"{field} to be text without a NUL character or a lone surrogate")


def test_a_valid_surrogate_pair_is_accepted_as_one_character() -> None:
    step = {**GOOD_STEPS["replace_value"], "replacement": "\U0001f600"}
    _accepted(_with([step]))


@pytest.mark.parametrize("op", ("filter_rows", "trim_text", "clean_text", "replace_value"))
@pytest.mark.parametrize("bad", ("", "   ", 5, None, ["Region"]))
def test_rule_the_column_of_a_value_step_is_a_non_empty_text_name(op: str, bad: Any) -> None:
    step = {**copy.deepcopy(GOOD_STEPS[op]), "column": bad}
    _step_refused(step, "column to be a non-empty text name")


@pytest.mark.parametrize(
    ("columns", "fragment"),
    (
        ("Region", "columns to be a list of non-empty text names"),
        (None, "columns to be a list of non-empty text names"),
        ([5], "columns to be a list of non-empty text names"),
        (["Region", ""], "columns to be a list of non-empty text names"),
        ([], "columns to list one or more different names"),
        (["Region", "Region"], "columns to list one or more different names"),
        (["Region", " Region"], "columns to list one or more different names"),
    ),
)
def test_rule_remove_duplicates_columns_are_unique_non_empty_names(columns: Any, fragment: str) -> None:
    _step_refused({"op": "remove_duplicates", "columns": columns}, fragment)


# ------------------------------------------------------------------ versions


def test_the_v87_to_v88_step_changes_only_the_version() -> None:
    from analytics_studio.project import _migrate_v87_to_v88

    document = _document(_store(_derived()), version=87)
    before = copy.deepcopy(document)
    migrated = _migrate_v87_to_v88(document)
    assert document == before, "the input document was changed"
    expected = copy.deepcopy(before)
    expected["format_version"] = 88
    assert migrated == expected


def test_a_v87_project_walks_to_v88_with_only_the_version_changed() -> None:
    document = _document(_store(_derived()), version=87)
    before = copy.deepcopy(document)
    migrated = _accepted(document)
    assert migrated["format_version"] == 95
    expected = copy.deepcopy(before)
    expected["format_version"] = 88
    assert migrated == _accepted(expected)
    assert migrated["data_sources"][0]["store"]["derived"] == _derived()


def test_a_project_saved_by_this_build_with_value_steps_reopens_in_this_build(tmp_path) -> None:
    steps = [copy.deepcopy(GOOD_STEPS[op]) for op in VALUE_OPS]
    path = tmp_path / "values.aproj"
    save_project(path, _with(steps))
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["format_version"] == 95
    loaded, recovered = load_project(path)
    assert recovered is False
    assert loaded["data_sources"][0]["store"]["derived"]["steps"] == steps


def test_a_build_at_format_87_refuses_the_file_and_never_falls_back_to_the_backup(tmp_path, monkeypatch) -> None:
    steps = [copy.deepcopy(GOOD_STEPS[op]) for op in VALUE_OPS]
    path = tmp_path / "values.aproj"
    save_project(path, _with(steps))
    save_project(path, _with(steps))  # the second save leaves a good .bak copy
    assert (tmp_path / "values.aproj.bak").is_file()
    monkeypatch.setattr(project_module, "FORMAT_VERSION", 87)  # the build before this part
    monkeypatch.setattr(project_module, "MAX_FORMAT_VERSION", 87)  # the same build limit (FMT1a)
    try:
        load_project(path)
    except UnsupportedProjectVersion as exc:
        assert "supports up to 87" in str(exc), str(exc)
        return
    raise AssertionError("a format 88 file was opened by a format 87 build (or fell back to the backup copy)")


# ------------------------------------------------------------------ the derived-state kernel takes the same shapes


def _record_after(step: dict[str, Any]) -> dict[str, Any]:
    from analytics_studio.store.derived_state import build_derived_record

    return build_derived_record(
        _store(), step=step, new_table="src_s1_g1_d1", new_headers=["Region", "Sales"],
        new_physical_types=["text", "decimal"], new_row_count=5,
    )


@pytest.mark.parametrize("op", VALUE_OPS)
def test_the_kernel_records_each_value_step(op: str) -> None:
    record = _record_after(copy.deepcopy(GOOD_STEPS[op]))
    assert record["derived"]["steps"] == [GOOD_STEPS[op]]
    assert record["row_count"] == 5


def test_the_kernel_records_remove_duplicates_with_and_without_key_columns() -> None:
    assert _record_after({"op": "remove_duplicates"})["derived"]["steps"] == [{"op": "remove_duplicates"}]
    keyed = {"op": "remove_duplicates", "columns": ["Region"]}
    assert _record_after(keyed)["derived"]["steps"] == [keyed]


def test_the_kernel_refuses_a_value_step_with_a_wrong_field_set() -> None:
    from analytics_studio.store.derived_state import DerivedStateError

    for step in ({"op": "trim_text"}, {"op": "remove_blank_rows", "column": "Region"},
                 {"op": "filter_rows", "column": "Region", "operator": "equals"}):
        with pytest.raises(DerivedStateError, match="missing or unsupported fields"):
            _record_after(step)
