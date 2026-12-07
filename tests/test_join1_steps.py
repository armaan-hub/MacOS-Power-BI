"""JOIN1 steps: a step between Table.NestedJoin and Table.ExpandTableColumn.

tests/pq_join_steps_answers.json: 10 rows measured in Power BI. Keeper steps (SelectRows, RenameColumns, RemoveColumns,
ReorderColumns, AddColumn, TransformColumnTypes) keep the join's own order; Table.Buffer gives the left order; a
sort-fused join followed by SelectRows equals the sort-fused direct form.

The six variants at the end are NOT Power BI answers: they are rule-derived from join_order (keeper steps keep the
join order, Table.Buffer gives the NestedJoin row order) and are marked so in their names. Steps the measurements do not
cover (Distinct, Skip, ...) must refuse with the engine gap, never a guessed order.
"""

import json
import os

import pytest

from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import join_order as J

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_ROOT, "tests", "pq_join_steps_answers.json"), encoding="utf-8") as fh:
    MEASURED = json.load(fh)

LEFT = [(1, "x"), (2, "y"), (3, "z")]  # (k, a)
RIGHT = [(3, "c"), (1, "a"), (1, "b")]  # (k, v)
LEFT_KEYS = [k for k, _a in LEFT]
RIGHT_KEYS = [k for k, _v in RIGHT]
NESTED = ('Table.NestedJoin(#table({"k","a"},{{1,"x"},{2,"y"},{3,"z"}}),"k",'
          '#table({"k","v"},{{3,"c"},{1,"a"},{1,"b"}}),"k","j",JoinKind.%s)')


def _cell(v):
    if v is None:
        return "null"
    if isinstance(v, int):
        return f"number:{v}"
    return f'text:"{v}"'


def _rule_text(kind, names, order):
    """Expanded rows of the rule: order 'join' = join_order.join_pairs; 'rows' = the NestedJoin row order (what
    Table.Buffer leaves). names: the output columns (z = k, from AddColumn)."""
    if order == "join":
        entries = list(J.join_pairs(LEFT_KEYS, RIGHT_KEYS, kind))
    else:
        entries = [(i, j) for i, js in J.nested_rows(LEFT_KEYS, RIGHT_KEYS, kind) for j in js]
    rows = []
    for i, j in entries:
        left = LEFT[i - 1] if i else (None, None)
        right = RIGHT[j - 1] if j else (None, None)
        k, a = left
        v = right[1]
        vals = {"k": k, "a": a, "a2": a, "v": v, "z": k}
        cells = [vals[n] for n in names]
        rows.append("list:[" + ",".join(_cell(c) for c in cells) + "]")
    cols = ",".join(f'"{n}":"any"' for n in names)
    return f"V:table:cols=[{cols}];rows=[" + ",".join(rows) + "]"


def _variant(kind, step):
    base = NESTED % kind
    if step == "rename":
        return f'Table.ExpandTableColumn(Table.RenameColumns({base},{{{{"a","a2"}}}}),"j",{{"v"}})', ["k", "a2", "v"]
    if step == "addcol":
        return f'Table.ExpandTableColumn(Table.AddColumn({base},"z",each [k]),"j",{{"v"}})', ["k", "a", "v", "z"]
    return f'Table.ExpandTableColumn(Table.Buffer({base}),"j",{{"v"}})', ["k", "a", "v"]


@pytest.mark.parametrize("row", MEASURED, ids=[r["id"] for r in MEASURED])
def test_measured_power_bi_answer(row):
    assert evaluate_to_text(row["m"]) == row["answer"]


@pytest.mark.parametrize("kind", ["FullOuter", "RightOuter"])
@pytest.mark.parametrize("step", ["rename", "addcol"])
def test_variant_keeper_step_keeps_join_order_rule_derived(kind, step):
    # rule-derived, not measured: a keeper step keeps the join's order
    expr, names = _variant(kind, step)
    expected = _rule_text(kind, names, "join")
    assert evaluate_to_text(expr) == expected


@pytest.mark.parametrize("kind", ["FullOuter", "RightOuter"])
def test_variant_buffer_gives_nested_row_order_rule_derived(kind):
    # rule-derived, not measured: Table.Buffer leaves the NestedJoin row order (left order for LeftOuter)
    expr, names = _variant(kind, "buffer")
    assert evaluate_to_text(expr) == _rule_text(kind, names, "rows")


@pytest.mark.parametrize("step", ["Table.Distinct(%s)", "Table.Skip(%s,1)", "Table.FirstN(%s,2)"])
def test_unmeasured_step_is_an_explicit_gap(step):
    text = evaluate_to_text('Table.ExpandTableColumn(' + (step % (NESTED % "LeftOuter")) + ',"j",{"v"})')
    assert text.startswith("ERR:") and "not supported by this engine yet" in text


def test_many_to_many_join_refuses_with_the_list_limit_before_building_rows():
    # LIM1: 40 x 40 matching keys would make 1,600 rows; a 500-item budget refuses before they are built
    from analytics_studio.m_engine import budget as B
    left = ", ".join("{1, %d}" % i for i in range(40))
    right = ", ".join("{1, %d}" % i for i in range(40))
    expr = ('Table.Join(#table(type table [k = Int64.Type, a = Int64.Type], {%s}), {"k"}, '
            '#table(type table [k2 = Int64.Type, b = Int64.Type], {%s}), {"k2"})' % (left, right))
    with pytest.raises(B.EvaluationLimit) as info:
        with B.limit(items=500):
            evaluate_to_text(expr)
    assert info.value.limit == "list size"
