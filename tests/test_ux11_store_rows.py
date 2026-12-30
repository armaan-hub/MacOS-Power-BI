"""UX11.2: the store answers a visual with grouped rows. Expected values are plain Python over the same rows."""

from __future__ import annotations

import os
import sys
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from analytics_studio.store import dax_route, dax_sql
from analytics_studio.store.pq_plan import PY_WHITESPACE, _text_literal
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
    '\'SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) AS k, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END FROM "t_csv" GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) ORDER BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) ASC\'',
    '\'SELECT s.k, v.x0 FROM (SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) AS g, (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) AS k, MIN("__rn") AS o FROM "t_csv" GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END)) s JOIN (SELECT (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END) AS g, CASE WHEN COUNT(*) = 0 THEN NULL ELSE SUM(TRY_CAST(NULLIF("qty", \\\'\\\') AS HUGEINT)) END AS x0 FROM "t_csv" WHERE (translate(rtrim(COALESCE("product", \\\'\\\'), chr(0) || chr(1) || chr(2) || chr(3) || chr(4) || chr(5) || chr(6) || chr(7) || chr(8) || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(14) || chr(15) || chr(16) || chr(17) || chr(18) || chr(19) || chr(20) || chr(21) || chr(22) || chr(23) || chr(24) || chr(25) || chr(26) || chr(27) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32)), \\\'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\\', \\\'abcdefghijklmnopqrstuvwxyz\\\') = \\\'p03\\\') GROUP BY (CASE WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'TRUE\\\' THEN \\\'TRUE\\\' WHEN UPPER(TRIM(COALESCE("paid", \\\'\\\'))) = \\\'\\\' THEN \\\'\\\' ELSE \\\'FALSE\\\' END)) v ON s.g IS NOT DISTINCT FROM v.g ORDER BY s.g ASC\'',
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


def _without_commas(name: str) -> str:
    shape = r"\s*[+-]?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]*)?([eE][+-]?[0-9]+)?\s*"
    col = f'"{name}"'
    bare = f"trim({col}, {_text_literal(PY_WHITESPACE)})"  # UX32 (OI-755): a cell outside ASCII is stripped first

    def grouped(value: str) -> str:
        return f"(strpos({value}, ',') > 0 AND regexp_full_match({value}, '{shape}'))"

    return (f"CASE WHEN strlen({col}) > length({col}) THEN CASE WHEN {grouped(bare)} "
            f"THEN replace({bare}, ',', '') ELSE {bare} END "
            f"WHEN {grouped(col)} THEN replace({col}, ',', '') ELSE {col} END")


def test_one_column_sql_is_unchanged():
    """The SQL of a one-column group, printed by the code before UX11.2 (5a61f2b9): byte for byte. UX17.3 OI-264 (expectation change): the true/false key now keeps the blank apart."""
    kwargs = dict(home_table="t", tables={"t": TYPES}, store_tables={"t": "t_csv"}, column_meta={}, measures={})
    want = iter(FIX37_SQL)
    for column in ("region", "pay", "paid"):
        for context in ((), ('t[product] = "P03"',)):
            plan = dax_sql.plan_group_by("SUM(t[qty])", group_by=("t", column), filter_context=context, **kwargs)
            # UX31 (OI-755): a number cell is cast with its thousands commas out; nothing else of the text changed
            sql = plan.sql
            for name in ("qty", "pay"):
                sql = sql.replace(f"NULLIF({_without_commas(name)}, '')", f"NULLIF(\"{name}\", '')")
            assert repr(sql) == next(want)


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


def test_date_axis_grain_auto(env, tmp_path: Path):
    # UX21.A1 OI-451: a column with a blank cell keeps its days, as the in-memory axis does
    answer = rows_of(env, [("t", "pay", "auto")], [("v", "SUM(t[qty])")])
    assert answer.grains == ("day",)
    want: dict = {}  # a day whose rows have no qty is a group with a blank value
    for row in ROWS:
        key = (row[COL["pay"]] or None,)
        want.setdefault(key, None)
        if row[COL["qty"]]:
            want[key] = (want[key] or 0) + Decimal(row[COL["qty"]])
    check(answer, want)
    rows = [row for row in ROWS if row[COL["pay"]]]  # without a blank cell: by year
    full = Env(tmp_path, rows)
    try:
        answer = rows_of(full, [("t", "pay", "auto")], [("v", "SUM(t[qty])")])
        assert answer.grains == ("year",)
        want = defaultdict(Decimal)
        for row in rows:
            if row[COL["qty"]]:
                want[(row[COL["pay"]][:4] + "-01-01",)] += Decimal(row[COL["qty"]])
        check(answer, dict(want))
    finally:
        full.close()


def test_date_axis_of_one_year_is_by_month(tmp_path: Path):
    rows = [row[:6] + ["2024-" + row[6][5:]] + row[7:] for row in ROWS[:300] if row[6]]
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


# ---------------------------------------------------------------------------------------------- the two table paths
def _controllers(tmp_path: Path):
    """The sweep's two controllers over one synthetic table: in memory, and in the large-table store."""
    root = Path(__file__).resolve().parents[1]
    if str(root / "tools") not in sys.path:
        sys.path.insert(0, str(root / "tools"))
    import store_sweep

    return store_sweep, store_sweep.build_controllers(tmp_path, store_sweep.rows())


@pytest.fixture(scope="module")
def pair(tmp_path_factory: pytest.TempPathFactory):
    return _controllers(tmp_path_factory.mktemp("ux112_pair"))


@pytest.mark.parametrize("how", ["average", "count"])
def test_average_and_count_per_legend_segment_are_taken_once(pair, how):
    sweep, (app, memory, store) = pair
    data = sweep.rows()
    col = {name: i for i, name in enumerate(sweep.HEADERS)}
    cells = defaultdict(list)
    for row in data:
        cells[(row[col["Region"]], row[col["Channel"]])].append(Decimal(row[col["Amount"]]))
    wells = [("X-axis", "Region"), ("Y-axis", "Amount"), ("Legend", "Channel")]
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", wells, agg={("Y-axis", "Amount"): how})
    got = sweep.settle(app, store, lambda c: c.visualSeries("v"))
    assert got == sweep.settle(app, memory, lambda c: c.visualSeries("v"))
    seen = 0
    for point in got:
        region = "" if point["label"] in ("(Blank)", "") else point["label"]
        for segment in point["segments"]:
            values = cells[(region, segment["label"])]
            want = len(values) if how == "count" else sum(values) / len(values)
            assert segment["value"] == pytest.approx(float(want), rel=1e-9)
            seen += 1
        assert point["value"] == pytest.approx(sum(s["value"] for s in point["segments"]))
    assert seen == len(cells)


def test_a_changed_setting_never_draws_the_old_answer(pair):
    sweep, (app, _memory, store) = pair
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
    summed = sweep.settle(app, store, lambda c: c.visualSeries("v"))
    store.set_field_aggregation("Y-axis", "Amount", "count")
    first = store.visualSeries("v")  # the new request is running: nothing, never the sums
    assert first == []
    counted = sweep.settle(app, store, lambda c: c.visualSeries("v"))
    assert counted and counted != summed and sum(p["value"] for p in counted) == sweep.ROWS


def test_an_old_result_that_arrives_late_is_dropped(pair):
    sweep, (app, _memory, store) = pair
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Product"), ("Y-axis", "Amount")])
    store.visualSeries("v")
    store.set_field_aggregation("Y-axis", "Amount", "average")  # while the first request is out
    averaged = sweep.settle(app, store, lambda c: c.visualSeries("v"))
    assert averaged and max(p["value"] for p in averaged) < 100_000


@pytest.mark.parametrize("vtype", ["pie", "donut"])
def test_pie_with_details_and_a_dax_measure_draws_what_a_small_table_draws(pair, vtype):
    sweep, (app, memory, store) = pair
    wells = [("Legend", "Region"), ("Details", "Channel"), ("Y-axis", sweep.MEASURE)]
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, wells)
    want = sweep.settle(app, memory, lambda c: c.visualSeries("v"))
    assert want and sweep.settle(app, store, lambda c: c.visualSeries("v")) == want


@pytest.mark.parametrize("legend", [False, True])
def test_ten_thousand_groups_redraw_in_under_a_second(pair, monkeypatch, legend):
    sweep, (_app, _memory, store) = pair
    sweep.reset(store)
    wells = [("X-axis", "Product"), ("Y-axis", sweep.MEASURE)] + ([("Legend", "Channel")] if legend else [])
    sweep.add(store, "column", wells)
    columns = ["Product", "Channel"] if legend else ["Product"]
    members = ("a", "b") if legend else (None,)
    rows = [
        {"Product": f"P{i:05}", **({"Channel": member} if member else {}), "__measure_0": Decimal(i + 1)}
        for i in range(10_000 // len(members)) for member in members
    ]
    data = {
        "table_id": store._active_model_table_id(), "rows": rows, "columns": columns, "headers": columns + ["__measure_0"],
        "measures": {"total": "__measure_0"}, "column_types": store._store_table()["column_types"],
    }
    monkeypatch.setattr(store, "_store_rows_for", lambda *_args, **_kwargs: dict(data))
    started = time.perf_counter()
    series = store.visualSeries("v")
    elapsed = time.perf_counter() - started
    assert len(series) == len(rows) // len(members)
    assert sum(point["value"] for point in series) == sum(float(row["__measure_0"]) for row in rows)
    assert elapsed < 1.0, elapsed


@pytest.mark.skipif(not os.environ.get("UX11_SHOTS"), reason="set UX11_SHOTS to save the real-app pictures")
def test_real_app_pictures(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    for extra in (root, root / "tools"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    from daily import user_data2
    from daily.ui import add_visual, goto
    from journeys import common
    from studio_drive import StudioDriver

    out = Path(os.environ["UX11_SHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "big.csv"
    user_data2.write_big(path)
    driver = StudioDriver(palette="light", out=tmp_path)
    driver.start()
    try:
        driver.resize(1440, 900)
        driver.click("name=ribbonCommandPrimary_data.openPicker")
        driver.files(path)
        driver.click("name=getDataSource_Text/CSV")
        driver.click("name=getDataConnectButton")
        driver.wait("visible", "name=navigatorLoadButton", timeout=240)
        for _ in range(120):
            if "[disabled]" not in common.text_of(driver, "name=navigatorLoadButton"):
                break
            time.sleep(1)
        driver.click("name=navigatorLoadButton")
        driver.wait("idle", timeout=120)
        driver.click("class=QPushButton window=Large-data table summary text=OK")
        driver.wait("idle")
        goto(driver, "Report")
        add_visual(driver, "card", {"Fields": "Amount"}, "big")
        add_visual(driver, "column", {"X_axis": "Region", "Y_axis": "Amount"}, "big", new=True)
        driver.drag("name=reportFieldName_Qty", "name=visualFieldDrop_Y_axis")
        driver.wait("idle")
        add_visual(driver, "stackedColumn", {"X_axis": "Region", "Y_axis": "Amount"}, "big", new=True)
        driver.drag("name=reportFieldName_Channel", "name=visualFieldDrop_Legend")
        driver.wait("idle")
        time.sleep(3)
        driver.wait("idle")
        driver.shot(out / "card_two_values_stacked.png")
        text = common.text_of(driver)
        assert "cannot show a large table" not in text and "Only the first value field" not in text
    finally:
        driver.stop()


def test_date_axis_of_one_year_with_blank_dates(tmp_path: Path):
    # UX28.A3 OI-619: one year of dates, some blank. Small and large agree, and each bar is the plain-Python sum.
    # NOT asserted: the grain Power BI picks for a date axis that has blanks (not measured).
    root = Path(__file__).resolve().parents[1]
    if str(root / "tools") not in sys.path:
        sys.path.insert(0, str(root / "tools"))
    import store_sweep

    data = [row[:] for row in store_sweep.rows()[:600]]
    date, amount = store_sweep.HEADERS.index("Date"), store_sweep.HEADERS.index("Amount")
    for i, row in enumerate(data):
        row[date] = "" if i % 10 == 0 else "2024-" + row[date][5:]
    app, memory, store = store_sweep.build_controllers(tmp_path, data)
    for controller in (memory, store):
        store_sweep.reset(controller)
        store_sweep.add(controller, "column", [("X-axis", "Date"), ("Y-axis", "Amount")])
    got = store_sweep.settle(app, store, lambda c: c.visualSeries("v"))
    assert got == store_sweep.settle(app, memory, lambda c: c.visualSeries("v"))
    blank = sum(Decimal(row[amount]) for row in data if not row[date] and row[amount])
    total = sum(Decimal(row[amount]) for row in data if row[amount])
    assert sum(p["value"] for p in got) == pytest.approx(float(total))
    assert [p["value"] for p in got if p["label"] in ("", "(Blank)")] == [pytest.approx(float(blank))]
    # UX29.A2 OI-742: every bar against plain Python on the rows (a column with a blank cell keeps its days, OI-451)
    want: dict = defaultdict(Decimal)
    for row in data:
        if row[amount]:
            want[row[date] or "(Blank)"] += Decimal(row[amount])
    assert len(got) == len({row[date] for row in data})
    bars = {p["label"]: p["value"] for p in got}
    assert bars == {label: pytest.approx(float(want[label])) for label in bars} and set(want) <= set(bars)
