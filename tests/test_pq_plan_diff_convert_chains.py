"""Clean-column chain checks after a convert to date/datetime/whole_number/decimal_number/boolean.

The proof tool compares [convert_type, later] on the real engine with the store plan on the materialised converted
table. The two extra statuses are explicit: a known controller refusal is counted but equality is not asserted, and a
known engine error is counted without comparing error texts.
"""

from __future__ import annotations

import dataclasses
import re


from analytics_studio.store import pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import run_sweeps

TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in pq_plan_diff.CONVERT_DIFF_EXCLUDED_TYPES]
NEW_STATUSES = ("known-refused-by-controller", "engine-error-known")


def sweep(**kwargs) -> int:
    kwargs.setdefault("min_floor", 1)
    types = kwargs.pop("types", None)
    # Test-only narrowing: run just these converted types. Production code is untouched.
    from unittest.mock import patch

    with patch.object(pq_plan_diff, "CONVERT_NEW_TYPES", list(types) if types is not None else TYPES):
        return run_sweeps([30], {30: [1]}, iters=8, ops=["convert_type"], **kwargs)


def _wrap(monkeypatch, rewrite):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _drop_first_row(sql: str) -> str:
    # The generated sort templates select from the quoted table with no existing WHERE in this call.
    return re.sub(r'(FROM "[^"]+")(\s+ORDER BY)', r'\1 WHERE "__rn" > 0\2', sql, count=1)


def test_new_section_exits_zero_and_per_type_per_status_floors_hold(capsys):
    assert sweep() == 0
    out = capsys.readouterr().out
    assert "convert_type clean chains" in out
    for type_name in TYPES:
        assert re.search(rf"^  {type_name}\s+.*differs=0.*crash=0", out, re.M), out[-3000:]
    for status in NEW_STATUSES:
        assert status in out
    assert "known-refused-by-controller" in out


def test_decimal_converted_key_dedupe_is_known_refused_not_asserted_equal(capsys):
    sweep(types=["decimal_number"])
    out = capsys.readouterr().out
    match = re.search(r"^  decimal_number\s+.*known-refused-by-controller=(\d+)", out, re.M)
    assert match and int(match.group(1)) >= 1, out[-3000:]


def test_engine_error_known_counts_once_per_operator_per_type(capsys):
    assert sweep(types=["date", "datetime", "boolean"]) == 0
    out = capsys.readouterr().out
    for type_name in ("date", "datetime", "boolean"):
        match = re.search(rf"^  {type_name}\s+.*engine-error-known=(\d+)", out, re.M)
        assert match and int(match.group(1)) >= 1, out[-3000:]
    # Four numeric operators on each of the three non-numeric converted types.
    assert re.search(r"engine-error-known.*=\s*4|engine-error-known=4", out) or "engine-error-known=4" in out


def _drop_where(sql: str) -> str:
    # Remove the WHERE clause so the plan returns every row. Numeric filters here have no inner WHERE/ORDER BY.
    without_where = re.sub(r"\s+WHERE\s+.+?(\s+ORDER BY)", r"\1", sql, count=1, flags=re.I | re.S)
    return without_where if without_where != sql else re.sub(r"\s+WHERE\s+.+$", "", sql, count=1, flags=re.I | re.S)


def test_mutant_numeric_filter_ignores_value_on_converted_whole_number_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "filter_rows"
            and step.get("column") == "v"
            and step.get("operator") in pq_plan_diff.CONVERT_CLEAN_CHAIN_NUMERIC_OPERATORS
            and table.endswith("whole_number")
        ):
            # Wrong store plan: ignore the numeric filter value; always return every row.
            return dataclasses.replace(res, select_sql=_drop_where(res.select_sql))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the wrong numeric filter plan was not caught"
    assert any(
        line.startswith("FAILED convert clean chain") and "filter_rows" in line and "whole_number" in line
        for line in out.splitlines()
    ), out[-3000:]
    assert re.search(r"differs=[1-9]", out), out[-3000:]


def test_removing_cell_kind_from_the_pool_fails_the_matching_value_floor(monkeypatch, capsys):
    real_kinds = pq_plan_diff._convert_clean_kinds_for_type

    def without_cell_kind(type_name):
        return [
            kind for kind in real_kinds(type_name)
            if kind.rsplit(":", 1)[-1] != pq_plan_diff.CONVERT_CLEAN_CHAIN_NUMERIC_CELL_KIND
        ]

    monkeypatch.setattr(pq_plan_diff, "_convert_clean_kinds_for_type", without_cell_kind)
    code = sweep(types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0
    assert re.search(r"FLOOR.*filter_rows.*cell", out, re.I), out[-3000:]


def test_decimal_equals_not_equals_are_known_refused_and_whole_number_mutant_is_caught(monkeypatch, capsys):
    # On a converted decimal_number column equals / not_equals are refused by the controller's generic non-text
    # value-comparing filter refusal, so the tool counts them known-refused-by-controller (it does not compare);
    # whole_number equals / not_equals stay `same`; everything else still must match.
    code = sweep()
    out = capsys.readouterr().out
    assert code == 0, out[-5000:]
    assert "FAILED convert clean chain" not in out, out[-5000:]
    for operator in ("equals", "not_equals"):
        assert re.search(
            rf"filter_rows:{operator}:[a-z]+['\"]?: {{[^}}]*known-refused-by-controller['\"]?: [1-9]", out
        ), out[-5000:]
        assert re.search(r"known-refused-by-controller", out)

    # Mutant: a monkeypatched WRONG store plan on converted whole_number equals must still make the tool exit non-zero.
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "filter_rows"
            and step.get("column") == "v"
            and step.get("operator") == "equals"
            and table.endswith("whole_number")
        ):
            # Wrong store plan: ignore the equals filter; always return every row.
            return dataclasses.replace(res, select_sql=_drop_where(res.select_sql))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the wrong whole_number equals plan was not caught"
    assert any(
        line.startswith("FAILED convert clean chain") and "filter_rows:equals" in line and "whole_number" in line
        for line in out.splitlines()
    ), out[-3000:]
    assert re.search(r"differs=[1-9]", out), out[-3000:]


def test_mutant_sort_on_converted_date_drop_first_row_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "sort_rows"
            and step.get("column") == "v"
            and any(step.get("direction") == d for d in ("asc", "desc"))
        ):
            return dataclasses.replace(res, select_sql=_drop_first_row(res.select_sql))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0, "the wrong sort plan was not caught"
    assert re.search(r"^FAILED convert clean chain.*sort.*differs", out, re.M), out[-3000:]


def test_mutant_dedupe_on_converted_whole_number_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "remove_duplicates"
            and list(step.get("columns") or []) == ["v"]
            and "max(\"__rn\")" not in res.select_sql
        ):
            return dataclasses.replace(res, select_sql=res.select_sql.replace('SELECT min("__rn")', 'SELECT max("__rn")'))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0)
    out = capsys.readouterr().out
    assert code != 0, "the wrong dedupe plan was not caught"
    assert re.search(r"^FAILED convert clean chain.*remove_duplicates.*differs", out, re.M), out[-3000:]


def test_removing_all_date_filters_from_the_pool_fails_the_floor(monkeypatch, capsys):
    monkeypatch.setattr(pq_plan_diff, "CONVERT_CLEAN_CHAIN_DATE_FILTER_OPERATORS", [])
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0
    assert re.search(r"FLOOR.*date filter", out, re.I), out[-3000:]
