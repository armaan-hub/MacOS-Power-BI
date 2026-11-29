"""Proof tool (tools/pq_plan_diff.py), slice E2a-2 part S2 Part 0: a named refusal counts only when its own
condition is true in the data or the step. Mutants are injected through monkeypatch, never by editing the source."""

from __future__ import annotations

import re

import pytest

from analytics_studio.store import pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import run_sweeps

ITERS = 40
OPS = ["filter_rows"]


def _wrap(monkeypatch, rewrite):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_numeric(step) -> bool:
    return isinstance(step, dict) and step.get("operator") in pq_plan.NUMERIC_FILTER_OPERATORS


def _caught(capsys, needle: str) -> None:
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although a refusal is not justified"
    assert re.search(r"^FAILED numeric .*" + re.escape(needle), out, re.M), out[-900:]


def test_the_tool_still_exits_zero_on_the_real_plan(capsys):
    assert run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS) == 0
    assert "result: ok" in capsys.readouterr().out


def test_tool_exits_nonzero_when_the_value_digits_rule_refuses_every_fractional_value(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step) and "." in str(step.get("value")):
            return pq_plan.PlanRefusal(pq_plan.VALUE_DIGITS_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    _caught(capsys, "value-digits refusal but the value")


def test_tool_exits_nonzero_when_the_value_digits_rule_refuses_a_value_on_a_column_of_any_kind(monkeypatch, capsys):
    # An empty column is no "same" kind: only the value itself can justify the refusal, and "5" is exact.
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step) and step.get("column") == "c_all_empty":
            return pq_plan.PlanRefusal(pq_plan.VALUE_DIGITS_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    _caught(capsys, "value-digits refusal but the value")


def test_tool_exits_nonzero_when_an_unusual_form_is_claimed_on_a_column_without_one(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step) and step.get("column") == "c_all_empty":
            return pq_plan.PlanRefusal(pq_plan.EXOTIC_NUMBER_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    _caught(capsys, "exotic-number refusal but column")


def test_tool_exits_nonzero_when_a_run_cap_is_claimed_although_none_was_passed_in(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step) and step.get("column") == "c_all_empty":
            return pq_plan.PlanRefusal(pq_plan.RUN_CAP_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    _caught(capsys, "run-cap refusal but no run cap was passed in")


@pytest.mark.parametrize("text", [pq_plan.EXOTIC_NUMBER_TEXT, pq_plan.VALUE_DIGITS_TEXT, pq_plan.RUN_CAP_TEXT])
def test_tool_exits_nonzero_when_a_plain_column_with_a_normal_value_is_refused(monkeypatch, capsys, text):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step) and step.get("column") == "c_safe" \
                and step.get("value") in pq_plan_diff.NUM_NORMAL_VALUES:
            return pq_plan.PlanRefusal(text)
        return res

    _wrap(monkeypatch, rewrite)
    _caught(capsys, "on a safe column with the normal value")


# ---- the tool's own rules, without the sweep ----

ROWS = [{"v": "1"}, {"v": " 2.5 "}, {"v": ""}, {"v": None}]


def test_unusual_number_is_found_only_in_a_cell_that_is_not_plain_and_parses():
    assert not pq_plan_diff._holds_unusual_number(ROWS, "v")
    for cell in ["1e5", "1_000", "\t5", "٣", "5\n", "12345678901234567890", "0.0000000000000000001"]:
        assert pq_plan_diff._holds_unusual_number(ROWS + [{"v": cell}], "v"), cell
    for cell in ["abc", "NaN", "Infinity", "  ", "0x10"]:  # not numbers: no unusual number
        assert not pq_plan_diff._holds_unusual_number(ROWS + [{"v": cell}], "v"), cell
    assert not pq_plan_diff._holds_unusual_number(ROWS, "missing")


@pytest.mark.parametrize("value,expected", [
    ("5", False), ("0", False), ("-0", False), ("1.5", False), ("4.999999999999999999", False),
    ("0.000000000000000001", False), ("1e-18", False), ("99999999999999999999", False), ("100000000000000000000", True),
    ("123456789012345678.123456789012345678", False), ("1.00000000000000000000", False),
    ("0.1234567890123456789", True), ("1e-19", True), ("1e20", True), ("1e30", True), ("1e999999999", True),
    ("1e-999999999", True), ("5.000000000000000001", False), ("5.0000000000000000001", True), (" 7 ", False),
    ("abc", False), ("", False), ("NaN", False),
])
def test_value_exactness_is_worked_out_from_the_value(value, expected):
    assert pq_plan_diff._value_is_not_exact(value) is expected
