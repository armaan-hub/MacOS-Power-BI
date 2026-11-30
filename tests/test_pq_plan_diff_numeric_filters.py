"""Tests of the proof tool (tools/pq_plan_diff.py) for the numeric filters of slice E2a-2 part S1.

The tool must exit 0 on the real plan and non-zero when a wrong plan or wrong facts are put in its place (a mutant
injected through monkeypatch inside the test, never by editing the source).
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from analytics_studio import transformations
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import engine_limit_snapshot, run_sweeps

ITERS = 40  # enough for every numeric operator, every refusal kind and three positioned errors at 30 rows
OPS = ["filter_rows"]


def sweep() -> int:
    return run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)


def mutant_is_caught(capsys) -> None:
    """The sweep exits non-zero because a variant differs (not because of a floor or a leak)."""
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(r"^FAILED (variant|chain|numeric)", out, re.M), f"no differing variant reported:\n{out[-600:]}"


def _wrap(monkeypatch, rewrite):
    """Replace plan_step by a version that rewrites the result of the real plan (it keeps the facts argument)."""
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_numeric(step) -> bool:
    return isinstance(step, dict) and step.get("operator") in pq_plan.NUMERIC_FILTER_OPERATORS


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"], [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def _num(operator, value="2"):
    return {"op": "filter_rows", "column": "v", "operator": operator, "value": value}


# ---------------------------------------------------------------------------------------------
# the real plan
# ---------------------------------------------------------------------------------------------

def test_tool_exits_zero_on_the_numeric_sweep_prints_every_count_and_leaks_no_engine_limit(capsys):
    before = engine_limit_snapshot()
    assert sweep() == 0
    out = capsys.readouterr().out
    assert engine_limit_snapshot() == before
    for operator in pq_plan.NUMERIC_FILTER_OPERATORS:
        assert re.search(rf"^  {operator}\s+[1-9]\d*\s", out, re.M), f"no 'same' count printed for {operator}:\n{out[-1500:]}"
    assert re.search(r"named refusals by kind \{.*'exotic-number'.*\}", out)
    for kind in pq_plan_diff.REFUSAL_KINDS:
        assert f"'{kind}'" in out


def test_the_numeric_operators_and_refusal_kinds_are_in_the_tool():
    assert pq_plan_diff.NUMERIC_OPERATORS == list(pq_plan.NUMERIC_FILTER_OPERATORS)
    assert set(pq_plan_diff.REFUSAL_KINDS.values()) == {
        pq_plan.EXOTIC_NUMBER_TEXT, pq_plan.VALUE_DIGITS_TEXT, pq_plan.RUN_CAP_TEXT,
    }
    assert set(pq_plan.NUMERIC_FILTER_OPERATORS) <= set(pq_plan_diff.FILTER_OPERATOR_NAMES)


def test_check_step_runs_the_facts_flow_and_reports_each_status(tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["1", "2", "3", ""])
    assert check(headers, rows, store, "t", _num("greater_than"), "o1")[0] == "same"
    store, headers, rows = _store(tmp_path / "b", ["1", "x", "3"])
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than"), "o2")
    assert status == "engine-error-same" and detail.endswith("Value 'x' in row 2 of column 'v' is not a valid number.")
    store, headers, rows = _store(tmp_path / "c", ["1", "1e5", "3"])
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than"), "o3")
    assert (status, pq_plan_diff.refusal_kind(detail)) == ("refused", "exotic-number")
    store, headers, rows = _store(tmp_path / "c2", ["1", "2", "3"])
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than", "1e30"), "o4")
    assert (status, pq_plan_diff.refusal_kind(detail)) == ("refused", "value-digits")
    store, headers, rows = _store(tmp_path / "d", ["1e5", "1e6", "1e7"])
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than"), "o5", facts_run_cap=1)
    assert (status, pq_plan_diff.refusal_kind(detail)) == ("refused", "run-cap")
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than", "abc"), "o6")
    assert status == "engine-error-same" and detail.endswith("Expected a finite number.")


def test_read_numeric_facts_reads_the_table_the_answer_names(tmp_path):
    store, headers, rows = _store(tmp_path, ["1", "1e5", "abc", "x"])
    needs = pq_plan.plan_step("t", headers, _num("greater_than"))
    facts = pq_plan_diff.read_numeric_facts(store, needs)
    assert (facts.table, facts.column, facts.first_bad_rn, facts.first_bad_cell, facts.exotic) == ("t", "v", 2, "abc", 1)
    capped = pq_plan_diff.read_numeric_facts(store, needs, run_cap=0)
    assert capped.run_capped is True and capped.first_bad_cell is None  # the cap stops the scan at the first cell


# ---------------------------------------------------------------------------------------------
# a wrong plan or wrong facts must make the tool fail
# ---------------------------------------------------------------------------------------------

def test_tool_exits_nonzero_when_the_comparison_keeps_too_few_digits(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step):
            return dataclasses.replace(res, select_sql=res.select_sql.replace("DECIMAL(38,18)", "DECIMAL(38,10)"))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_error_row_is_one_too_small(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error and "in row " in res.expected_error \
                and _is_numeric(step):
            text = re.sub(r"in row (\d+)", lambda m: f"in row {int(m.group(1)) - 1}", res.expected_error)
            return pq_plan.PlanRefusal(text, expected_error=text)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_an_unusual_form_is_refused_before_the_bad_cell_error(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        facts = kwargs.get("facts")
        if facts is not None and facts.first_bad_cell is not None and facts.exotic > 0 and _is_numeric(step):
            return pq_plan.PlanRefusal(pq_plan.EXOTIC_NUMBER_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_plan_builds_a_table_where_the_engine_raises(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error and _is_numeric(step) \
                and "is not a valid number" in res.expected_error:
            cols = ", ".join(pq_plan.quote_identifier(h) for h in headers)
            return pq_plan.PlanSql(f'SELECT {cols}, "__rn" FROM {pq_plan.quote_identifier(table_name)} ORDER BY "__rn"',
                                   list(headers))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_numeric_filter_is_refused_with_an_unnamed_reason(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step):
            return pq_plan.PlanRefusal("cannot do it today")
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_plan_keeps_asking_for_facts(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if kwargs.get("facts") is not None and _is_numeric(step):
            return pq_plan.PlanNeedsFacts("again", None, table=table_name, column=step.get("column", ""))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_column(monkeypatch, capsys):
    real = pq_facts.numeric_facts_query
    monkeypatch.setattr(pq_facts, "numeric_facts_query", lambda table, column: real(table, "id"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_table(monkeypatch, capsys):
    real = pq_plan_diff.read_numeric_facts

    def wrong_table(store, needs, run_cap=None):
        return dataclasses.replace(real(store, needs, run_cap), table="some_other_table")

    monkeypatch.setattr(pq_plan_diff, "read_numeric_facts", wrong_table)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_numeric_filters_are_always_refused(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_numeric(step):
            return pq_plan.PlanRefusal(pq_plan.EXOTIC_NUMBER_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: filter_rows numeric operator greater_than has 0 'same'" in out, out[-800:]


@pytest.mark.parametrize("operator", pq_plan.NUMERIC_FILTER_OPERATORS)
def test_tool_exits_nonzero_when_one_numeric_operator_is_always_refused(monkeypatch, capsys, operator):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("operator") == operator:
            return pq_plan.PlanRefusal(pq_plan.VALUE_DIGITS_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: filter_rows numeric operator {operator} has 0 'same'" in out, out[-800:]


@pytest.mark.parametrize("kind", ["exotic-number", "value-digits", "run-cap"])
def test_tool_exits_nonzero_when_a_refusal_kind_is_never_met(monkeypatch, capsys, kind):
    text = pq_plan_diff.REFUSAL_KINDS[kind]
    other = next(t for k, t in pq_plan_diff.REFUSAL_KINDS.items() if k != kind)

    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.reason == text and res.expected_error is None:
            return pq_plan.PlanRefusal(other)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: numeric filter refusal kind {kind} met 0 times" in out, out[-800:]


def test_tool_exits_nonzero_when_no_engine_error_carries_a_row_position(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error and "is not a valid number" in res.expected_error \
                and _is_numeric(step) and "in row " in res.expected_error:
            return pq_plan.PlanSql(
                f'SELECT {", ".join(pq_plan.quote_identifier(h) for h in headers)}, "__rn" '
                f'FROM {pq_plan.quote_identifier(table_name)} ORDER BY "__rn"', list(headers),
            )
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_numeric_sweep_leaks_an_engine_limit(monkeypatch, capsys):
    real = pq_plan_diff._run_numeric_seed

    def leaking(*args, **kwargs):
        real(*args, **kwargs)
        monkeypatch.setattr(transformations, "MAX_CELLS", transformations.MAX_CELLS + 1)

    monkeypatch.setattr(pq_plan_diff, "_run_numeric_seed", leaking)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "leaked" in out, out[-400:]


def test_a_date_operator_on_a_plain_date_column_is_same_and_a_wrong_date_plan_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path / "a", ["2024-01-01", "2024-02-01"])
    date = {"op": "filter_rows", "column": "v", "operator": "date_before", "value": "2024-01-31"}
    status, detail, _ = check(headers, rows, store, "t", date, "o1")
    assert status == "same", (status, detail)
    _wrap(monkeypatch, lambda res, *a: dataclasses.replace(res, select_sql=res.select_sql.replace("<", ">"))
          if isinstance(res, pq_plan.PlanSql) else res)
    store2, headers2, rows2 = _store(tmp_path / "b", ["2024-01-01", "2024-02-01"])
    status, detail, _ = check(headers2, rows2, store2, "t", date, "o2")
    assert status == "differs", (status, detail)


def test_a_numeric_operator_may_not_be_refused_by_the_old_typed_column_text(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["1", "2"])
    monkeypatch.setattr(
        pq_plan, "plan_step",
        lambda table, hdrs, step, **kw: pq_plan.PlanRefusal(f"Filter operator 'greater_than' {pq_plan.NEEDS_TYPED_COLUMN_TEXT}"),
    )
    status, detail, _ = check(headers, rows, store, "t", _num("greater_than", "0"), "o1")
    assert status == "differs", (status, detail)
