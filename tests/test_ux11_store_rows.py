"""UX11.2: the store answers a visual with grouped rows. Expected values are plain Python over the same rows."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.store import dax_route, dax_sql
from tests.test_dax_route import TYPES, Env, make_rows

ROWS = make_rows(1500, seed=11)
COL = {name: i for i, name in enumerate(TYPES)}


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory) -> Env:
    e = Env(tmp_path_factory.mktemp("ux112"), ROWS)
    yield e
    e.close()


def rows_of(env: Env, groups, values, context=(), **more):
    answer = dax_route.route_rows(
        env.project, groups, values, project_store=env.ps, filter_context=context,
        budget_s=20.0, **more,
    )
    return answer


FIX37_SQL = (
    '\'SELECT arg_min(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), "__rn") AS k, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END FROM "t_csv" GROUP BY translate(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') ORDER BY MIN("__rn")\'',
    '\'SELECT s.k, v.x0 FROM (SELECT translate(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') AS g, arg_min(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), "__rn") AS k, MIN("__rn") AS o FROM "t_csv" GROUP BY translate(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\')) s JOIN (SELECT translate(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') AS g, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END AS x0 FROM "t_csv" WHERE (translate(rtrim(COALESCE("product", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') = \\\'p03\\\') GROUP BY translate(rtrim(COALESCE("region", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\')) v ON s.g IS NOT DISTINCT FROM v.g ORDER BY s.o\'',
    '\'SELECT COALESCE(strftime(TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE), \\\'%-m/%-d/%Y\\\'), \\\'\\\') AS k, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END FROM "t_csv" GROUP BY TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE) ORDER BY TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE) NULLS FIRST\'',
    '\'SELECT s.k, v.x0 FROM (SELECT TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE) AS g, COALESCE(strftime(TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE), \\\'%-m/%-d/%Y\\\'), \\\'\\\') AS k, MIN("__rn") AS o FROM "t_csv" GROUP BY TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE)) s JOIN (SELECT TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE) AS g, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END AS x0 FROM "t_csv" WHERE (translate(rtrim(COALESCE("product", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') = \\\'p03\\\') GROUP BY TRY_CAST(NULLIF("pay", \\\'\\\') AS DATE)) v ON s.g IS NOT DISTINCT FROM v.g ORDER BY s.g NULLS FIRST\'',
    '\'SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) AS k, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END FROM "t_csv" GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) ORDER BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) ASC\'',
    '\'SELECT s.k, v.x0 FROM (SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) AS g, (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) AS k, MIN("__rn") AS o FROM "t_csv" GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END)) s JOIN (SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END) AS g, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END AS x0 FROM "t_csv" WHERE (translate(rtrim(COALESCE("product", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') = \\\'p03\\\') GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' ELSE \\\'FALSE\\\' END)) v ON s.g IS NOT DISTINCT FROM v.g ORDER BY s.g ASC\'',
)


def fold(text: str) -> str:
    return text.rstrip(" ").lower()


def expected(groups, column: str, function: str, keep=lambda row: True):
    """Plain Python: {(member, ...): value}, members spelled as first seen in the WHOLE column, blank values skipped."""
    spelling: list[dict[str, str]] = []
    for name in groups:
        seen: dict[str, str] = {}
        for row in ROWS:
            seen.setdefault(fold(row[COL[name]]), row[COL[name]].rstrip(" "))
        spelling.append(seen)
    cells = defaultdict(list)
    for row in ROWS:
        if not keep(row):
            continue
        key = tuple(spelling[i][fold(row[COL[name]])] for i, name in enumerate(groups))
        cells[key].append(row[COL[column]])
    out = {}
    for key, values in cells.items():
        numbers = [Decimal(v) for v in values if v != ""]
        if function == "count":
            out[key] = Decimal(len(numbers)) if numbers else None
        elif not numbers:
            out[key] = None
        elif function == "sum":
            out[key] = sum(numbers)
        else:
            out[key] = sum(numbers) / len(numbers)
    return out


def check(answer, want, alias="v"):
    assert not isinstance(answer, dax_route.RouteRefusal), answer.message
    got = {labels: values[alias] for labels, values in answer.rows}
    assert set(got) == set(want)
    for key, value in want.items():
        if value is None:
            assert got[key] is None, key
        else:
            assert abs(got[key] - value) < Decimal("0.000001"), (key, got[key], value)


def test_one_column_sql_is_unchanged():
    """The SQL of a one-column group, printed by the code before UX11.2 (5a61f2b9): byte for byte."""
    kwargs = dict(home_table="t", tables={"t": TYPES}, store_tables={"t": "t_csv"}, column_meta={}, measures={})
    want = iter(FIX37_SQL)
    for column in ("region", "pay", "paid"):
        for context in ((), ('t[product] = "P03"',)):
            plan = dax_sql.plan_group_by("SUM(t[qty])", group_by=("t", column), filter_context=context, **kwargs)
            assert repr(plan.sql) == next(want)


@pytest.mark.parametrize("function,dax", [("sum", "SUM(t[amt])"), ("average", "AVERAGE(t[amt])"), ("count", "COUNT(t[amt])")])
@pytest.mark.parametrize("groups", [("region",), ("region", "product"), ("region", "product", "paid")])
def test_groups_against_python(env, function, dax, groups):
    check(rows_of(env, [("t", g, None) for g in groups], [("v", dax)]), expected(groups, "amt", function))


def test_filter_removes_groups_and_keeps_whole_column_spelling(env):
    answer = rows_of(env, [("t", "region", None), ("t", "product", None)], [("v", "SUM(t[qty])")], context=('t[id] IN {"1", "2", "3", "4", "5"}',))
    want = expected(("region", "product"), "qty", "sum", keep=lambda row: row[COL["id"]] in "12345" and len(row[COL["id"]]) == 1)
    check(answer, want)


def test_two_values_and_a_non_additive_measure(env):
    answer = rows_of(env, [("t", "region", None)], [("a", "SUM(t[qty])"), ("b", "DIVIDE(SUM(t[amt]), SUM(t[qty]))")])
    totals = expected(("region",), "amt", "sum")
    qty = expected(("region",), "qty", "sum")
    check(answer, qty, "a")
    check(answer, {k: totals[k] / qty[k] for k in qty}, "b")


def test_date_axis_grain_auto(env):
    answer = rows_of(env, [("t", "pay", "auto")], [("v", "SUM(t[qty])")])
    assert answer.grains == ("year",)
    want = defaultdict(Decimal)
    for row in ROWS:
        if row[COL["qty"]]:
            want[(row[COL["pay"]][:4] + "-01-01") if row[COL["pay"]] else None] += Decimal(row[COL["qty"]])
    check(answer, dict((key if isinstance(key, tuple) else (key,), value) for key, value in want.items()))


def test_date_axis_of_one_year_is_by_month(tmp_path: Path):
    rows = [row[:6] + ["2024-" + row[6][5:] if row[6] else ""] + row[7:] for row in ROWS[:300]]
    one = Env(tmp_path, rows)
    try:
        answer = rows_of(one, [("t", "pay", "auto")], [("v", "SUM(t[qty])")])
        assert answer.grains == ("month",)
        labels = sorted(key[0] for key, _ in answer.rows if key[0])
        assert labels == [f"2024-{month:02d}-01" for month in range(1, 13)]
    finally:
        one.close()


def test_no_group_is_one_total_row(env):
    answer = rows_of(env, [], [("v", "SUM(t[qty])")])
    want = sum(Decimal(row[COL["qty"]]) for row in ROWS if row[COL["qty"]])
    assert answer.rows == (((), {"v": want}),)


def test_row_cap_is_refused_in_words(env):
    answer = rows_of(env, [("t", "id", None)], [("v", "SUM(t[qty])")], limit=1000)
    assert isinstance(answer, dax_route.RouteRefusal) and "more than 1,000 groups" in answer.message
