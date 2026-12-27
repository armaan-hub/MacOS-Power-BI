"""UX21.B1 OI-009: an Any custom column claims no type in M (Table.AddColumn with three arguments, as Power Query
writes a column without a type) and the formula bar round trip gives the same step."""

from __future__ import annotations

import pytest

from analytics_studio.power_query_m import infer_custom_column_output_type, m_compatibility_issues, parse_m_script, steps_to_m_script

TYPED = {"op": "convert_type", "column": "a", "type": "whole_number"}


def _step(expression: str, output_type: str | None = "any") -> dict:
    step = {"op": "add_custom_column", "name": "c", "expression": expression}
    if output_type:
        step["output_type"] = output_type
    return step


def _round_trip(step: dict) -> tuple[str, dict]:
    script = steps_to_m_script([TYPED, step], "q")
    return script, parse_m_script(script, "q")[-1]


@pytest.mark.parametrize("expression", [
    'if [a] > 1 then "x" else 2',
    'if [a] = null then 2 else "x"',
    'if [a] > 1 then "x" else if [a] > 0 then 2 else null',
])
def test_mixed_column_has_three_arguments_and_round_trips(expression) -> None:
    script, parsed = _round_trip(_step(expression))
    line = next(line for line in script.splitlines() if "Table.AddColumn" in line)
    assert "type any" not in line and "type text" not in line
    assert parsed == _step(expression)


def test_any_picked_for_a_single_type_formula_round_trips() -> None:
    script, parsed = _round_trip(_step("[a] * 2"))
    assert "type any" in script
    assert parsed == _step("[a] * 2")


def test_number_branches_of_two_kinds_keep_the_answer_of_before() -> None:
    assert infer_custom_column_output_type("if [a] > 1 then [a] else 2", {"a": "whole_number"}) == "text"


@pytest.mark.parametrize("expression", ['if [a] > 1 then "x" else 2', "[a] * 2"])
def test_any_step_is_compatible(expression) -> None:
    assert m_compatibility_issues([TYPED, _step(expression)]) == []


def test_old_text_step_keeps_its_text_type() -> None:
    assert "type text)" in steps_to_m_script([TYPED, _step('if [a] > 1 then "x" else 2', None)], "q")
