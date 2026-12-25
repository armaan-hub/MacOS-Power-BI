"""E2a-2 S4, Part 0: the sort SQL is hardened against the connection settings ``default_collation`` and ``default_order``.

The controller's job refuses to run when the settings are not the defaults (first line of defence, tested through the
controller). These tests are the second line: the SELECT the plan writes gives the engine's order on a connection that
is set to ``nocase``, ``noaccent`` or ``DESC``. The SELECT is run directly (the CREATE TABLE AS SELECT and the column
listing of the store read the same settings, so a full build on such a connection stops earlier for other reasons).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.store import pq_plan
from analytics_studio.store.pq_plan import PlanSql, plan_step
from analytics_studio.transformations import apply_transformations
from tests.test_pq_plan_sort import HEADERS, make_store, read_facts, sort

TEXT = ["b", "A", "a", "B", "é", "e", None, "a", "É", "", "\U0001F600", "   ", "Z", "z", "", None]
NUMBERS = ["10", "5", "5.0", "05", None, "-0", "0", "", "0.0", ".5", "5.", "-3.25", "+5", "10"]
SETTINGS = [("default_collation", "nocase"), ("default_collation", "noaccent"), ("default_order", "desc"),
            ("default_order", "DESC")]


def _engine_ids(rows: list[dict[str, Any]], step: dict[str, Any], column_type: str) -> list[str]:
    cand = ImportCandidate("csv", list(HEADERS), [dict(r) for r in rows], {}, [])
    return [r["id"] for r in apply_transformations(
        cand, [copy.deepcopy(step)], initial_types={"id": "text", "v": column_type}).rows]


def _plan_sql(store, headers, step) -> PlanSql:
    res = plan_step("t", headers, copy.deepcopy(step), facts=read_facts(store))
    assert isinstance(res, PlanSql), res
    return res


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("cells,column_type", [(TEXT, "text"), (NUMBERS, "decimal_number"), (NUMBERS, "text")],
                         ids=["text", "numbers", "digits-as-text"])
@pytest.mark.parametrize("setting,value", [("", "")] + SETTINGS)
def test_the_select_gives_the_engines_order_whatever_the_connection_is_set_to(
    tmp_path, setting: str, value: str, cells: list[Any], column_type: str, direction: str
) -> None:
    store, headers, rows = make_store(tmp_path, cells)
    step = sort(direction)
    if column_type == "text":
        plan = plan_step("t", headers, copy.deepcopy(step), text_sort=True)
    else:
        plan = _plan_sql(store, headers, step)  # the facts are read on the default connection
    if setting:
        store._conn.execute(f"SET {setting}='{value}'")
        assert store._conn.execute(f"SELECT current_setting('{setting}')").fetchone()[0].lower() == value.lower()
    got = store.execute(plan.select_sql)
    assert [r[0] for r in got] == _engine_ids(rows, step, column_type), f"{setting}={value} {direction}"
    if column_type == "text":  # empties first ascending, last descending; equal texts keep their order
        want = sorted(rows, key=lambda r: r["v"] or "", reverse=direction == "desc")
        assert [r[0] for r in got] == [r["id"] for r in want]
    assert [r[-1] for r in got] == list(range(len(rows))), "the new row numbers are dense and in order"


def test_the_text_key_is_compared_with_the_binary_collation_and_every_direction_is_spelled_out(tmp_path) -> None:
    store, headers, rows = make_store(tmp_path, TEXT)
    for direction, word in (("asc", "ASC"), ("desc", "DESC")):
        sql = _plan_sql(store, headers, sort(direction)).select_sql
        assert 'ELSE "v" COLLATE "BINARY" END ' + word in sql, sql
        # the empty flag is ASC; empties go first when ascending (flag 0) and last when descending (flag 1)
        flag = "THEN 0 ELSE 1 END) ASC, " if direction == "asc" else "THEN 1 ELSE 0 END) ASC, "
        assert flag in sql, "the empty flag is ASC and set by direction"
        assert f'COLLATE "BINARY" END {word}, "__rn" ASC) - 1 AS BIGINT) AS "__rn"' in sql, "the tie break is ASC"
        assert sql.endswith('ORDER BY "__rn" ASC'), "the outer order is ASC"
    # the numeric path has no text key to collate
    store2, headers2, _ = make_store(tmp_path / "n", NUMBERS)
    numeric_sql = _plan_sql(store2, headers2, sort("asc")).select_sql
    assert "COLLATE" not in numeric_sql and "DECIMAL(38,18)" in numeric_sql


def test_the_unhardened_select_would_differ_so_the_tests_above_are_not_vacuous(tmp_path) -> None:
    """On a connection set to nocase the plain select (no BINARY collation) puts "a" and "A" together."""
    store, headers, rows = make_store(tmp_path, TEXT)
    step = sort("asc")
    plan = _plan_sql(store, headers, step)
    store._conn.execute("SET default_collation='nocase'")
    plain = plan.select_sql.replace(' COLLATE "BINARY"', "")
    assert [r[0] for r in store.execute(plain)] != _engine_ids(rows, step, "text")
    store._conn.execute("RESET default_collation")
    store._conn.execute("SET default_order='desc'")
    plain_asc = plan.select_sql.replace(") ASC, CASE", "), CASE").replace(', "__rn" ASC)', ', "__rn")')
    assert [r[0] for r in store.execute(plain_asc)] != _engine_ids(rows, step, "text")


def test_the_plan_is_unchanged_in_what_it_refuses(tmp_path) -> None:
    store, headers, rows = make_store(tmp_path, ["1e5", "1e6"])
    res = plan_step("t", headers, sort(), facts=read_facts(store))
    assert isinstance(res, pq_plan.PlanRefusal) and res.reason == pq_plan.SORT_EXOTIC_NUMBER_TEXT
