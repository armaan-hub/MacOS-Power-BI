"""Tests of the proof tool (tools/pq_plan_diff.py) for the value ops of slice E2a-1 part A.

The tool must exit 0 on the real plan and non-zero when a wrong mapper is put in its place (a mutant injected
through monkeypatch inside the test, never by editing the source).
"""

from __future__ import annotations

import re

import pytest

from analytics_studio import transformations
import analytics_studio.store.pq_plan as pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import VALUE_OPS, engine_limit_snapshot, run_sweeps

ITERS = 60  # per op per table size; enough for every value op and every text operator to reach the floor of 3
MUTANT_ITERS = 60  # a mutant must show as a real difference, so the floors are off (min_floor=0)


def sweep() -> int:
    return run_sweeps([30], {30: [1]}, iters=ITERS, ops=VALUE_OPS)


def mutant_is_caught(capsys) -> None:
    """The sweep exits non-zero because a variant differs (not because of a floor or a leak)."""
    code = run_sweeps([30], {30: [1]}, iters=MUTANT_ITERS, min_floor=0, ops=VALUE_OPS)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(r"^FAILED (variant|chain|blank chain)", out, re.M), f"no differing variant reported:\n{out[-600:]}"


def test_tool_exits_zero_on_the_value_op_sweep_and_leaks_no_engine_limit():
    before = engine_limit_snapshot()
    assert sweep() == 0
    assert engine_limit_snapshot() == before


def test_every_value_op_and_text_operator_is_in_the_tool():
    assert set(VALUE_OPS) <= set(pq_plan_diff.OPS)
    assert set(pq_plan.TEXT_FILTER_OPERATORS) <= set(pq_plan_diff.FILTER_OPERATOR_NAMES)
    assert set(pq_plan.NUMERIC_FILTER_OPERATORS) | set(pq_plan.DATE_FILTER_OPERATORS) <= set(
        pq_plan_diff.FILTER_OPERATOR_NAMES
    )


def _wrap(monkeypatch, rewrite):
    """Replace plan_step by a version that rewrites the result of the real plan for some steps."""
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step):
        res = real(table_name, headers, step)
        return rewrite(res, table_name, headers, step)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _sql(res, new_sql):
    return pq_plan.PlanSql(select_sql=new_sql, out_headers=res.out_headers)


def test_tool_exits_nonzero_when_contains_is_case_insensitive(monkeypatch, capsys):
    real = pq_plan._filter_condition

    def mutant(column_q, operator, literal):
        if operator == "contains":
            return f"contains(lower(COALESCE({column_q}, '')), lower({literal}))"
        return real(column_q, operator, literal)

    monkeypatch.setattr(pq_plan, "_filter_condition", mutant)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_remove_duplicates_keeps_the_last_row(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "remove_duplicates":
            return _sql(res, res.select_sql.replace('min("__rn")', 'max("__rn")'))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_remove_duplicates_ignores_case(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "remove_duplicates":
            sql = re.sub(r'GROUP BY (.*?)\)\)', lambda m: "GROUP BY " + ", ".join(
                f"lower({k})" for k in m.group(1).split(", ")) + "))", res.select_sql, count=1)
            return _sql(res, sql)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_filter_does_not_renumber_rn(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "filter_rows":
            sql = res.select_sql.replace('CAST(row_number() OVER (ORDER BY "__rn") - 1 AS BIGINT) AS "__rn"', '"__rn"')
            return _sql(res, sql)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_trim_misses_the_no_break_space(monkeypatch, capsys):
    monkeypatch.setattr(pq_plan, "PY_WHITESPACE", pq_plan.PY_WHITESPACE.replace(" ", ""))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_replace_value_flips_to_substring(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if (
            isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "replace_value"
            and step.get("replacer") != "text" and isinstance(step.get("value"), str)
        ):
            col = pq_plan.quote_identifier(step["column"])
            sql = re.sub(
                r"CASE WHEN .*? THEN ('.*?') ELSE .*? END",
                lambda m: f"replace({col}, {pq_plan._text_literal(step['value'])}, {m.group(1)})",
                res.select_sql, count=1,
            )
            return _sql(res, sql)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_blank_rows_treat_whitespace_as_blank(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "remove_blank_rows":
            return _sql(res, re.sub(r'("[^"]*") != \'\'', r"trim(\1) != ''", res.select_sql))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_remove_blank_rows_removes_nothing(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "remove_blank_rows":
            cols = ", ".join(pq_plan.quote_identifier(h) for h in headers)
            return _sql(res, f'SELECT {cols}, "__rn" FROM {pq_plan.quote_identifier(table_name)} ORDER BY "__rn"')
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_numeric_operator_is_accepted_as_text(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if (
            isinstance(res, pq_plan.PlanRefusal) and res.expected_error is None
            and isinstance(step, dict) and step.get("operator") == "greater_than"
        ):
            return real(table_name, headers, {**step, "operator": "contains"})
        return res

    real = pq_plan.plan_step
    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_typed_refusal_hides_a_text_operator(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(step, dict) and step.get("operator") == "equals" and isinstance(res, pq_plan.PlanSql):
            return pq_plan.PlanRefusal(f"Filter operator 'equals' {pq_plan.NEEDS_TYPED_COLUMN_TEXT}")
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_one_text_operator_never_reaches_the_floor(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(step, dict) and step.get("operator") == "ends_with" and isinstance(res, pq_plan.PlanSql):
            return pq_plan.PlanRefusal("refused by name")
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=["filter_rows"])
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: filter_rows operator ends_with" in out, out[-600:]


def test_tool_exits_nonzero_when_the_plan_accepts_a_step_the_engine_rejects(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error is not None and isinstance(step, dict) \
                and step.get("op") == "trim_text":
            cols = ", ".join(pq_plan.quote_identifier(h) for h in headers)
            return pq_plan.PlanSql(f'SELECT {cols}, "__rn" FROM {pq_plan.quote_identifier(table_name)} ORDER BY "__rn"',
                                   list(headers))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_engine_limits_leak(monkeypatch, capsys):
    real_run_seed = pq_plan_diff._run_seed

    def leaking(*args, **kwargs):
        real_run_seed(*args, **kwargs)
        # a limit that stays raised after the run changes no answer, only the leak check can see it
        monkeypatch.setattr(transformations, "MAX_CELLS", transformations.MAX_CELLS + 1)

    monkeypatch.setattr(pq_plan_diff, "_run_seed", leaking)
    code = run_sweeps([30], {30: [1]}, iters=MUTANT_ITERS, min_floor=0, ops=["trim_text"])
    out = capsys.readouterr().out
    assert code != 0 and "leaked" in out, out[-400:]


@pytest.mark.parametrize("op", VALUE_OPS)
def test_tool_exits_nonzero_when_one_value_op_is_always_refused(monkeypatch, capsys, op):
    def rewrite(res, table_name, headers, step):
        if isinstance(step, dict) and step.get("op") == op and isinstance(res, pq_plan.PlanSql):
            return pq_plan.PlanRefusal("refused by name")
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=[op])
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: op {op} has 0 'same'" in out, out[-600:]
