"""E1a-4: Keep top rows and Remove top rows counts up to the store's row limit (plan level and proof tool).

Every test runs the real plan, the real store or the real proof tool; a mutant is a patched plan that the tool
or the plan test must catch by behaviour.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from analytics_studio import file_import, query_engine, transformations
from analytics_studio.project import STORE_DERIVED_MAX_STEP_COUNT
from analytics_studio.store import import_csv_to_store, pq_plan
from tools import pq_plan_diff
from tools.pq_plan_diff import engine_limit_snapshot, raised_engine_limits, run_big_counts

ENGINE_TEXT = "Transformation step 1 needs a whole number from 0 to 100,000."
LIMIT = pq_plan.STORE_MAX_ROWS


# ------------------------------------------------------------------ the limit comes from the importer
def test_the_store_limit_is_the_importers_row_limit_and_the_project_validator_agrees() -> None:
    assert LIMIT == inspect.signature(import_csv_to_store).parameters["max_rows"].default
    assert LIMIT == 1_000_000
    assert STORE_DERIVED_MAX_STEP_COUNT == LIMIT, "the validator's copy must follow the store limit"
    assert pq_plan.MAX_DATA_ROWS == 100_000, "the engine's own limit stays the E0 default"


def test_the_limit_follows_the_real_import_default_and_is_not_a_copied_number(monkeypatch: pytest.MonkeyPatch) -> None:
    from analytics_studio.store.large_import import run_large_import

    assert pq_plan._store_row_limit() == LIMIT
    patched = dict(run_large_import.__kwdefaults__, max_rows=2_345_678)
    monkeypatch.setattr(run_large_import, "__kwdefaults__", patched)
    assert pq_plan._store_row_limit() == 2_345_678, "the limit is read from the import path, not copied"


# ------------------------------------------------------------------ plan_step with max_count
@pytest.mark.parametrize("op", ["keep_top_rows", "remove_top_rows"])
def test_the_default_keeps_the_engines_100000_limit(op: str) -> None:
    assert isinstance(pq_plan.plan_step("t", ["a"], {"op": op, "count": 100_000}), pq_plan.PlanSql)
    for count in (100_001, 150_000, 10**7):
        res = pq_plan.plan_step("t", ["a"], {"op": op, "count": count})
        assert isinstance(res, pq_plan.PlanRefusal)
        assert res.reason == ENGINE_TEXT and res.expected_error == ENGINE_TEXT


@pytest.mark.parametrize("op", ["keep_top_rows", "remove_top_rows"])
def test_with_max_count_every_count_up_to_the_limit_is_planned(op: str) -> None:
    for count in (0, 1, 100_000, 100_001, 120_000, LIMIT - 1, LIMIT):
        res = pq_plan.plan_step("t", ["a"], {"op": op, "count": count}, max_count=LIMIT, row_count=150_000)
        assert isinstance(res, pq_plan.PlanSql), (count, res)
        assert f"< {count}" in res.select_sql or f">= {count}" in res.select_sql or f"- {count}" in res.select_sql


@pytest.mark.parametrize("op", ["keep_top_rows", "remove_top_rows"])
def test_a_count_above_the_limit_is_refused_by_name_with_the_limit_and_the_rows(op: str) -> None:
    for count in (LIMIT + 1, 10**9):
        res = pq_plan.plan_step("t", ["a"], {"op": op, "count": count}, max_count=LIMIT, row_count=150_000)
        assert isinstance(res, pq_plan.PlanRefusal)
        assert res.expected_error is None, "the engine's text names a different limit, so it is not claimed"
        assert "1,000,000" in res.reason and "150,000 rows" in res.reason
        assert "100,000." not in res.reason


@pytest.mark.parametrize("op", ["keep_top_rows", "remove_top_rows"])
@pytest.mark.parametrize("bad", [-1, -100_001, 1.5, "7", None, True, [3]])
def test_a_bad_count_keeps_the_engines_text_with_the_limit_in_force(op: str, bad: Any) -> None:
    res = pq_plan.plan_step("t", ["a"], {"op": op, "count": bad}, max_count=LIMIT, row_count=5)
    text = "Transformation step 1 needs a whole number from 0 to 1,000,000."
    assert isinstance(res, pq_plan.PlanRefusal) and res.reason == text and res.expected_error == text
    default = pq_plan.plan_step("t", ["a"], {"op": op, "count": bad})
    assert default.reason == ENGINE_TEXT, "without max_count the E0 text is unchanged"


def test_the_sql_of_a_big_count_keeps_and_removes_the_right_rows(tmp_path: Any) -> None:
    from analytics_studio.store import DuckStore

    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table("t", [("v", "text")])
    store.append_rows("t", [[str(i)] for i in range(130_000)])
    for op, count, first, last, rows in (
        ("keep_top_rows", 120_000, "0", "119999", 120_000),
        ("remove_top_rows", 100_001, "100001", "129999", 29_999),
        ("remove_top_rows", 130_001, None, None, 0),
        ("keep_top_rows", 130_001, "0", "129999", 130_000),
    ):
        plan = pq_plan.plan_step("t", ["v"], {"op": op, "count": count}, max_count=LIMIT, row_count=130_000)
        assert isinstance(plan, pq_plan.PlanSql)
        store.create_table_as_select("o", plan.select_sql, expected_headers=plan.out_headers)
        got = store.execute('SELECT "v", "__rn" FROM "o" ORDER BY "__rn"')
        assert len(got) == rows
        if rows:
            assert (got[0][0], got[-1][0]) == (first, last)
            assert [r[1] for r in got] == list(range(rows)), "__rn is dense from 0"
        store.drop_table("o")


# ------------------------------------------------------------------ the raised-limits context manager
_MODULES = (file_import, transformations, query_engine)


def test_raised_limits_are_raised_inside_and_restored_after_normal_exit() -> None:
    before = engine_limit_snapshot()
    with raised_engine_limits():
        inside = engine_limit_snapshot()
        assert transformations.MAX_DATA_ROWS == LIMIT and file_import.MAX_DATA_ROWS == LIMIT
        assert query_engine.MAX_DATA_ROWS == LIMIT and inside != before
    assert engine_limit_snapshot() == before
    assert transformations.MAX_DATA_ROWS == 100_000


def test_raised_limits_are_restored_after_an_error_and_after_keyboard_interrupt() -> None:
    before = engine_limit_snapshot()
    with pytest.raises(RuntimeError):
        with raised_engine_limits():
            raise RuntimeError("boom")
    assert engine_limit_snapshot() == before
    with pytest.raises(KeyboardInterrupt):
        with raised_engine_limits():
            raise KeyboardInterrupt
    assert engine_limit_snapshot() == before


def test_raised_limits_are_restored_when_one_patch_fails_to_enter(monkeypatch: pytest.MonkeyPatch) -> None:
    before = engine_limit_snapshot()
    broken = list(pq_plan_diff._RAISED_LIMITS) + [(file_import, "NO_SUCH_LIMIT", 1)]
    monkeypatch.setattr(pq_plan_diff, "_RAISED_LIMITS", tuple(broken))
    with pytest.raises(AttributeError):
        with raised_engine_limits():
            pass
    monkeypatch.undo()
    assert engine_limit_snapshot() == before


def test_a_run_of_the_tool_leaves_the_engine_limits_as_they_were() -> None:
    before = engine_limit_snapshot()
    assert run_big_counts(100_001, [1]) == 0
    assert engine_limit_snapshot() == before


# ------------------------------------------------------------------ the tool catches wrong plans
def _wrap(monkeypatch: pytest.MonkeyPatch, mutate: Any) -> None:
    real = pq_plan.plan_step

    def patched(table_name: str, headers: Any, step: Any, **kwargs: Any) -> Any:
        return mutate(real, table_name, headers, step, kwargs)

    monkeypatch.setattr(pq_plan, "plan_step", patched)


def test_mutant_the_cap_still_applies_to_the_store_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap(monkeypatch, lambda real, t, h, s, kw: real(t, h, s))  # max_count ignored
    assert run_big_counts(100_001, [1]) != 0


def test_mutant_the_limit_is_removed_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap(monkeypatch, lambda real, t, h, s, kw: real(t, h, s, max_count=10**12, row_count=kw.get("row_count")))
    assert run_big_counts(100_001, [1]) != 0


def test_mutant_off_by_one_at_the_limit_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap(monkeypatch, lambda real, t, h, s, kw: real(t, h, s, max_count=LIMIT - 1, row_count=kw.get("row_count")))
    assert run_big_counts(100_001, [1]) != 0


def test_mutant_the_refusal_text_has_no_row_count_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap(monkeypatch, lambda real, t, h, s, kw: real(t, h, s, max_count=kw.get("max_count"), row_count=None))
    assert run_big_counts(100_001, [1]) != 0


def test_the_tool_refuses_a_row_count_outside_big_mode() -> None:
    assert run_big_counts(30, [1]) == 2
    assert run_big_counts(LIMIT + 1, [1]) == 2
