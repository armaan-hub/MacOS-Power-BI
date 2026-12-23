"""Chains over a converted column that holds NULL cells (slice G1a), checked by tools/pq_plan_diff.py.

The null-class source cells (blank, spaces-only, null text, and for whole and decimal numbers tab-only and U+00A0-only
text) become NULL in a convert to the five rewriting types. The proof tool runs the later steps on that table and
compares the store plan with the engine's one-call answer NONE-AWARE, so a NULL and an empty string are different.
Every mutant below is a wrong store plan (or a removed kind) and must make the tool exit non-zero.
"""

from __future__ import annotations

import dataclasses
import re
from unittest.mock import patch

from analytics_studio.store import pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import run_sweeps

TYPES = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in pq_plan_diff.CONVERT_DIFF_EXCLUDED_TYPES]


def sweep(**kwargs) -> int:
    kwargs.setdefault("min_floor", 1)
    types = kwargs.pop("types", None)
    # Test-only narrowing: run just these converted types. Production code is untouched.
    with patch.object(pq_plan_diff, "CONVERT_NEW_TYPES", list(types) if types is not None else TYPES):
        return run_sweeps([30], {30: [1]}, iters=8, ops=["convert_type"], **kwargs)


def _wrap(monkeypatch, rewrite):
    real = pq_plan.plan_step

    def wrapped(table_name, headers, step, **kwargs):
        return rewrite(real(table_name, headers, step, **kwargs), table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", wrapped)


def _null_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("FAILED convert null chain")]


def test_null_class_section_exits_zero_and_floors_hold(capsys):
    assert sweep() == 0
    out = capsys.readouterr().out
    assert "FAILED" not in out, out[-3000:]
    assert "convert_type null-class chains (NULL cells in the converted column), per type:" in out
    for type_name in TYPES:
        assert re.search(rf"^  {type_name}\s+.*differs=0 crash=0", out, re.M), out[-3000:]
        assert re.search(rf"^  {type_name}\s+same=[1-9]", out, re.M), out[-3000:]
    # Non-degenerate is_null / is_not_null / is_blank cases on every type (0 < kept < all rows).
    for type_name in TYPES:
        match = re.search(rf"^  {type_name}\s+filter_rows:is_null=(\d+) filter_rows:is_not_null=(\d+) "
                          rf"filter_rows:is_blank=(\d+)", out, re.M)
        assert match and all(int(g) >= 1 for g in match.groups()), out[-3000:]


def test_null_class_table_shape_has_nulls_at_both_ends_and_a_tie():
    for type_index, type_name in enumerate(TYPES):
        for seed in (1, 2, 3, 4, 5):
            for nrows in (4, 30, 400):
                cells = pq_plan_diff._null_shape_cells(type_name, nrows, seed, type_index)
                nulls = set(pq_plan_diff._null_class_cells(type_name))
                assert len(cells) == nrows
                assert sum(1 for c in cells if c in nulls) * 100 >= 25 * nrows, (type_name, seed, nrows)
                assert cells[0] in nulls and cells[-1] in nulls, (type_name, seed, nrows)
                assert cells[0] == cells[-1], "the first and last null cells are the tie"
                # Deterministic per seed.
                assert cells == pq_plan_diff._null_shape_cells(type_name, nrows, seed, type_index)
                # A tab-only or U+00A0-only cell only for the two number types (error cells for the other three).
                if type_name not in ("whole_number", "decimal_number"):
                    assert "\t" not in nulls and " " not in nulls


def test_null_class_filter_and_dedupe_kinds_are_present_for_every_type():
    for type_name in TYPES:
        kinds = pq_plan_diff._convert_null_chain_kinds_for_type(type_name)
        for kind in pq_plan_diff.CONVERT_NULL_CHAIN_REQUIRED_KINDS:
            assert kind in kinds, (type_name, kind)
        # equals and not_equals are not run in this shape (the controller refuses them on non-text columns).
        assert not any(k.startswith(("filter_rows:equals", "filter_rows:not_equals")) for k in kinds), type_name


def test_mutant_is_null_keeps_non_null_rows_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "filter_rows"
            and step.get("column") == "v"
            and step.get("operator") == "is_null"
        ):
            # Wrong store plan: keep the NON-null rows where the engine keeps the NULL rows.
            return dataclasses.replace(res, select_sql=res.select_sql.replace("IS NULL", "IS NOT NULL"))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the wrong is_null plan was not caught"
    assert any("filter_rows:is_null" in line for line in _null_lines(out)), out[-3000:]


def test_mutant_sort_with_nulls_placed_first_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "sort_rows"
            and step.get("column") == "v"
        ):
            # Wrong store plan: the empty-cell flag sorts the NULL and empty cells FIRST (the engine puts them last).
            return dataclasses.replace(
                res, select_sql=res.select_sql.replace("THEN 1 ELSE 0 END) ASC", "THEN 0 ELSE 1 END) ASC"),
            )
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the wrong sort plan over NULL cells was not caught"
    assert any("sort_rows" in line for line in _null_lines(out)), out[-3000:]


def test_mutant_empty_text_written_for_null_cells_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "convert_type"
            and step.get("type") != "text"
        ):
            # Wrong store plan: the NULL branch of the convert writes the empty text instead of NULL.
            return dataclasses.replace(res, select_sql=res.select_sql.replace("THEN NULL WHEN", "THEN '' WHEN"))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the empty-text plan for NULL cells was not caught"
    assert any("NULL flags" in line or "was not same" in line for line in _null_lines(out)), out[-3000:]


def test_removing_is_blank_kind_fails_the_floor(monkeypatch, capsys):
    real_kinds = pq_plan_diff._convert_null_chain_kinds_for_type

    def without_is_blank(type_name):
        return [kind for kind in real_kinds(type_name) if kind != "filter_rows:is_blank"]

    monkeypatch.setattr(pq_plan_diff, "_convert_null_chain_kinds_for_type", without_is_blank)
    code = sweep()
    out = capsys.readouterr().out
    assert code != 0
    assert re.search(r"FLOOR: convert null chain \S+ kind 'filter_rows:is_blank'", out), out[-3000:]


def test_mutant_dedupe_keeping_the_last_row_is_caught(monkeypatch, capsys):
    def rewrite(res, table, headers, step, kwargs):
        if (
            isinstance(res, pq_plan.PlanSql)
            and isinstance(step, dict)
            and step.get("op") == "remove_duplicates"
            and list(step.get("columns") or []) == ["v"]
        ):
            # Wrong store plan: keep the LAST row of each key instead of the first.
            return dataclasses.replace(res, select_sql=res.select_sql.replace('SELECT min("__rn")', 'SELECT max("__rn")'))
        return res

    _wrap(monkeypatch, rewrite)
    code = sweep(min_floor=0, types=["whole_number"])
    out = capsys.readouterr().out
    assert code != 0, "the keep-last dedupe plan was not caught"
    assert any("remove_duplicates" in line for line in _null_lines(out)), out[-3000:]
