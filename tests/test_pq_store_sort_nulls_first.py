"""Sort rows on a store table puts empty cells FIRST when ascending and LAST when descending (Power BI, TASK 80).

For each case the store plan (plan_step with facts, create_table_as_select, the stored table read back) must equal the
engine's one-call answer AND the order written here. The written order follows Power BI's saved answers for the rules
it measured (batch pq_sort_answers.json: nulls first when ascending, last when descending in their file order; text in
code-point order; equal numbers in their file order). Two equal blank texts (the '' column, descending) and the
'' column of numbers are compared with the engine by the same rule and are NOT measured in Power BI.

The pivot keeps the old rule (empty keys last in both directions): its check is at the end of this file.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.power_query_values import PowerQueryCellError
from analytics_studio.store import DuckStore, pq_facts
from analytics_studio.store.pq_facts import numeric_facts_query
from analytics_studio.store.pq_plan import PlanSql, plan_step
from analytics_studio.transformations import apply_transformations

HEADERS = ["id", "v"]


def sort(direction: str) -> dict[str, Any]:
    return {"op": "sort_rows", "column": "v", "direction": direction}


def make_store(tmp_path, cells: list[Any], name: str = "t"):
    store = DuckStore(str(tmp_path / "s.db"))
    store.create_table(name, [(h, "text") for h in HEADERS])
    if cells:
        store.append_rows(name, [[f"r{i}", c] for i, c in enumerate(cells)])
    rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    return store, list(HEADERS), rows


def read_facts(store: DuckStore, table: str = "t", column: str = "v"):
    query = numeric_facts_query(table, column)
    return query.read(store.execute(query.counts_sql), lambda: store.execute(query.odd_sql), run_cap=pq_facts.RUN_CAP)


def engine_ids(rows: list[dict[str, Any]], step: dict[str, Any]) -> list[str]:
    cand = ImportCandidate("csv", list(HEADERS), [dict(r) for r in rows], {}, [])
    return [r["id"] for r in apply_transformations(cand, [copy.deepcopy(step)]).rows]


def store_ids(store: DuckStore, headers, rows, step) -> list[str]:
    plan = plan_step("t", headers, copy.deepcopy(step))
    if not isinstance(plan, PlanSql):
        plan = plan_step("t", headers, copy.deepcopy(step), facts=read_facts(store))
    assert isinstance(plan, PlanSql), plan
    store.create_table_as_select("out", plan.select_sql, expected_headers=plan.out_headers)
    raw = store.execute('SELECT "id", "__rn" FROM "out" ORDER BY "__rn"')
    assert [r[1] for r in raw] == list(range(len(rows))), "the new row numbers are dense from 0"
    store.drop_table("out")
    return [r[0] for r in raw]


# Text: a null, a blank text, a space-only text and ordinary texts. Two null rows (r1, r4) and no blank text.
TEXT_NULLS = ["b", None, " ", "a", None, "c", "  "]
# The same column with blank texts instead of nulls.
TEXT_BLANKS = ["b", "", " ", "a", "", "c", "  "]
# Numbers held as text (the store's cells are text): blanks or nulls, a tie (2 at r4 and r6).
NUMBERS_NULLS = ["3", None, "1", None, "2", "5", "2"]
NUMBERS_BLANKS = ["3", "", "1", "", "2", "5", "2"]

# The orders written from Power BI's rules (see the module docstring).
EXPECTED = {
    ("text_nulls", "asc"): [1, 4, 2, 6, 3, 0, 5],
    ("text_nulls", "desc"): [5, 0, 3, 6, 2, 1, 4],
    ("text_blanks", "asc"): [1, 4, 2, 6, 3, 0, 5],
    ("text_blanks", "desc"): [5, 0, 3, 6, 2, 1, 4],
    ("numbers_nulls", "asc"): [1, 3, 2, 4, 6, 0, 5],
    ("numbers_nulls", "desc"): [5, 0, 4, 6, 2, 1, 3],
    ("numbers_blanks", "asc"): [1, 3, 2, 4, 6, 0, 5],
    ("numbers_blanks", "desc"): [5, 0, 4, 6, 2, 1, 3],
}
CELLS = {
    "text_nulls": TEXT_NULLS,
    "text_blanks": TEXT_BLANKS,
    "numbers_nulls": NUMBERS_NULLS,
    "numbers_blanks": NUMBERS_BLANKS,
}


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("case", sorted(CELLS))
def test_the_store_sorts_empty_cells_first_ascending_and_last_descending(tmp_path, case: str, direction: str) -> None:
    cells = CELLS[case]
    store, headers, rows = make_store(tmp_path, cells)
    step = sort(direction)
    want = [f"r{i}" for i in EXPECTED[(case, direction)]]
    engine = engine_ids(rows, step)
    stored = store_ids(store, headers, rows, step)
    assert engine == want, f"engine {engine} != written order {want}"
    assert stored == engine, f"store {stored} != engine {engine}"


def test_the_empty_cells_keep_their_original_order_among_themselves(tmp_path) -> None:
    """Blank texts only (the null versus blank order is an open limit, not claimed here)."""
    cells = ["", "x", "", "", "y", ""]
    store, headers, rows = make_store(tmp_path, cells)
    empties = ["r0", "r2", "r3", "r5"]
    asc = store_ids(store, headers, rows, sort("asc"))
    desc = store_ids(store, headers, rows, sort("desc"))
    assert engine_ids(rows, sort("asc")) == asc and engine_ids(rows, sort("desc")) == desc
    assert asc == empties + ["r1", "r4"], asc  # ascending: empties first, then "x" < "y"
    assert desc == ["r4", "r1"] + empties, desc  # descending: empties last, in their file order


def test_the_pivot_keeps_the_old_order_with_empty_keys_last(tmp_path) -> None:
    """The pivot calls the sort with the default (empties last in both directions): its order is not changed."""
    keys = ["b", "", None, "a", "c"]
    rows = [{"Key": k, "Attribute": "x", "Value": i} for i, k in enumerate(keys)]
    src = ImportCandidate("inline", ["Key", "Attribute", "Value"], rows, {}, [])
    out = apply_transformations(src, [{
        "op": "pivot_column", "attribute_column": "Attribute", "value_column": "Value", "aggregation": "none",
    }])
    got = [r["Key"] for r in out.rows]
    assert got == ["a", "b", "c", "", None], got  # the keys sort ascending; the empty keys stay last, in their order


def test_error_cells_stay_last_in_both_directions_after_the_empty_cells(tmp_path) -> None:
    """The engine only (the store holds text cells): errors go last, after the empties that now come first."""
    error = PowerQueryCellError("DataFormat.Error", "bad", "bad", "text", row=3)
    cells: list[Any] = ["b", None, error, "a", ""]
    rows = [{"id": f"r{i}", "v": c} for i, c in enumerate(cells)]
    assert engine_ids(rows, sort("asc")) == ["r1", "r4", "r3", "r0", "r2"]
    assert engine_ids(rows, sort("desc")) == ["r0", "r3", "r1", "r4", "r2"]
