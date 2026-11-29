"""Tests of the proof tool (tools/pq_plan_diff.py) for sort_rows, slice E2a-2 part S3.

The tool must exit 0 on the real plan and non-zero when a wrong plan or wrong facts are put in its place (a mutant
injected through monkeypatch inside the test, never by editing the source).
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from analytics_studio.store import DuckStore, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import CollationError, engine_limit_snapshot, run_sweeps

ITERS = 40  # enough for every kind of column, both directions, every refusal kind and every chain at 30 rows
OPS = ["sort_rows"]


def sweep(**kwargs) -> int:
    return run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, **kwargs)


def mutant_is_caught(capsys) -> None:
    """The sweep exits non-zero because a variant differs (not because of a floor or a leak)."""
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=0, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(r"^FAILED sort", out, re.M), f"no differing sort reported:\n{out[-800:]}"


def _wrap(monkeypatch, rewrite):
    """Replace plan_step by a version that rewrites the result of the real plan (it keeps the facts argument)."""
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_sort(step) -> bool:
    return isinstance(step, dict) and step.get("op") == "sort_rows"


def _sql_rewrite(change, *, only: str | None = None):
    """A rewrite that changes the SQL of every sort plan (only the 'numeric' or 'text' path when ``only`` is given)."""
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_sort(step):
            numeric = "DECIMAL(38,18)" in res.select_sql
            if only is None or (only == "numeric") == numeric:
                return dataclasses.replace(res, select_sql=change(res.select_sql, step))
        return res
    return rewrite


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"], [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def _sort(direction="asc", column="v"):
    return {"op": "sort_rows", "column": column, "direction": direction}


# ---------------------------------------------------------------------------------------------
# the real plan
# ---------------------------------------------------------------------------------------------

def test_tool_exits_zero_on_the_sort_sweep_prints_every_count_and_leaks_no_engine_limit(capsys):
    before = engine_limit_snapshot()
    assert sweep() == 0
    out = capsys.readouterr().out
    assert engine_limit_snapshot() == before
    for direction in ("asc", "desc"):
        for family in ("numeric", "text"):
            match = re.search(rf"{direction}/{family}=(\d+)", out)
            assert match and int(match.group(1)) >= 3, f"no 'same' count for {direction}/{family}:\n{out[-1500:]}"
    assert re.search(r"^sort_rows\s+[1-9]\d*\s", out, re.M)
    for kind in pq_plan_diff.SORT_REFUSAL_KINDS:
        assert f"'{kind}'" in out
    for chain in ("after a row step", "sort after a sort", "row step after a sort"):
        assert f"'{chain}'" in out
    assert "512-column table sort_rows: same" in out and "513-column table sort_rows: engine-error-same" in out


def test_the_default_sweep_includes_the_sort_and_keeps_the_other_ops(capsys):
    assert run_sweeps([30], {30: [1]}, iters=8, min_floor=0) == 0
    out = capsys.readouterr().out
    assert re.search(r"^sort_rows\s+\d+", out, re.M) and re.search(r"^keep_top_rows\s+\d+", out, re.M)


def test_the_value_ops_option_does_not_run_the_sort(capsys):
    assert run_sweeps([30], {30: [1]}, iters=8, min_floor=0, ops=pq_plan_diff.VALUE_OPS) == 0
    assert "sort_rows" not in capsys.readouterr().out


def test_the_sort_refusal_kinds_and_directions_are_in_the_tool():
    assert set(pq_plan_diff.SORT_REFUSAL_KINDS.values()) == {pq_plan.SORT_EXOTIC_NUMBER_TEXT, pq_plan.RUN_CAP_TEXT}
    assert pq_plan_diff.SORT_DIRECTIONS == ["asc", "desc"]
    assert set(pq_plan_diff.SORT_KINDS) >= set(pq_plan_diff.NUM_KINDS)
    assert "sort_rows" in pq_plan_diff.Tally().by_op


def test_check_step_runs_the_facts_flow_for_a_sort_and_reports_each_status(tmp_path):
    check = pq_plan_diff.check_step
    store, headers, rows = _store(tmp_path, ["10", "9", "", "2"])
    assert check(headers, rows, store, "t", _sort("asc"), "o1")[0] == "same"
    assert check(headers, rows, store, "t", _sort("desc"), "o1b")[0] == "same"
    store, headers, rows = _store(tmp_path / "b", ["10", "9", "abc"])
    assert check(headers, rows, store, "t", _sort("desc"), "o2")[0] == "same"
    status, detail, _ = check(headers, rows, store, "t", _sort("sideways"), "o3")
    assert status == "engine-error-same" and detail.endswith("direction must be 'asc' or 'desc'.")
    status, detail, _ = check(headers, rows, store, "t", _sort("asc", "zz"), "o4")
    assert status == "engine-error-same" and detail.endswith("Column 'zz' does not exist.")
    store, headers, rows = _store(tmp_path / "c", ["1", "1e5", "3"])
    status, detail, _ = check(headers, rows, store, "t", _sort(), "o5")
    assert (status, pq_plan_diff.sort_refusal_kind(detail)) == ("refused", "exotic-number")
    store, headers, rows = _store(tmp_path / "d", ["1e5", "1e6", "1e7"])
    status, detail, _ = check(headers, rows, store, "t", _sort(), "o6", facts_run_cap=1)
    assert (status, pq_plan_diff.sort_refusal_kind(detail)) == ("refused", "run-cap")


def test_a_named_sort_refusal_is_believed_only_when_its_condition_is_true_in_the_data():
    rows_plain = [{"id": "r0", "v": "3"}, {"id": "r1", "v": "1"}]
    rows_exotic = [{"id": "r0", "v": "3"}, {"id": "r1", "v": "1e5"}]
    rows_word = [{"id": "r0", "v": "1e5"}, {"id": "r1", "v": "word"}]
    check = pq_plan_diff._unproven_sort_refusal
    exotic, cap = pq_plan.SORT_EXOTIC_NUMBER_TEXT, pq_plan.RUN_CAP_TEXT
    assert check(rows_exotic, _sort(), exotic, None) is None
    assert "no unusual number" in check(rows_plain, _sort(), exotic, None)
    assert "no number" in check(rows_word, _sort(), exotic, None)
    assert "no run cap" in check(rows_exotic, _sort(), cap, None)
    assert "no more than" in check(rows_exotic, _sort(), cap, 5)
    assert check(rows_exotic, _sort(), cap, 0) is None
    assert "unnamed" in check(rows_exotic, _sort(), "cannot do it today", None)
    assert "column" in check(rows_exotic, _sort(column=None), exotic, None)


# ---------------------------------------------------------------------------------------------
# the text order depends on the store's default ordering: the tool refuses to run when it is not the plain one
# ---------------------------------------------------------------------------------------------

def test_the_tool_fails_loudly_when_the_default_collation_is_not_empty(tmp_path):
    store, headers, rows = _store(tmp_path, ["b", "A", "a"])
    pq_plan_diff.require_code_point_order(store)  # the plain setting passes
    store._conn.execute("SET default_collation='NOCASE'")
    with pytest.raises(CollationError, match="default_collation"):
        pq_plan_diff.require_code_point_order(store)
    with pytest.raises(CollationError, match="default_collation"):
        pq_plan_diff.check_step(headers, rows, store, "t", _sort(), "o1")
    with pytest.raises(CollationError, match="default_collation"):
        pq_plan_diff._run_sort_seed(store, tmp_path, 30, 1, 5, pq_plan_diff.Tally())


def test_a_changed_default_collation_is_a_real_difference_for_the_text_sort(tmp_path, monkeypatch):
    """Why the check exists: with another collation the same SQL orders text differently from the engine. The plan's
    SQL itself is hardened (COLLATE "BINARY"), so this test strips that again to show what the check protects."""
    store, headers, rows = _store(tmp_path, ["b", "A", "a", "B"])
    store._conn.execute("SET default_collation='NOCASE'")
    monkeypatch.setattr(pq_plan_diff, "require_code_point_order", lambda store: None)  # what removing the check does
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: sql.replace(' COLLATE "BINARY"', "")))
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _sort(), "o1")
    assert status == "differs", (status, detail)


# ---------------------------------------------------------------------------------------------
# a wrong plan or wrong facts must make the tool fail
# ---------------------------------------------------------------------------------------------

def test_tool_exits_nonzero_when_the_text_sort_lowercases(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: re.sub(r'ELSE ("\w+") COLLATE "BINARY" END (ASC|DESC)', r"ELSE lower(\1) END \2", sql), only="text"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_empty_cells_come_first_in_descending(monkeypatch, capsys):
    def change(sql, step):
        return sql.replace("THEN 1 ELSE 0 END", "THEN 0 ELSE 1 END") if step["direction"] == "desc" else sql

    _wrap(monkeypatch, _sql_rewrite(change))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_ties_are_broken_by_rn_descending_on_descending(monkeypatch, capsys):
    def change(sql, step):
        return sql.replace(', "__rn" ASC) - 1', ', "__rn" DESC) - 1') if step["direction"] == "desc" else sql

    _wrap(monkeypatch, _sql_rewrite(change))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_there_is_no_tie_break(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: sql.replace(', "__rn" ASC) - 1', ') - 1')))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_numeric_path_is_chosen_for_a_column_with_mostly_numbers(monkeypatch, capsys):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        facts = kwargs.get("facts")
        if _is_sort(step) and facts is not None and facts.first_bad_cell is not None and facts.safe * 2 > facts.non_empty:
            kwargs["facts"] = dataclasses.replace(facts, first_bad_cell=None, first_bad_rn=None, safe=facts.non_empty)
        return real(table_name, headers, step, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_cell_of_spaces_counts_as_empty(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: re.sub(r'("\w+") = \'\'', r"trim(\1) = ''", sql)))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_unusual_number_forms_are_sorted_instead_of_refused(monkeypatch, capsys):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        facts = kwargs.get("facts")
        if _is_sort(step) and facts is not None and facts.first_bad_cell is None and facts.exotic > 0:
            kwargs["facts"] = dataclasses.replace(facts, exotic=0, safe=facts.non_empty)
        return real(table_name, headers, step, **kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_text_path_is_used_for_every_column(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: re.sub(r'CAST\(trim\(("\w+")\) AS DECIMAL\(38,18\)\)', r"\1", sql), only="numeric"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_numbers_keep_only_ten_fraction_digits(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: sql.replace("DECIMAL(38,18)", "DECIMAL(38,10)"), only="numeric"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_rows_are_not_renumbered(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(
        lambda sql, step: re.sub(r'CAST\(row_number\(\) OVER \(.*\) - 1 AS BIGINT\) AS "__rn"', '"__rn"', sql)
    ))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_new_position_is_taken_from_the_source_order(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(
        lambda sql, step: re.sub(r"OVER \(ORDER BY .*\) - 1 AS", 'OVER (ORDER BY "__rn") - 1 AS', sql)
    ))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_direction_is_ignored(monkeypatch, capsys):
    _wrap(monkeypatch, _sql_rewrite(lambda sql, step: sql.replace(" DESC,", " ASC,")))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_table(monkeypatch, capsys):
    real = pq_plan_diff.read_numeric_facts

    def wrong_table(store, needs, run_cap=None):
        return dataclasses.replace(real(store, needs, run_cap), table="some_other_table")

    monkeypatch.setattr(pq_plan_diff, "read_numeric_facts", wrong_table)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_facts_are_read_from_the_wrong_column(monkeypatch, capsys):
    from analytics_studio.store import pq_facts

    real = pq_facts.numeric_facts_query
    monkeypatch.setattr(pq_facts, "numeric_facts_query", lambda table, column: real(table, "id"))
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_sort_is_refused_with_an_unnamed_reason(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_sort(step):
            return pq_plan.PlanRefusal("cannot do it today")
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_a_sort_is_refused_for_a_reason_that_is_not_true_in_the_data(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_sort(step) and step["direction"] == "desc":
            return pq_plan.PlanRefusal(pq_plan.SORT_EXOTIC_NUMBER_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_plan_claims_an_engine_error_that_is_not_the_engines(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.expected_error and _is_sort(step):
            return pq_plan.PlanRefusal(res.expected_error + " ", expected_error=res.expected_error + " ")
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_the_plan_keeps_asking_for_facts(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if kwargs.get("facts") is not None and _is_sort(step):
            return pq_plan.PlanNeedsFacts("again", None, table=table_name, column=step.get("column", ""))
        return res

    _wrap(monkeypatch, rewrite)
    mutant_is_caught(capsys)


def test_tool_exits_nonzero_when_every_sort_is_refused_by_name_and_the_floors_say_so(monkeypatch, capsys):
    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanSql) and _is_sort(step):
            return pq_plan.PlanRefusal(pq_plan.RUN_CAP_TEXT)
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0 and "FLOOR: sort asc on numeric columns has 0 'same'" in out, out[-800:]
    assert "FLOOR: sort desc on text columns has 0 'same'" in out, out[-800:]


def test_tool_exits_nonzero_when_a_direction_and_family_never_reach_the_floor(capsys):
    code = run_sweeps([30], {30: [1]}, iters=ITERS, min_floor=10**6, ops=OPS)
    out = capsys.readouterr().out
    assert code != 0
    for direction in ("asc", "desc"):
        for family in ("numeric", "text"):
            assert f"FLOOR: sort {direction} on {family} columns has" in out, out[-800:]


@pytest.mark.parametrize("kind", ["exotic-number", "run-cap"])
def test_tool_exits_nonzero_when_a_sort_refusal_kind_is_never_met(monkeypatch, capsys, kind):
    text = pq_plan_diff.SORT_REFUSAL_KINDS[kind]
    other = next(t for k, t in pq_plan_diff.SORT_REFUSAL_KINDS.items() if k != kind)

    def rewrite(res, table_name, headers, step, kwargs):
        if isinstance(res, pq_plan.PlanRefusal) and res.reason == text and res.expected_error is None:
            return pq_plan.PlanRefusal(other)
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0, out[-800:]
    assert f"FLOOR: sort refusal kind {kind} met 0 times" in out or "refusal but" in out, out[-800:]


def test_tool_exits_nonzero_when_the_sort_sweep_leaks_an_engine_limit(monkeypatch, capsys):
    real = pq_plan_diff._run_sort_seed

    def leaking(*args, **kwargs):
        real(*args, **kwargs)
        monkeypatch.setattr(pq_plan_diff.transformations, "MAX_DATA_ROWS", 7)

    monkeypatch.setattr(pq_plan_diff, "_run_sort_seed", leaking)
    code = sweep()
    assert code != 0 and "FAILED the engine limits leaked" in capsys.readouterr().out
