"""Tests of the proof tool (tools/pq_plan_diff.py) for convert_type to date, datetime, whole_number, decimal_number and
boolean (slice E2b-2a).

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

ITERS = 40
OPS = ["convert_type"]
TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in pq_plan_diff.CONVERT_DIFF_EXCLUDED_TYPES]


def sweep(**kwargs) -> int:
    return run_sweeps([30], {30: [1]}, iters=ITERS, ops=OPS, **kwargs)


def failed_lines(capsys) -> str:
    out = capsys.readouterr().out
    return "\n".join(line for line in out.splitlines() if line.startswith("FAILED"))


def mutant_is_caught(capsys, pattern: str = r"^FAILED convert_type") -> str:
    """The sweep exits non-zero because a variant differs (not because of a floor or a leak)."""
    code = sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0, "the tool exited 0 although the plan is wrong"
    assert re.search(pattern, out, re.M), f"no differing variant reported:\n{out[-700:]}"
    return out


def _wrap(monkeypatch, rewrite):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_new_convert(step) -> bool:
    return isinstance(step, dict) and step.get("op") == "convert_type" and step.get("type") in TYPES


def _store(tmp_path, cells):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    if cells:
        store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    return store, ["id", "v"], [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]


def _step(type_name, column="v"):
    return {"op": "convert_type", "column": column, "type": type_name}


# --- the real plan ----------------------------------------------------------------------------------------------------

def test_the_tool_exits_zero_on_the_convert_sweep_meets_every_floor_and_leaks_no_engine_limit(capsys):
    before = engine_limit_snapshot()
    assert sweep() == 0
    out = capsys.readouterr().out
    assert engine_limit_snapshot() == before
    assert "FAILED" not in out and "FLOOR" not in out, out[-1500:]
    for type_name in TYPES:
        match = re.search(rf"^  {type_name}\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\{{.*\}})", out, re.M)
        assert match, f"no row for {type_name}:\n{out[-2500:]}"
        same, refused, error_same, differs, crash, with_errors = (int(match.group(i)) for i in range(1, 7))
        assert same >= 3 and with_errors >= 2 and differs == 0 and crash == 0
        for kind in ("run-cap", "converted-again"):  # UX31 OI-755: the pools' odd cells convert, no unusual-form
            assert re.search(rf"'{kind}': [1-9]", match.group(7)), (type_name, kind, match.group(7))
    assert "convert_type rewriting types, run after an earlier step" in out


def test_the_old_convert_section_still_runs_and_only_time_any_and_number_are_refusals(capsys):
    assert pq_plan_diff.CONVERT_OTHER_TYPES == ["number", "time", "any"]
    assert sweep() == 0
    out = capsys.readouterr().out
    assert re.search(r"convert_type named refusals by type \{'number': \d+, 'time': \d+, 'any': \d+\}", out)


def test_the_tool_lists_the_types_the_plan_rewrites_and_the_three_refusal_kinds():
    # B1-2 (option B): the error-cell refusal is retired; the three named refusals stay.
    assert pq_plan_diff.CONVERT_NEW_TYPES == TYPES
    assert pq_plan_diff.CONVERT_NEW_REFUSAL_KINDS == {
        "unusual-form": pq_plan.CONVERT_UNUSUAL_TEXT,
        "run-cap": pq_plan.CONVERT_RUN_CAP_TEXT, "converted-again": pq_plan.CONVERT_AGAIN_TEXT,
    }
    assert set(pq_plan_diff.CONV_POOLS) == set(TYPES)
    assert pq_plan_diff.CONVERT_NEW_CAP == 5


def test_a_convert_chain_runs_after_a_sort_and_after_row_dropping_steps(capsys):
    assert sweep() == 0
    out = capsys.readouterr().out
    chains = eval(re.search(r"run after an earlier step: (\{.*\})", out).group(1))
    for op in ("sort_rows", "keep_top_rows", "remove_top_rows"):
        assert chains.get(op, 0) >= 1, chains


def test_the_default_sweep_runs_the_new_convert_section_too(capsys):
    code = run_sweeps([30], {30: [1]}, iters=6, min_floor=0, ops=None)
    assert code == 0
    assert "convert_type to the rewriting types" in capsys.readouterr().out
    code = run_sweeps([30], {30: [1]}, iters=6, min_floor=0, ops=pq_plan_diff.VALUE_OPS)
    assert "convert_type to the rewriting types" not in capsys.readouterr().out
    assert code == 0


# --- the pools and the tool's own classification ----------------------------------------------------------------------

@pytest.mark.parametrize("type_name", TYPES)
def test_every_pool_cell_has_the_class_its_pool_name_says(type_name):
    pool = pq_plan_diff.CONV_POOLS[type_name]
    for cell in pool["safe"]:
        assert pq_plan_diff._tool_convert_class(cell, type_name) == "safe", cell
    for cell in pool["fail"]:
        assert pq_plan_diff._tool_convert_class(cell, type_name) == "fails", cell
    for cell in pool["complex"]:
        assert pq_plan_diff._tool_convert_class(cell, type_name) == "fails", cell
    # F2-3: blank, spaces-only and null text are null cells for every rewriting type
    for cell in pool["null"]:
        assert pq_plan_diff._tool_convert_class(cell, type_name) == "null", repr(cell)
    parses = [c for c in pool["odd"] if pq_plan_diff._tool_convert_class(c, type_name) == "parses"]
    assert len(parses) >= 3, parses  # enough unusual forms the engine converts, on any Python
    assert pq_plan_diff._tool_convert_class("", type_name) == "null"  # F2-3: blank is null, not an error cell
    assert pq_plan_diff._tool_convert_class(None, type_name) == "null"


@pytest.mark.parametrize("type_name", TYPES)
def test_every_column_kind_is_generated_with_the_cells_it_needs(type_name):
    import random

    rnd = random.Random(3)
    for kind in pq_plan_diff.CONV_COLUMN_KINDS:
        cells = pq_plan_diff._conv_new_column(rnd, type_name, kind, 30)
        assert len(cells) == 30
        classes = {pq_plan_diff._tool_convert_class(c, type_name) for c in cells}
        if kind == "clean":
            assert classes == {"safe"}
        if kind == "all_empty":
            assert classes == {"null"}
        if kind == "all_error":
            assert classes <= {"fails", "null"}
        if kind == "odd_mix":
            assert "parses" in classes
        if kind == "complex_err":
            assert any(pq_plan_diff._tool_convert_class(c, type_name) == "fails" and c for c in cells)
        if kind == "cap":
            assert len({c for c in cells if pq_plan_diff._tool_convert_class(c, type_name) == "fails"}) > pq_plan_diff.CONVERT_NEW_CAP
        if kind == "again":
            assert any(c.startswith("Error: Cannot convert value") for c in cells)
    assert pq_plan_diff._conv_new_column(rnd, type_name, "clean_err", 0) == []


def test_the_tool_decides_whether_a_cell_is_tiny_with_its_own_code_not_the_plans_pattern():
    assert pq_plan_diff._tool_convert_class("0.000001", "decimal_number") == "safe"
    assert pq_plan_diff._tool_convert_class("0.0000001", "decimal_number") == "parses"
    assert pq_plan_diff._tool_convert_class("-0.0000001", "decimal_number") == "parses"
    assert pq_plan_diff._tool_convert_class("0.0000000", "decimal_number") == "safe"


RETIRED_ERROR_CELL_SENTENCE = (
    "The column holds values that cannot be converted, and the store cannot write the error cell for them exactly yet."
)


@pytest.mark.parametrize("reason,rows,column,type_name,cap,believed", [
    (pq_plan.CONVERT_UNUSUAL_TEXT, ["true", "x"], "v", "boolean", 10, False),
    (pq_plan.CONVERT_UNUSUAL_TEXT, ["true", "\ttrue"], "v", "boolean", 10, True),
    # B1-2 (option B): the error-cell refusal is retired, so its sentence is never a believed named refusal (it is a
    # differs in the tool); the four rows used to expect True where the error cells were present. The sentence is
    # written here as text: the constant was removed with the error-cell refusal.
    (RETIRED_ERROR_CELL_SENTENCE, ["true", "x"], "v", "boolean", 10, False),
    (RETIRED_ERROR_CELL_SENTENCE, ["true", "é"], "v", "boolean", 10, False),
    (RETIRED_ERROR_CELL_SENTENCE, ["true", "\t"], "it's", "boolean", 10, False),
    (RETIRED_ERROR_CELL_SENTENCE, ["true", "false"], "it's", "boolean", 10, False),
    (pq_plan.CONVERT_RUN_CAP_TEXT, ["a", "b", "c"], "v", "boolean", 3, False),
    (pq_plan.CONVERT_RUN_CAP_TEXT, ["a", "b", "c", "a"], "v", "boolean", 2, True),
    (pq_plan.CONVERT_AGAIN_TEXT, ["true", "Error: Cannot convert value 'x' in row 1 of column 'v' to boolean."], "v", "boolean", 9, True),
    (pq_plan.CONVERT_AGAIN_TEXT, ["true", "false"], "v", "boolean", 9, False),
    ("Some other sentence.", ["true"], "v", "boolean", 9, False),
])
def test_a_named_refusal_is_believed_only_when_its_condition_is_true_in_the_data(reason, rows, column, type_name, cap, believed):
    data = [{"v": c} for c in rows]
    if column != "v":
        data = [{column: c} for c in rows]
    problem = pq_plan_diff._unproven_convert_refusal(reason, data, column, type_name, cap)
    assert (problem is None) is believed, problem


# --- check_step on hand-built tables ----------------------------------------------------------------------------------

def test_check_step_says_same_for_a_clean_column_and_for_a_column_with_error_cells(tmp_path):
    # B1-2 (plan 13.11, option B): the unconvertible "x" is an engine error cell and a NULL in the store, so the
    # comparison is none-aware; before B1-2 the store was expected to write the engine's error text here.
    store, headers, rows = _store(tmp_path, ["true", "x", "FALSE", ""])
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("boolean"), "out", none_aware=True)
    assert (status, detail) == ("same", "match")


def test_check_step_gives_engine_error_same_for_a_missing_column_and_a_bad_type(tmp_path):
    store, headers, rows = _store(tmp_path, ["true"])
    for step in (_step("boolean", "zz"), _step("Boolean")):
        status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", step, "out")
        assert status == "engine-error-same", (step, detail)


def test_check_step_refuses_by_name_where_the_engine_succeeds_and_the_condition_holds(tmp_path):
    store, headers, rows = _store(tmp_path, ["true", "\ttrue"])
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("boolean"), "out")
    assert status == "same", detail  # UX31 OI-755: a refusal before


# --- deliberately wrong plans make the tool exit non-zero -------------------------------------------------------------

def test_the_tool_catches_a_plan_that_keeps_leading_zeros_of_a_whole_number(monkeypatch, capsys):
    real = pq_plan._convert_value_sql
    monkeypatch.setattr(pq_plan, "_convert_value_sql", lambda t, c: f"trim({c})" if t == "whole_number" else real(t, c))
    mutant_is_caught(capsys)


def test_the_tool_catches_a_plan_that_keeps_the_plus_sign(monkeypatch, capsys):
    real = pq_plan._convert_value_sql
    monkeypatch.setattr(pq_plan, "_convert_value_sql", lambda t, c: f"CAST(trim({c}) AS VARCHAR)" if t == "decimal_number" else real(t, c))
    mutant_is_caught(capsys)


def test_the_tool_catches_a_plan_that_writes_true_for_TRUE(monkeypatch, capsys):
    real = pq_plan._convert_value_sql
    monkeypatch.setattr(pq_plan, "_convert_value_sql",
                        lambda t, c: f"CASE upper(trim({c})) WHEN 'TRUE' THEN 'True' ELSE 'False' END" if t == "boolean" else real(t, c))
    mutant_is_caught(capsys)


def test_the_tool_catches_a_datetime_zero_fraction_written_out(monkeypatch, capsys):
    real = pq_plan._convert_value_sql

    def padded(t, c):
        if t == "datetime":
            return f"strftime(CAST(trim({c}) AS TIMESTAMP), '%Y-%m-%dT%H:%M:%S.%f')"
        return real(t, c)

    monkeypatch.setattr(pq_plan, "_convert_value_sql", padded)
    mutant_is_caught(capsys)


def _aware_date_mutant(monkeypatch, shifted: bool):
    """An aware cell treated as safe: its date part is taken as written (the engine's rule) or after a shift to UTC."""
    real_safe, real_value = pq_plan.convert_safe_sql, pq_plan._convert_value_sql
    aware = r"^[ ]*[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}[ ]*$"

    def safe(t, c):
        base = real_safe(t, c)
        return f"({base} OR regexp_full_match({c}, '{aware}'))" if t == "date" else base

    def value(t, c):
        if t != "date":
            return real_value(t, c)
        shifted_text = f"substr(CAST(CAST(trim({c}) AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS VARCHAR), 1, 10)"
        return f"CASE WHEN regexp_full_match({c}, '{aware}') THEN {shifted_text if shifted else f'substr(trim({c}), 1, 10)'} ELSE substr(trim({c}), 1, 10) END"

    monkeypatch.setattr(pq_plan, "convert_safe_sql", safe)
    monkeypatch.setattr(pq_facts, "convert_safe_sql", safe)
    monkeypatch.setattr(pq_plan, "_convert_value_sql", value)


def test_the_tool_catches_an_aware_date_shifted_to_utc(monkeypatch, tmp_path):
    store, headers, rows = _store(tmp_path, ["2026-01-05T23:00:00-05:00", "2026-01-05"])
    _aware_date_mutant(monkeypatch, shifted=True)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("date"), "out")
    assert status == "differs" and "2026-01-06" in detail, (status, detail)


# F2-3 retarget: the engine now makes an error cell of an aware timestamp for a date, so the mutant without the shift
# is caught too (it writes a date where the engine writes the error text); the shift is no longer the only catch.
def test_the_aware_date_mutant_without_the_shift_is_caught_because_the_engine_makes_an_error_cell(monkeypatch, tmp_path):
    store, headers, rows = _store(tmp_path, ["2026-01-05T23:00:00-05:00", "2026-01-05"])
    _aware_date_mutant(monkeypatch, shifted=False)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("date"), "out")
    assert status == "differs" and "Cannot convert value '2026-01-05T23:00:00-05:00'" in detail, (status, detail)


def _old_error_text_plan(res, step, row_expr):
    """B1-2 retarget (plan 13.11 retired the error text): the plan of the old option A, which wrote the engine's error
    text for an unconvertible cell. ``row_expr`` is the row number's SQL, or None for no row number. Written here, apart
    from the production code, so the mutant is the same SQL whatever the plan now writes."""
    if not (_is_new_convert(step) and isinstance(res, pq_plan.PlanSql)):
        return res
    column = step["column"]
    head = f"'Error: Cannot convert value ''' || \"{column}\" || ''' in row '"
    tail = f"|| ' of column ''{column}'' to {step['type']}.'"
    text = f"{head} || CAST({row_expr} AS VARCHAR) {tail}" if row_expr is not None else f"{head} {tail}"
    return dataclasses.replace(res, select_sql=res.select_sql.replace(
        f'ELSE NULL END AS "{column}"', f'ELSE {text} END AS "{column}"'))


def test_the_tool_catches_retired_error_text_written_without_a_row_number(monkeypatch, capsys):
    # B1-2: retargeted from "the row number is dropped from the store's error text" (no such text is written now).
    _wrap(monkeypatch, lambda res, t, h, step, kw: _old_error_text_plan(res, step, None))
    mutant_is_caught(capsys)


@pytest.mark.parametrize("wrong", ["\"__rn\" + 0", "\"__rn\" + 2", "\"__rn\" - 1"])
def test_the_tool_catches_retired_error_text_with_a_row_number_that_is_off(monkeypatch, capsys, wrong):
    # B1-2: retargeted to the retired error text with a row number that is off by the parametrised amount.
    _wrap(monkeypatch, lambda res, t, h, step, kw: _old_error_text_plan(res, step, wrong))
    mutant_is_caught(capsys)


# F2-3 retarget: blank and null cells are real NULLs in the store; the mutant writes an empty string where the NULL
# belongs (the tool must tell None from "").
def test_the_tool_catches_an_empty_cell_accepted_as_clean(monkeypatch, capsys):
    def accept_empty(res, t, h, step, kw):
        if _is_new_convert(step) and isinstance(res, pq_plan.PlanSql):
            return dataclasses.replace(res, select_sql=res.select_sql.replace(" THEN NULL WHEN ", " THEN '' WHEN "))
        return res

    _wrap(monkeypatch, accept_empty)
    mutant_is_caught(capsys)


def _facts_mutant(monkeypatch, change):
    real = pq_facts.ConvertFactsQuery.read

    def read(self, *args, **kwargs):
        return change(real(self, *args, **kwargs))

    monkeypatch.setattr(pq_facts.ConvertFactsQuery, "read", read)


def test_the_tool_catches_odd_cells_ignored_by_the_facts(monkeypatch, capsys):
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, unusual=0, unusual_samples=()))
    mutant_is_caught(capsys)


def test_inexact_error_cells_ignored_by_the_facts_change_nothing_any_more(monkeypatch, capsys):
    # B1-2 retarget (plan 13.11, option B): the store no longer refuses an inexact error cell, so `inexact` only feeds
    # the facts' own validity check (a count at most `fails`, which an inexact=0 mutant still satisfies). The mutant is
    # inert, and the sweep must say so by exiting 0; before B1-2 this mutant had to be caught.
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, inexact=0))
    assert sweep(min_floor=0) == 0, capsys.readouterr().out[-1500:]


def test_the_tool_catches_a_cap_that_silently_passes(monkeypatch, tmp_path):
    """A column with unusual forms the engine converts, more distinct odd cells than the cap: a reader that says it
    was not capped lets the store write error cells where the engine converts."""
    cells = ["true", "\ttrue"] + [f"j{i}" for i in range(60)]
    store, headers, rows = _store(tmp_path, cells)
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("boolean"), "out", facts_run_cap=3)
    assert (status, detail) == ("refused", pq_plan.CONVERT_RUN_CAP_TEXT)
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, capped=False))
    status, detail, _ = pq_plan_diff.check_step(headers, rows, store, "t", _step("boolean"), "out", facts_run_cap=3)
    assert status == "differs", (status, detail)


def test_the_tool_catches_a_cap_that_silently_passes_in_the_sweep(monkeypatch, capsys):
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, capped=False))
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0 and re.search(r"^(FAILED|FLOOR)", out, re.M)


def test_the_tool_catches_an_unparseable_odd_cell_counted_as_parseable(monkeypatch, capsys):
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, unusual=f.unusual + f.fails, fails=0, inexact=0))
    mutant_is_caught(capsys, r"^FAILED convert_type")


def test_the_tool_catches_facts_of_the_wrong_table(monkeypatch, capsys):
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, table=f.table + "_x"))
    mutant_is_caught(capsys)


def test_the_tool_catches_facts_of_the_wrong_target(monkeypatch, capsys):
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, target="text"))
    mutant_is_caught(capsys)


def test_the_floor_catches_a_converted_again_column_that_is_not_refused_as_such(monkeypatch, capsys):
    """The plan still refuses (the error text holds a quote, so the error cell is not writable), but not by the
    converted-again sentence: the per-type floor for that kind fails."""
    _facts_mutant(monkeypatch, lambda f: dataclasses.replace(f, already_error=0))
    assert sweep() != 0
    out = capsys.readouterr().out
    assert "met no named refusal of the kind converted-again" in out


def test_the_tool_catches_a_refusal_of_a_kind_whose_condition_is_not_true(monkeypatch, capsys):
    _wrap(monkeypatch, lambda res, t, h, step, kw: pq_plan.PlanRefusal(pq_plan.CONVERT_UNUSUAL_TEXT)
          if _is_new_convert(step) and isinstance(res, pq_plan.PlanSql) else res)
    out = mutant_is_caught(capsys)
    assert "unproven refusal unusual-form" in out


def test_the_tool_catches_a_refusal_with_another_sentence(monkeypatch, capsys):
    _wrap(monkeypatch, lambda res, t, h, step, kw: pq_plan.PlanRefusal("Not now.")
          if _is_new_convert(step) and isinstance(res, pq_plan.PlanRefusal) and res.expected_error is None
          and not isinstance(res, pq_plan.PlanNeedsFacts) else res)
    out = mutant_is_caught(capsys)
    assert "unexpected reason" in out


def test_the_tool_catches_an_engine_text_that_is_not_the_engines(monkeypatch, capsys):
    _wrap(monkeypatch, lambda res, t, h, step, kw: dataclasses.replace(res, expected_error=res.expected_error + " ", reason=res.reason + " ")
          if _is_new_convert(step) and isinstance(res, pq_plan.PlanRefusal) and res.expected_error is not None else res)
    mutant_is_caught(capsys)


def test_the_floors_fail_when_every_rewriting_convert_is_refused_by_name(monkeypatch, capsys):
    _wrap(monkeypatch, lambda res, t, h, step, kw: pq_plan.PlanRefusal(pq_plan.CONVERT_UNUSUAL_TEXT)
          if _is_new_convert(step) and isinstance(res, pq_plan.PlanSql) else res)
    assert sweep() != 0
    assert "FLOOR" in capsys.readouterr().out


def test_the_tool_exits_nonzero_when_the_convert_sweep_leaks_an_engine_limit(monkeypatch, capsys):
    real = pq_plan_diff._run_convert_new_seed

    def leaking(*args, **kwargs):
        real(*args, **kwargs)
        monkeypatch.setattr(transformations, "MAX_CELLS", transformations.MAX_CELLS + 1)

    monkeypatch.setattr(pq_plan_diff, "_run_convert_new_seed", leaking)
    code = sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0 and "leaked" in out, out[-400:]


def test_the_tool_catches_retired_error_text_numbered_from_the_file_order_after_a_sort(monkeypatch, capsys):
    """A plan that numbers the rows from the file order (the position in the source) instead of the step input."""
    # B1-2 retarget: the store writes no error text now, so the mutant is the retired error text numbered from the file
    # order (the premise of the test: the number of an error cell is the position in the step input, not the source).
    _wrap(monkeypatch, lambda res, t, h, step, kw: _old_error_text_plan(res, step, 'row_number() OVER (ORDER BY "id")'))
    mutant_is_caught(capsys)
