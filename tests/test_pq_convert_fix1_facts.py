"""Convert facts that are too small to be true are refused (fix pass 1 of slice E2b-2a).

A scan that was not cut short sees every non-empty cell that is not in the safe form of the target, so such cells
cannot be missing from the counts of unusual and failing cells.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.store import DuckStore, pq_facts, pq_plan
from tools.pq_plan_diff import CONVERT_DIFF_EXCLUDED_TYPES, read_convert_facts

TARGETS = [t for t in pq_plan.CONVERT_PLANNED_TYPES if t not in CONVERT_DIFF_EXCLUDED_TYPES]


def convert(type_name: str) -> dict[str, Any]:
    return {"op": "convert_type", "column": "v", "type": type_name}


def facts(target: str, **kw: Any) -> pq_facts.ConvertFacts:
    base = dict(table="t", column="v", target=target, non_empty=5, empty=0, safe_ok=2, already_error=0,
                unusual=0, fails=0, inexact=0, capped=False)
    base.update(kw)
    return pq_facts.ConvertFacts(**base)


def plan(target: str, **kw: Any):
    return pq_plan.plan_step("t", ["id", "v"], convert(target), facts=facts(target, **kw))


def test_five_targets_exist():
    assert sorted(TARGETS) == ["boolean", "date", "datetime", "decimal_number", "whole_number"]


@pytest.mark.parametrize("target", TARGETS)
def test_forged_facts_with_odd_cells_missing_from_the_counts_are_refused(target):
    res = plan(target)
    assert type(res) is pq_plan.PlanRefusal and res.expected_error is None
    assert res.reason == pq_plan.FACTS_MISMATCH_TEXT


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("kw", [
    dict(non_empty=3, safe_ok=2), dict(non_empty=100, safe_ok=0), dict(non_empty=5, safe_ok=4, empty=7),
])
def test_the_lower_bound_holds_for_every_count_that_leaves_an_odd_cell_unaccounted(target, kw):
    res = plan(target, **kw)
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT


@pytest.mark.parametrize("target", TARGETS)
def test_one_unusual_or_one_failing_cell_satisfies_the_lower_bound(target):
    assert type(plan(target, unusual=1)) is pq_plan.PlanRefusal
    assert plan(target, unusual=1).reason == pq_plan.CONVERT_UNUSUAL_TEXT
    assert isinstance(plan(target, fails=1), pq_plan.PlanSql)
    assert isinstance(plan(target, fails=1, unusual=0, non_empty=5, safe_ok=2), pq_plan.PlanSql)


@pytest.mark.parametrize("target", TARGETS)
def test_a_capped_scan_may_hold_fewer_odd_cells_and_gets_the_cap_text(target):
    res = plan(target, capped=True)
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_RUN_CAP_TEXT


@pytest.mark.parametrize("target", TARGETS)
def test_a_column_with_only_safe_cells_needs_no_odd_cell(target):
    res = plan(target, non_empty=5, safe_ok=5)
    assert isinstance(res, pq_plan.PlanSql)
    assert isinstance(plan(target, non_empty=0, empty=3, safe_ok=0), pq_plan.PlanSql)


# --- the real reader's facts are always accepted -----------------------------------------------------------------------

REAL = {
    "date": {
        # Slice F2-2: text with a time part fails for DATE (an error cell); a space-only cell is a null cell, not here.
        "clean": ["2026-01-05", "2026-01-06"],
        "errors": ["x", "2026-02-30", "2026-01-05 23:59:60", "2026-01-05T24:00", "2026-01-05T10:00:00Z", "2026-01-05 10:00:30"],
        "unusual": ["20260105"], "again": ["Error: Cannot convert value 'x' in row 1 of column 'v' to date."],
    },
    "datetime": {
        "clean": ["2026-01-05 10:00:30", "0009-06-01T23:59:30"], "errors": ["x", "2026-01-05 10:60", "2026-01-05T23:59:60"],
        "unusual": ["2026-01-05 24:00:00", "2026-01-05 10:00:30.5"], "again": ["Error: Cannot convert value 'x' in row 1 of column 'v' to datetime."],
    },
    "whole_number": {
        "clean": ["5", " -94"], "errors": ["x", "9223372036854775808", "1.000,50"], "unusual": ["5.0", "\t5", "٣"],
        "again": ["Error: Cannot convert value 'x' in row 1 of column 'v' to whole_number."],
    },
    "decimal_number": {
        "clean": [" -3.14", "0.00"], "errors": ["x", "1.000,50", "."], "unusual": [".5", "\t-7", "1e3"],
        "again": ["Error: Cannot convert value 'x' in row 1 of column 'v' to decimal_number."],
    },
    "boolean": {
        "clean": ["true", " FALSE "], "errors": ["yes", "1"], "unusual": ["\ttrue", "falſe"],
        "again": ["Error: Cannot convert value 'x' in row 1 of column 'v' to boolean."],
    },
}


def real_facts(tmp_path, target: str, cells: list[str]):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("id", "text"), ("v", "text")])
    store.append_rows("t", [[f"r{i}", c] for i, c in enumerate(cells)])
    needs = pq_plan.plan_step("t", ["id", "v"], convert(target))
    assert isinstance(needs, pq_plan.PlanNeedsFacts)
    return read_convert_facts(store, needs, None)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("kind", ["clean", "errors", "unusual", "again"])
def test_the_real_readers_facts_are_never_a_mismatch(tmp_path, target, kind):
    cells = list(REAL[target][kind])
    cases = [cells, cells + REAL[target]["clean"], cells + [""], ["", ""] + cells, cells + REAL[target]["errors"]]
    for i, one in enumerate(cases):
        f = real_facts(tmp_path / f"{i}", target, one)
        res = pq_plan.plan_step("t", ["id", "v"], convert(target), facts=f)
        assert getattr(res, "reason", None) != pq_plan.FACTS_MISMATCH_TEXT, (target, kind, one, f)


@pytest.mark.parametrize("target", TARGETS)
def test_cells_that_already_are_error_texts_count_as_failing_cells_for_the_lower_bound(tmp_path, target):
    f = real_facts(tmp_path, target, REAL[target]["again"])
    assert f.already_error == 1 and f.safe_ok == 0 and f.unusual + f.fails >= 1
    res = pq_plan.plan_step("t", ["id", "v"], convert(target), facts=f)
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.CONVERT_AGAIN_TEXT


@pytest.mark.parametrize("target", TARGETS)
def test_the_real_counts_of_the_new_cells_are_safe_ok_or_odd_as_the_engine_says(tmp_path, target):
    f = real_facts(tmp_path, target, REAL[target]["clean"] + REAL[target]["unusual"])
    assert f.non_empty == f.safe_ok + (len(REAL[target]["unusual"]))
    assert f.unusual == len(REAL[target]["unusual"]) and f.fails == 0 and not f.capped


@pytest.mark.parametrize("target", TARGETS)
def test_the_plan_accepts_facts_of_a_forged_copy_only_when_the_odd_cells_are_counted(tmp_path, target):
    real = real_facts(tmp_path, target, REAL[target]["clean"] + REAL[target]["errors"])
    assert real.fails >= 1
    import dataclasses

    forged = dataclasses.replace(real, fails=0, unusual=0, inexact=0)
    res = pq_plan.plan_step("t", ["id", "v"], convert(target), facts=forged)
    assert type(res) is pq_plan.PlanRefusal and res.reason == pq_plan.FACTS_MISMATCH_TEXT
    assert isinstance(pq_plan.plan_step("t", ["id", "v"], copy.deepcopy(convert(target)), facts=real), pq_plan.PlanSql)
