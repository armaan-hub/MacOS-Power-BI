"""Option B (plan 13.11, slice B1-2): the store writes NULL for a cell it cannot convert, and the proof tool holds it to that.

The engine still makes an error cell for such a cell; the tool maps that error cell to None and compares it with the
store's NULL (none-aware). Every mutant below is a wrong store plan put in place through monkeypatch (never by editing
the source) and must make the tool exit non-zero by a FAILED line, not by a floor or a leak.
"""

from __future__ import annotations

import dataclasses
import re
from unittest.mock import patch

from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.store import pq_facts, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import run_sweeps

TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in pq_plan_diff.CONVERT_DIFF_EXCLUDED_TYPES]


def sweep(**kwargs) -> int:
    kwargs.setdefault("min_floor", 0)
    types = kwargs.pop("types", None)
    # Test-only narrowing: run just these converted types. Production code is untouched.
    with patch.object(pq_plan_diff, "CONVERT_NEW_TYPES", list(types) if types is not None else TYPES):
        return run_sweeps([30], {30: [1]}, iters=8, ops=["convert_type"], **kwargs)


def _wrap(monkeypatch, rewrite) -> None:
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), step)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _is_convert(step) -> bool:
    return isinstance(step, dict) and step.get("op") == "convert_type" and step.get("type") in TYPES


def _null_else(step) -> str:
    """The ELSE branch of a convert to a rewriting type: the unconvertible cell is NULL (the column is the step's)."""
    return f'ELSE NULL END AS "{step["column"]}"'


def _assert_caught(capsys, what: str) -> str:
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0, f"the tool exited 0 although {what}"
    assert re.search(r"^FAILED convert_type", out, re.M), out[-1500:]
    return out


def test_the_store_plan_writing_the_old_error_text_again_is_caught(monkeypatch, capsys):
    # Retired option A: the store writes the engine's error text (with the row number) for an unconvertible cell.
    def old_error_text(res, step):
        if not (_is_convert(step) and isinstance(res, pq_plan.PlanSql)) or _null_else(step) not in res.select_sql:
            return res
        column = step["column"]
        text = (f"'Error: Cannot convert value ''' || \"{column}\" || ''' in row ' || CAST(\"__rn\" + 1 AS VARCHAR) "
                f"|| ' of column ''{column}'' to {step['type']}.'")
        return dataclasses.replace(res, select_sql=res.select_sql.replace(
            _null_else(step), f'ELSE {text} END AS "{column}"'))

    _wrap(monkeypatch, old_error_text)
    _assert_caught(capsys, "the store writes the old error text for an unconvertible cell")


def test_the_store_plan_writing_an_empty_text_for_an_unconvertible_cell_is_caught(monkeypatch, capsys):
    def empty_text(res, step):
        if _is_convert(step) and isinstance(res, pq_plan.PlanSql) and _null_else(step) in res.select_sql:
            column = step["column"]
            return dataclasses.replace(res, select_sql=res.select_sql.replace(
                _null_else(step), f"ELSE '' END AS \"{column}\""))
        return res

    _wrap(monkeypatch, empty_text)
    _assert_caught(capsys, "the store writes an empty text for an unconvertible cell")


def test_an_unusual_cell_silently_converted_is_caught(monkeypatch, capsys):
    # The unusual refusal is switched off (the facts report no unusual cell) and the store converts every cell that is
    # not NULL with the plain conversion. The engine converts an unusual cell to a value the plain conversion does not
    # give (or raises on), so the tool must report a difference instead of accepting it.
    real_read = pq_facts.ConvertFactsQuery.read

    def no_unusual(self, *args, **kwargs):
        return dataclasses.replace(real_read(self, *args, **kwargs), unusual=0, unusual_samples=())

    monkeypatch.setattr(pq_facts.ConvertFactsQuery, "read", no_unusual)

    def silently_converted(res, step):
        if _is_convert(step) and isinstance(res, pq_plan.PlanSql) and _null_else(step) in res.select_sql:
            column = step["column"]
            value = pq_plan._convert_value_sql(step["type"], f'"{column}"')
            return dataclasses.replace(res, select_sql=res.select_sql.replace(
                _null_else(step), f'ELSE {value} END AS "{column}"'))
        return res

    _wrap(monkeypatch, silently_converted)
    _assert_caught(capsys, "an unusual cell was silently converted")


def test_a_lossy_chain_plan_that_keeps_unconvertible_rows_in_is_not_null_is_caught(monkeypatch, capsys):
    def keeps_nulls(res, step):
        if (
            isinstance(res, pq_plan.PlanSql) and isinstance(step, dict) and step.get("op") == "filter_rows"
            and step.get("operator") == "is_not_null"
        ):
            return dataclasses.replace(res, select_sql=res.select_sql.replace("IS NOT NULL", "IS NOT NULL OR TRUE"))
        return res

    _wrap(monkeypatch, keeps_nulls)
    code = sweep(types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the lossy-chain plan that keeps the unconvertible rows was not caught"
    lossy = [line for line in out.splitlines() if line.startswith("FAILED convert lossy chain")]
    assert any("filter_rows:is_not_null" in line for line in lossy), out[-1500:]


def test_the_lossy_shape_holds_at_least_a_fifth_unconvertible_cells_and_two_nulls():
    for type_index, type_name in enumerate(TYPES):
        fails = set(pq_plan_diff.CONV_POOLS[type_name]["fail"])
        nulls = set(pq_plan_diff._null_class_cells(type_name))
        for seed in (1, 2, 3):
            for nrows in (8, 30, 400):
                cells = pq_plan_diff._lossy_cells(type_name, nrows, seed, type_index)
                assert len(cells) == nrows
                assert sum(1 for c in cells if c in fails) * 100 >= 20 * nrows, (type_name, seed, nrows)
                assert sum(1 for c in cells if c in nulls) >= 2, (type_name, seed, nrows)
                assert cells == pq_plan_diff._lossy_cells(type_name, nrows, seed, type_index)  # deterministic


def test_the_two_stage_reference_maps_every_error_cell_to_none():
    error = PowerQueryCellError(reason="Expression.Error", message="x")
    rows = [{"a": error, "b": "1"}, {"a": "2", "b": error}]
    mapped = pq_plan_diff._two_stage_rows(rows)
    assert mapped == [{"a": None, "b": "1"}, {"a": "2", "b": None}]
    assert rows[0]["a"] is error  # the input is not changed
