"""Tests of the proof tool (tools/pq_plan_diff.py) for the six date filters of slice E2a-2 part S5a.

The tool must exit 0 on the real plan and non-zero when a wrong plan or wrong facts are put in its place (a mutant
injected through monkeypatch inside the test, never by editing the source).
"""

from __future__ import annotations

import dataclasses
import random
import re

import pytest

from analytics_studio import transformations
from analytics_studio.store import DuckStore, pq_facts, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import engine_limit_snapshot, run_sweeps

ITERS = 40  # enough for every operator, every refusal kind, every error kind and a chain after a sort at 30 rows
OPS = ["date_filters"]
TYPE_ERROR = "can't compare offset-naive and offset-aware datetimes"


def sweep() -> int:
    return run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)


def mutant_is_caught(capsys) -> str:
    """The sweep exits non-zero because a variant differs (not because of a floor or a leak)."""
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(r"^FAILED (variant|chain|date)", out, re.M), f"no differing variant reported:\n{out[-600:]}"
    return out


def _wrap(monkeypatch, rewrite):
    """Replace plan_step by a version that rewrites the result of the real plan (it keeps the facts argument)."""
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_date(step) -> bool:
    return isinstance(step, dict) and step.get("operator") in pq_plan.DATE_FILTER_OPERATORS


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"], [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def _flt(operator, value=None):
    if value is None:
        value = "" if operator.startswith("is_") else "2026-01-05"
    return {"op": "filter_rows", "column": "v", "operator": operator, "value": value}


# ---------------------------------------------------------------------------------------------
# the real plan
# ---------------------------------------------------------------------------------------------

def test_tool_exits_zero_on_the_date_sweep_prints_every_count_and_leaks_no_engine_limit(capsys):
    before = engine_limit_snapshot()
    assert sweep() == 0
    out = capsys.readouterr().out
    assert engine_limit_snapshot() == before
    for operator in pq_plan.DATE_FILTER_OPERATORS:
        assert re.search(rf"^  {operator}\s+[1-9]\d*\s", out, re.M), f"no 'same' count printed for {operator}:\n{out[-2500:]}"
    assert re.search(r"named refusals by kind \{.*'exotic-date'.*\}", out)
    for kind in pq_plan_diff.DATE_REFUSAL_KINDS:
        assert f"'{kind}'" in out
    for kind in ("type error, naive value", "type error, aware value", "type error, earliest or latest", "value or step error"):
        assert f"'{kind}'" in out
    assert "FAILED" not in out and "FLOOR" not in out


def test_the_date_operators_refusal_kinds_and_the_type_error_are_in_the_tool():
    assert pq_plan_diff.DATE_OPERATORS == list(pq_plan.DATE_FILTER_OPERATORS)
    assert pq_plan_diff.DATE_VALUE_OPERATORS == ["date_before", "date_after", "date_on_or_after", "date_on_or_before"]
    assert set(pq_plan_diff.DATE_REFUSAL_KINDS.values()) == {pq_plan.DATE_EXOTIC_TEXT, pq_plan.DATE_EXTREME_TEXT, pq_plan.DATE_RUN_CAP_TEXT}
    assert pq_plan_diff.DATE_TYPE_ERROR == TYPE_ERROR
    assert set(pq_plan.DATE_FILTER_OPERATORS) <= set(pq_plan_diff.FILTER_OPERATOR_NAMES)


def test_the_tool_has_a_date_only_mode_and_the_other_modes_do_not_run_it(capsys):
    assert run_sweeps([30], {30: [1]}, iters=10, min_floor=0, ops=["sort_rows"]) == 0
    assert "date filters (facts flow)" not in capsys.readouterr().out
    assert run_sweeps([30], {30: [1]}, iters=10, min_floor=0, ops=["date_filters"]) == 0
    assert "date filters (facts flow)" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------
# check_step: the old exemption is gone, every status is decided from the engine
# ---------------------------------------------------------------------------------------------

def test_a_date_filter_is_no_longer_refused_with_the_old_typed_column_text(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01", "2024-02-01"])
    monkeypatch.setattr(
        pq_plan, "plan_step",
        lambda table, hdrs, step, **kw: pq_plan.PlanRefusal(f"Filter operator 'date_before' {pq_plan.NEEDS_TYPED_COLUMN_TEXT}"),
    )
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o1")
    assert status == "differs", (status, detail)


@pytest.mark.parametrize("operator", pq_plan.DATE_FILTER_OPERATORS)
def test_a_date_filter_that_the_real_plan_answers_is_same_not_refused(tmp_path, operator):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01", "2024-02-01"])
    assert check(headers, rows, store, "t", _flt(operator, None if operator.startswith("is_") else "2024-01-31"), "o1")[0] == "same"


def test_a_date_refusal_with_an_unnamed_reason_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01"])
    _wrap(monkeypatch, lambda res, *a: pq_plan.PlanRefusal("cannot do it today") if isinstance(res, pq_plan.PlanSql) else res)
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o1")
    assert status == "differs" and "unnamed" in detail


def test_a_named_refusal_where_the_engine_raised_the_type_error_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01T10:00:00Z", "2024-02-01"])
    assert check(headers, rows, store, "t", _flt("date_before"), "o1")[0] == "engine-error-same"
    _wrap(monkeypatch, lambda res, *a: pq_plan.PlanRefusal(pq_plan.DATE_EXOTIC_TEXT) if res.expected_error == TYPE_ERROR else res)
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o2")
    assert status == "differs" and "the engine raised" in detail


def test_a_plan_that_claims_the_type_error_where_the_engine_succeeds_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01", "2024-02-01"])
    _wrap(monkeypatch, lambda res, *a: pq_plan.PlanRefusal(TYPE_ERROR, expected_error=TYPE_ERROR) if isinstance(res, pq_plan.PlanSql) else res)
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o1")
    assert status == "differs" and "the engine succeeded" in detail


def test_a_plan_that_carries_another_text_than_the_engines_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01T10:00:00Z", "2024-02-01"])
    _wrap(monkeypatch, lambda res, *a: pq_plan.PlanRefusal("can't compare dates", expected_error="can't compare dates") if res.expected_error == TYPE_ERROR else res)
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o1")
    assert status == "differs" and "text differs" in detail


def test_the_plan_builds_a_table_where_the_engine_raised_differs(monkeypatch, tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["2024-01-01T10:00:00Z", "2024-02-01"])

    def rewrite(res, table_name, hdrs, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error == TYPE_ERROR:
            cols = ", ".join(pq_plan.quote_identifier(h) for h in hdrs)
            return pq_plan.PlanSql(f'SELECT {cols}, "__rn" FROM {pq_plan.quote_identifier(table_name)} ORDER BY "__rn"', list(hdrs))
        return res

    _wrap(monkeypatch, rewrite)
    status, detail, _ = check(headers, rows, store, "t", _flt("date_before"), "o1")
    assert status == "differs" and "the plan produced SQL" in detail


def test_read_date_facts_reads_the_table_the_answer_names_with_the_cap_and_the_cancel_flag(tmp_path):
    import threading

    from analytics_studio.file_import import ImportCancelledError

    store, headers, rows = _store(tmp_path, ["2026-01-05", "20260105", "abc", "2026-01-06T10:00:00Z", "x"])
    needs = pq_plan.plan_step("t", headers, _flt("date_before"))
    facts = pq_plan_diff.read_date_facts(store, needs)
    assert (facts.table, facts.column, facts.safe_ok, facts.odd_naive, facts.odd_aware, facts.odd_ignored) == ("t", "v", 1, 1, 1, 2)
    assert pq_plan_diff.read_date_facts(store, needs, run_cap=2).capped is True
    flag = threading.Event()
    flag.set()
    with pytest.raises(ImportCancelledError):
        pq_plan_diff.read_date_facts(store, needs, cancel=flag)


# ---------------------------------------------------------------------------------------------
# the tool's own classification of cells and its judgement of a named refusal
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cell, kind", [
    (None, "empty"), ("", "empty"), ("2026-01-05", "safe"), (" 2026-01-05 10:00:00.123 ", "safe"),
    ("2026-02-30", "invalid"), ("2026-01-05 23:59:60", "invalid"), ("0000-01-01", "ignored"),
    ("2026-01-05T24:00:00", "naive"), ("20260105", "naive"), ("abc", "ignored"), ("2026-01-06T00:00:00Z", "aware"),
    ("2026-01-05Z", "naive"), ("2026-01-05\n", "naive"), ("2026-01-05 10:00:00.1", "naive"),
])
def test_the_tools_own_cell_classes(cell, kind):
    if kind == "naive" and transformations._parse_row_date_or_datetime(cell) is None:
        pytest.skip("this Python does not read that form")
    assert pq_plan_diff._tool_date_class(cell) == kind


def test_the_tools_safe_form_agrees_with_the_stores_over_a_random_corpus(tmp_path):
    rnd = random.Random(5)
    alphabet = "0123456789 T:.-Zz+\n\t"
    base = ["2026-01-05", "2026-01-05 10:00", "2026-01-05T10:00:00", "2026-01-05 10:00:00.123456"]
    cells = set()
    for _ in range(3000):
        chars = list(rnd.choice(base))
        for _ in range(rnd.randint(0, 3)):
            i = rnd.randrange(len(chars) + 1)
            roll = rnd.random()
            if roll < 0.4 and chars:
                chars[min(i, len(chars) - 1)] = rnd.choice(alphabet)
            elif roll < 0.7:
                chars.insert(i, rnd.choice(alphabet))
            elif chars:
                del chars[min(i, len(chars) - 1)]
        cells.add("".join(chars))
    cells = sorted(cells)
    store, headers, rows = _store(tmp_path, cells)
    query = pq_facts.date_facts_query("t", "v")
    _, safe_form, safe_ok = store.execute(query.counts_sql)[0]
    tool = [pq_plan_diff._tool_date_class(c) for c in cells]
    assert safe_form == sum(1 for k in tool if k in ("safe", "invalid"))
    assert safe_ok == sum(1 for k in tool if k == "safe")


def _rows(column, cells):
    return [{"id": f"r{i}", column: c} for i, c in enumerate(cells)]


def test_a_named_refusal_is_believed_only_when_its_condition_is_true_in_the_data():
    unproven = pq_plan_diff._unproven_date_refusal
    exotic, extreme, cap = pq_plan.DATE_EXOTIC_TEXT, pq_plan.DATE_EXTREME_TEXT, pq_plan.DATE_RUN_CAP_TEXT
    value = {"column": "v", "operator": "date_before", "value": "2026-01-05"}
    earliest = {"column": "v", "operator": "is_earliest", "value": ""}
    aware_value = {"column": "v", "operator": "date_after", "value": "2026-01-05T00:00:00Z"}
    odd = _rows("v", ["2026-01-04", "20260105"])
    plain = _rows("v", ["2026-01-04", "2026-02-30", "abc"])
    aware = _rows("v", ["2026-01-04T10:00:00Z", "abc"])
    if transformations._parse_row_date_or_datetime("20260105") is not None:
        assert unproven(odd, value, exotic, None) is None
        assert unproven(odd, earliest, extreme, None) is None
    assert unproven(plain, value, exotic, None) is not None  # nothing unusual in the column
    assert unproven(plain, earliest, extreme, None) is not None
    assert unproven(aware, value, exotic, None) is not None  # an aware cell with a naive value is an ENGINE ERROR
    assert unproven(aware, aware_value, exotic, None) is None  # aware value, only aware cells: the one named case
    assert unproven(odd, aware_value, exotic, None) is not None  # a naive cell with an aware value is an engine error
    assert unproven(aware, earliest, extreme, None) is None  # only aware cells for earliest
    assert unproven(_rows("v", ["2026-01-04", "2026-01-05T10:00:00Z"]), earliest, extreme, None) is not None  # mix: error
    assert unproven(plain, value, "some other sentence", None) is not None  # unnamed
    assert unproven(plain, value, cap, None) is not None  # no cap passed in
    many = _rows("v", ["abc", "def", "ghi", "jkl", "mno"] + ["2026-01-04"])
    assert unproven(many, value, cap, 3) is None
    assert unproven(many, value, cap, 5) is not None  # exactly at the cap is not over it
    repeated = _rows("v", ["abc"] * 50 + ["def"] * 50 + ["2026-01-04"])
    assert unproven(repeated, value, cap, 3) is not None  # the cap counts DISTINCT unusual cells: two here
    assert unproven(repeated, value, cap, 1) is None
    assert unproven(many, {"column": 5, "operator": "date_before", "value": "2026-01-05"}, cap, 3) is not None
    assert unproven(plain, {**value, "operator": "is_earliest"}, exotic, None) is not None  # wrong text for the operator
    assert unproven(odd, value, extreme, None) is not None


def test_the_generator_gives_every_kind_of_column_and_the_same_kinds_hold_no_unusual_cell():
    rnd = random.Random(1)
    for kind in pq_plan_diff.DATE_KINDS:
        cells = pq_plan_diff._date_column(rnd, kind, 40)
        assert len(cells) == 40, kind
        classes = {pq_plan_diff._tool_date_class(c) for c in cells}
        if kind in pq_plan_diff.DATE_SAME_KINDS:
            assert not classes & {"naive", "aware"}, (kind, classes)
        if kind == "all_empty":
            assert classes == {"empty"}
        if kind in ("aware_all",):
            assert classes == {"aware"}
    assert {"safe", "ties", "safe_invalid", "empties", "year0", "hour24", "fractions", "odd", "aware", "aware_only",
            "mixed", "txt", "unparseable", "numbers"} <= set(pq_plan_diff.DATE_KINDS)
    for pool in (pq_plan_diff.DATE_SAFE, pq_plan_diff.DATE_TIES):
        assert all(pq_plan_diff._tool_date_class(c) == "safe" for c in pool), pool
    assert all(pq_plan_diff._tool_date_class(c) == "invalid" for c in pq_plan_diff.DATE_INVALID)
    assert all(pq_plan_diff._tool_date_class(c) == "ignored" for c in pq_plan_diff.DATE_YEAR0)
    assert all(pq_plan_diff._tool_date_class(c) == "aware" for c in pq_plan_diff.DATE_AWARE)


def test_the_value_pools_cover_naive_aware_odd_and_bad_values():
    aware = [transformations._to_comparable_datetime(transformations._parse_row_date_or_datetime(v)).tzinfo is not None
             for v in pq_plan_diff.DATE_AWARE_VALUES]
    assert all(aware)
    assert all(not pq_plan_diff._step_value_is_aware({"value": v}) for v in pq_plan_diff.DATE_NORMAL_VALUES)
    assert all(pq_plan_diff._step_value_is_aware({"value": v}) is None for v in ("abc", "", None, "2026-02-30"))


# ---------------------------------------------------------------------------------------------
# a wrong plan or wrong facts must make the tool fail
# ---------------------------------------------------------------------------------------------

def _rewrite_sql(old: str, new: str, operators=None):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_date(step) and (operators is None or step["operator"] in operators):
            return dataclasses.replace(res, select_sql=res.select_sql.replace(old, new))
        return res

    return rewrite


def test_tool_exits_nonzero_when_the_literal_is_one_microsecond_too_late(monkeypatch, capsys):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        res = real(table_name, headers, step, **kwargs)
        if isinstance(res, pq_plan.PlanSql) and _is_date(step) and "CAST('" in res.select_sql:
            sql = re.sub(r"CAST\('(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.(\d{6})' AS TIMESTAMP\)",
                         lambda m: f"CAST('{m.group(1)}.{int(m.group(2)) + 1:06d}' AS TIMESTAMP)", res.select_sql)
            return dataclasses.replace(res, select_sql=sql)
        return res

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)
    mutant_is_caught(capsys)


@pytest.mark.parametrize("old, new", [(") > CAST(", ") >= CAST("), (") < CAST(", ") <= CAST("), (") >= CAST(", ") > CAST(")])
def test_tool_exits_nonzero_when_a_comparison_is_a_little_wrong(monkeypatch, capsys, old, new):
    _wrap(monkeypatch, _rewrite_sql(old, new))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_earliest_takes_the_latest(monkeypatch, capsys):
    _wrap(monkeypatch, _rewrite_sql("min(", "max(", ["is_earliest"]))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_safe_test_is_missing_from_the_case(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_date(step) and isinstance(step.get("column"), str):
            column_q = pq_plan.quote_identifier(step["column"])
            test = pq_plan.date_cell_ok_sql(column_q)
            assert test in res.select_sql
            # no safe test: every non-empty cell is cast, so a cell that is no date is a loud store error
            return dataclasses.replace(res, select_sql=res.select_sql.replace(test, f"({column_q} IS NOT NULL AND {column_q} <> '')"))
        return res

    _wrap(monkeypatch, rewrite)
    out = mutant_is_caught(capsys)
    assert "create_table_as_select failed" in out


def test_tool_exits_nonzero_when_the_type_error_is_answered_with_a_named_refusal(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error == TYPE_ERROR:
            return pq_plan.PlanRefusal(pq_plan.DATE_EXOTIC_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_type_error_rules_are_dropped_and_sql_is_built(monkeypatch, capsys):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        facts = kwargs.get("facts")
        if facts is not None and _is_date(step) and hasattr(facts, "odd_aware"):
            kwargs["facts"] = dataclasses.replace(facts, odd_aware=0)
        return real(table_name, headers, step, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_cells_with_z_or_an_offset_date_are_treated_as_aware_by_the_facts(monkeypatch, capsys):
    real = pq_facts.date_facts_query

    class AwareQuery(pq_facts.DateFactsQuery):
        def read(self, counts_rows, odd_rows, **kwargs):
            facts = super().read(counts_rows, odd_rows, **kwargs)
            return dataclasses.replace(facts, odd_aware=facts.odd_aware + facts.odd_naive, odd_naive=0)

    def other(table, column):
        query = real(table, column)
        return AwareQuery(table=query.table, column=query.column, counts_sql=query.counts_sql, odd_sql=query.odd_sql)

    monkeypatch.setattr(pq_facts, "date_facts_query", other)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_odd_naive_cells_are_ignored(monkeypatch, capsys):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        facts = kwargs.get("facts")
        if facts is not None and _is_date(step) and hasattr(facts, "odd_naive"):
            kwargs["facts"] = dataclasses.replace(facts, odd_naive=0)
        return real(table_name, headers, step, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_plan_keeps_asking_for_facts(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if kwargs.get("facts") is not None and _is_date(step):
            return pq_plan.PlanNeedsFacts("again", None, table=table_name, column=step.get("column", ""), kind="date_column")
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_column(monkeypatch, capsys):
    real = pq_facts.date_facts_query
    monkeypatch.setattr(pq_facts, "date_facts_query", lambda table, column: real(table, "id"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_table(monkeypatch, capsys):
    real = pq_plan_diff.read_date_facts

    def wrong_table(store, needs, run_cap=None, cancel=None):
        return dataclasses.replace(real(store, needs, run_cap, cancel), table="some_other_table")

    monkeypatch.setattr(pq_plan_diff, "read_date_facts", wrong_table)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_refusal_is_made_where_nothing_is_unusual(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_date(step):
            text = pq_plan.DATE_EXTREME_TEXT if step["operator"].startswith("is_") else pq_plan.DATE_EXOTIC_TEXT
            return pq_plan.PlanRefusal(text)
        return res

    _wrap(monkeypatch, rewrite)
    out = mutant_is_caught(capsys)
    assert "refusal but" in out


def test_tool_exits_nonzero_when_a_run_cap_refusal_is_made_without_a_cap(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_date(step):
            return pq_plan.PlanRefusal(pq_plan.DATE_RUN_CAP_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    out = mutant_is_caught(capsys)
    assert "date-run-cap refusal" in out


def test_tool_exits_nonzero_when_the_cap_is_ignored_by_the_reader(monkeypatch, capsys):
    real = pq_plan_diff.read_date_facts
    monkeypatch.setattr(pq_plan_diff, "read_date_facts", lambda store, needs, run_cap=None, cancel=None: real(store, needs, None, cancel))
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: date filter refusal kind date-run-cap met 0 times" in out, out[-800:]


def test_tool_exits_nonzero_when_the_date_filters_are_always_refused(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_date(step):
            return pq_plan.PlanRefusal(pq_plan.DATE_EXOTIC_TEXT if not step["operator"].startswith("is_") else pq_plan.DATE_EXTREME_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: date operator date_before has 0 'same'" in out, out[-800:]


@pytest.mark.parametrize("operator", pq_plan.DATE_FILTER_OPERATORS)
def test_tool_exits_nonzero_when_one_date_operator_is_always_refused(monkeypatch, capsys, operator):
    text = pq_plan.DATE_EXTREME_TEXT if operator.startswith("is_") else pq_plan.DATE_EXOTIC_TEXT

    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("operator") == operator:
            return pq_plan.PlanRefusal(text)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: date operator {operator} has 0 'same'" in out, out[-800:]


@pytest.mark.parametrize("kind", ["exotic-date", "extreme-date", "date-run-cap"])
def test_tool_exits_nonzero_when_a_refusal_kind_is_never_met(monkeypatch, capsys, kind):
    text = pq_plan_diff.DATE_REFUSAL_KINDS[kind]
    other = next(t for k, t in pq_plan_diff.DATE_REFUSAL_KINDS.items() if k != kind)

    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.reason == text and res.expected_error is None:
            return pq_plan.PlanRefusal(other)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: date filter refusal kind {kind} met 0 times" in out, out[-800:]


@pytest.mark.parametrize("kind", ["type error, naive value", "type error, aware value", "type error, earliest or latest"])
def test_tool_exits_nonzero_when_an_engine_error_kind_is_never_met(monkeypatch, capsys, kind):
    real = pq_plan_diff._note_date

    def skip(tally, k, step, status, detail):
        if status == "engine-error-same" and detail.split(": ", 1)[-1] == TYPE_ERROR:
            before = tally.date_errors.copy()
            real(tally, k, step, status, detail)
            tally.date_errors[kind] = before[kind]
            return
        real(tally, k, step, status, detail)

    monkeypatch.setattr(pq_plan_diff, "_note_date", skip)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: no engine-error-same of the kind '{kind}'" in out, out[-800:]


def test_tool_exits_nonzero_when_no_date_filter_runs_after_a_sort(monkeypatch, capsys):
    monkeypatch.setattr(pq_plan_diff, "_date_prestep", lambda rnd, nrows, column: pq_plan_diff._numeric_prestep(rnd, nrows, column))
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: no date filter ran after a sort" in out, out[-800:]


def test_tool_exits_nonzero_when_the_date_sweep_leaks_an_engine_limit(monkeypatch, capsys):
    real = pq_plan_diff._run_date_seed

    def leaking(*args, **kwargs):
        real(*args, **kwargs)
        monkeypatch.setattr(transformations, "MAX_CELLS", transformations.MAX_CELLS + 1)

    monkeypatch.setattr(pq_plan_diff, "_run_date_seed", leaking)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0 and "leaked" in out, out[-400:]


# ---------------------------------------------------------------------------------------------
# slice S5a fix pass 2: the capped sweep mode and the cap refusal where the engine raised (plan 12.2 point 1b)
# ---------------------------------------------------------------------------------------------

CAP_TEXT = pq_plan.DATE_RUN_CAP_TEXT
RAISED = pq_plan_diff.CAP_REFUSED_ENGINE_RAISED
# unusual cells that never parse (ignored), then one aware cell, then a safe naive one: the engine raises the TypeError
JUNK_THEN_AWARE = ["junk-1", "junk-2", "junk-3", "2026-01-05T10:00:00Z", "2026-01-04"]


def _facts_that_saw_only_junk(monkeypatch, capped=True):
    """The facts of a scan that stopped at the cap after reading only unparseable cells (the order of the real scan
    is not decided, so the test decides it)."""
    monkeypatch.setattr(
        pq_plan_diff, "read_date_facts",
        lambda store, needs, run_cap=None, cancel=None: pq_facts.DateFacts(
            needs.table, needs.column, safe_ok=1, odd_naive=0, odd_aware=0, capped=capped, non_empty=5, odd_ignored=2
        ),
    )


def test_a_cap_refusal_where_the_engine_raised_is_believed_only_when_the_tools_own_count_is_over_the_cap(monkeypatch, tmp_path):
    store, headers, rows = _store(tmp_path, JUNK_THEN_AWARE)
    _facts_that_saw_only_junk(monkeypatch)
    step = _flt("date_before", "2026-01-05")
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", step, "o1", facts_run_cap=2)
    assert status == RAISED and "4 distinct unusual cells" in detail and "cap 2" in detail, (status, detail)
    # exactly at the cap is not over it
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", step, "o2", facts_run_cap=4)
    assert status == "differs" and "not more than the cap 4" in detail, (status, detail)
    # the default cap in force is one million
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", step, "o3")
    assert status == "differs" and "not more than the cap 1000000" in detail, (status, detail)


def test_the_tools_own_count_is_distinct_cells_and_not_the_plans(monkeypatch, tmp_path):
    # 40 cells but only 4 distinct unusual ones, a wrong plan that refuses at cap 2: the engine raised, the count says 4 > 2
    cells = ["junk-1", "junk-2", "junk-3"] * 10 + ["2026-01-05T10:00:00Z", "2026-01-04"]
    store, headers, rows = _store(tmp_path, cells)
    _facts_that_saw_only_junk(monkeypatch)
    status, _, _ = pq_plan_diff.check_step(headers, rows, store, "t", _flt("date_before"), "o1", facts_run_cap=3)
    assert status == RAISED  # 4 distinct (3 junk + the aware cell) is over 3
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _flt("date_before"), "o2", facts_run_cap=4)
    assert status == "differs", (status, detail)  # 32 cells but 4 distinct: not over 4


def test_a_cap_refusal_where_the_engine_raised_another_error_still_differs(monkeypatch, tmp_path):
    store, headers, rows = _store(tmp_path, JUNK_THEN_AWARE)
    _wrap(monkeypatch, lambda res, *a: pq_plan.PlanRefusal(CAP_TEXT) if isinstance(res, pq_plan.PlanSql) else res)
    # the engine raises the value error (not the TypeError) for a value that is no date: the plan would say so first,
    # so the wrapper above is applied to a plan that gives the cap refusal instead
    monkeypatch.setattr(
        pq_plan, "plan_step",
        lambda table, hdrs, step, **kw: pq_plan.PlanNeedsFacts("x", None, table=table, column="v", kind="date_column")
        if "facts" not in kw else pq_plan.PlanRefusal(CAP_TEXT),
    )
    for value in ("abc", ""):
        status, detail, _ = pq_plan_diff.check_step(
            headers, rows, store, "t", _flt("date_before", value), "o1", facts_run_cap=1
        )
        assert status == "differs" and "the engine raised" in detail, (value, status, detail)


def test_a_cap_refusal_where_the_engine_succeeded_stays_an_allowed_named_refusal(monkeypatch, tmp_path):
    store, headers, rows = _store(tmp_path, ["junk-1", "junk-2", "junk-3", "2026-01-04"])
    step = _flt("date_before", "2026-01-05")
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", step, "o1", facts_run_cap=2)
    assert status == "refused" and detail == CAP_TEXT
    assert pq_plan_diff._unproven_date_refusal(rows, step, detail, 2) is None
    assert pq_plan_diff._unproven_date_refusal(rows, step, detail, 3) is not None  # 3 distinct are not over 3


def test_a_proved_type_error_at_the_cap_is_the_engines_error_and_not_the_new_status(tmp_path):
    cells = ["2026-01-05T10:00:00Z", "2026-01-06T10:00:00Z", "2026-01-07T10:00:00Z", "2026-01-04"]
    store, headers, rows = _store(tmp_path, cells)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _flt("date_before"), "o1", facts_run_cap=2)
    assert status == "engine-error-same" and TYPE_ERROR in detail


def test_the_new_status_is_not_a_column_of_the_tables_and_is_never_same():
    assert RAISED not in pq_plan_diff.STATUSES and RAISED != "same"


def test_the_capped_sweep_exits_zero_and_meets_each_of_the_three_floors(capsys):
    for cap in (2, 5):
        assert run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, date_run_cap=cap) == 0
        out = capsys.readouterr().out
        assert f"capped sweep mode (date run cap {cap})" in out
        counts = [int(m) for m in re.findall(r"(?:engine raised the TypeError \(believed by the tool's own count\)|"
                                             r"engine succeeded \(allowed named refusal\)|"
                                             r"proved by the scanned cells\)) = (\d+)", out)]
        assert len(counts) == 3 and all(c >= 3 for c in counts), (cap, counts)


def test_the_normal_sweep_prints_the_new_status_count_and_has_no_capped_line(capsys):
    assert sweep() == 0
    out = capsys.readouterr().out
    assert re.search(r"cap-refused-engine-raised \(cap refusal where the engine raised.*\) = 0\n", out)
    assert "capped sweep mode" not in out


@pytest.mark.parametrize("case", [
    pq_plan_diff.CAP_CASE_RAISED, pq_plan_diff.CAP_CASE_SUCCESS, pq_plan_diff.CAP_CASE_PROVED,
])
def test_the_capped_sweep_fails_when_a_case_is_never_met(monkeypatch, capsys, case):
    real = pq_plan_diff._note_cap_cases

    def skip(tally, status, detail, beyond_cap):
        real(tally, status, detail, beyond_cap)
        tally.date_cap_cases[case] = 0

    monkeypatch.setattr(pq_plan_diff, "_note_cap_cases", skip)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, date_run_cap=2)
    out = capsys.readouterr().out
    assert code != 0 and f"FLOOR: capped sweep case {case!r} met 0 times" in out, out[-600:]


def test_the_capped_sweep_fails_when_the_generator_puts_no_cells_beyond_the_cap(monkeypatch, capsys):
    monkeypatch.setattr(pq_plan_diff, "DATE_CAP_KINDS", [])
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, date_run_cap=2)
    assert code != 0 and "FLOOR: capped sweep case" in capsys.readouterr().out


def test_the_capped_sweep_fails_when_the_cap_is_not_passed_to_the_facts_reader(monkeypatch, capsys):
    real = pq_plan_diff.read_date_facts
    monkeypatch.setattr(pq_plan_diff, "read_date_facts", lambda store, needs, run_cap=None, cancel=None: real(store, needs, None, cancel))
    code = run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, date_run_cap=2)
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: capped sweep case" in out, out[-600:]


def test_the_capped_sweep_fails_when_a_cap_refusal_is_made_where_the_engine_raised_without_enough_cells(monkeypatch, capsys):
    # a plan that refuses with the cap text for every date step the engine raised the TypeError on: with the cap raised
    # to 1000 the tool's own count (a few cells) is never over it, so the tool must report `differs`
    def rewrite(res, table_name, headers, step, kwargs):
        if _is_date(step) and isinstance(res, pq_plan.PlanRefusal) and res.expected_error == TYPE_ERROR:
            return pq_plan.PlanRefusal(CAP_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS, date_run_cap=1000)
    out = capsys.readouterr().out
    assert code != 0 and re.search(r"^FAILED date .*run-cap refusal where the engine raised the TypeError, but the tool counts", out, re.M), out[-800:]


def test_the_capped_sweep_option_needs_the_date_ops_mode(monkeypatch):
    for argv in (["--rows", "30", "--date-run-cap", "2"], ["--rows", "30", "--ops", "sort", "--date-run-cap", "2"],
                 ["--rows", "30", "--ops", "date", "--date-run-cap", "-1"]):
        monkeypatch.setattr("sys.argv", ["pq_plan_diff.py", *argv])
        with pytest.raises(SystemExit) as caught:
            pq_plan_diff.main()
        assert caught.value.code == 2


def test_the_capped_generator_puts_more_distinct_unusual_cells_than_the_cap_before_the_aware_or_naive_cell():
    rnd = random.Random(3)
    for cap in (0, 2, 5):
        for kind in pq_plan_diff.DATE_CAP_KINDS:
            cells = pq_plan_diff._date_column(rnd, kind, 40, cap)
            assert len(cells) == 40
            classes = [pq_plan_diff._tool_date_class(c) for c in cells]
            unusual = [c for c, k in zip(cells, classes) if k in ("naive", "aware", "ignored")]
            assert len(set(unusual)) > cap, (kind, cap)
            if kind in ("cap_junk_aware", "cap_all_aware") or kind.startswith("cap_many_junk"):
                assert "aware" in classes
            if kind == "cap_junk_naive":
                assert "naive" in classes and "aware" not in classes
            if kind == "cap_junk_only":
                assert not {"naive", "aware"} & set(classes)
            if kind == "cap_all_aware":
                assert set(c for c in classes if c in ("naive", "aware", "ignored")) == {"aware"}
            first_usual = classes.index("safe")
            assert all(k in ("naive", "aware", "ignored") for k in classes[:first_usual])  # unusual cells come first


def test_a_column_shorter_than_the_cap_just_holds_what_fits():
    rnd = random.Random(1)
    for n in (0, 1, 2, 5):
        for kind in pq_plan_diff.DATE_CAP_KINDS:
            assert len(pq_plan_diff._date_column(rnd, kind, n, 5)) == n


# ---------------------------------------------------------------------------------------------
# slice S5a fix pass 2: the new generator pools
# ---------------------------------------------------------------------------------------------

NEW_POOL_CELLS = (
    [" 2026-01-05", "2026-01-05 ", " 2026-01-05 10:00", "　2026-01-05", "2026-01-05 ",
     "\x1f2026-01-05", "\x852026-01-05", "2026-01-05T10:00:00,5", "2026-01-05T10:00:00+0400",
     "2026-01-05T10:00:00+04", "2026-01-05T10:00:00-00:00", "2026-01-05T10:00:00z", "2026-01-05T10:00:00.9999995",
     "2026-01-05 10:00:00.99999949", "2026-01-05 10:00:00.999999500"]
)
NEW_POOL_VALUES = ["2026-01-05 ", "2026-01-05 10:00:00.9999995", "2026-01-05T10:00:00,5", "2026-01-05T10:00:00+0400",
                   "2026-01-05T10:00:00+04", "2026-01-05T10:00:00-00:00", "2026-01-05T10:00:00z", "　2026-01-05 "]


def test_the_new_pool_cells_and_values_are_in_the_generator_pools():
    cells = set(pq_plan_diff.DATE_ODD) | set(pq_plan_diff.DATE_AWARE) | set(pq_plan_diff.DATE_FRACTIONS)
    assert set(NEW_POOL_CELLS) <= cells
    values = set(pq_plan_diff.DATE_NORMAL_VALUES) | set(pq_plan_diff.DATE_ODD_VALUES) | set(pq_plan_diff.DATE_AWARE_VALUES)
    assert set(NEW_POOL_VALUES) <= values


@pytest.mark.parametrize("operator", pq_plan.DATE_FILTER_OPERATORS)
def test_every_new_pool_cell_and_value_agrees_with_the_engine_through_the_whole_flow(tmp_path, operator):
    store, headers, rows = _store(tmp_path, ["2026-01-04", "2026-01-06", *NEW_POOL_CELLS])
    values = [""] if operator.startswith("is_") else ["2026-01-05", *NEW_POOL_VALUES]
    for i, value in enumerate(values):
        status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _flt(operator, value), f"o{i}")
        assert status in ("same", "refused", "engine-error-same"), (operator, value, status, detail)
        if status == "refused":
            assert pq_plan_diff.date_refusal_kind(detail) is not None and pq_plan_diff._unproven_date_refusal(
                rows, _flt(operator, value), detail, None) is None, (operator, value, detail)
    # and each cell alone with a naive safe cell, so that each class meets each operator
    for k, cell in enumerate(NEW_POOL_CELLS):
        s2, h2, r2 = _store(tmp_path / f"single{k}", ["2026-01-05", cell])
        for value in values:
            status, detail, _ = pq_plan_diff.check_step(h2, r2, s2, "t", _flt(operator, value), "o9")
            assert status in ("same", "refused", "engine-error-same"), (cell, operator, value, status, detail)
