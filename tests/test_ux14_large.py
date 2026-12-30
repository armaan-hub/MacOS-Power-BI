"""UX14.1: large tables. Expected values: the in-memory path on the same rows and plain Python on those rows."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

NOW = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
HEADERS = ["When", "Clock", "Region", "Amount", "Qty", "Score", "Wait"]
WAITS = ["1.02:03:04", "00:00:01.5", "-00:00:01", "1000.00:00:00", "00:00:10", "", "abc", "12.10:00:00.25"]
NUMBERS = ["1", "1.0", "2.5", "-0.0", "0", "", "3"]


def stamp(hours_ago: int) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S")


def data() -> list[list[str]]:
    """Regions: North 30, South 20, East 20 (a tie), West 10 per block; a blank and a spaced name."""
    block = [("North", "30"), ("South", "20"), ("East", "20"), ("West", "10"), ("", "5"), (" West", "1"),
             ("", ""), ("Gap", "")]
    out = []
    for i in range(640):
        region, amount = block[i % len(block)]
        out.append([stamp(i % 6), f"{i % 6 + 8:02d}:00:00", region, amount, str(i % 4), NUMBERS[i % len(NUMBERS)],
                    WAITS[i % len(WAITS)]])
    return out


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        yield sweep.build_controllers(tmp_path_factory.mktemp("ux14"), data())
    finally:
        sweep.HEADERS = saved


def pair(tmp_path_factory, headers, rows):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux14"), rows)
    finally:
        sweep.HEADERS = saved


def drawn(both, setup, read):
    """(in memory, large) for the same visual."""
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        controller._relative_filter_anchor_time = NOW
        setup(controller)
        out.append(sweep.settle(app, controller, read))
    return out


def column_chart(controller, then=None):
    sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")])
    if then:
        then(controller)


def sums(rows) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in rows:
        if row[3]:
            out[row[2].strip() or "Unknown"] = out.get(row[2].strip() or "Unknown", 0) + float(row[3])
    return out


@pytest.mark.parametrize("direction,count", [("top", 2), ("top", 3), ("bottom", 2)])
def test_top_n_matches_memory_and_python(both, direction, count):
    memory, store = drawn(both, lambda c: column_chart(c, lambda c: c.addVisualTopNFilter(
        "v", c._active_model_table_id(), "Region", direction, count, "Amount")), sweep.series())
    totals = sums(data())
    sign = -1 if direction == "top" else 1
    chosen = sorted(totals, key=lambda name: (sign * totals[name], name.casefold(), name))[:count]
    assert memory == store, both[2].statusMessage
    assert {item["label"].strip() or "Unknown" for item in store} - {"(Blank)"} <= set(chosen) | {""}
    assert sum(item["value"] for item in store) == pytest.approx(sum(totals[name] for name in chosen))


def test_distinct_count_of_a_number_column(both):
    memory, store = drawn(both, lambda c: sweep.add(c, "card", [("Fields", "__dax_measure__:Scores")]) if any(
        m["name"] == "Scores" for m in c._project["model"].get("measures", [])) else (
            c.create_measure("Scores", "DISTINCTCOUNT(sales[Score])"),
            sweep.add(c, "card", [("Fields", "__dax_measure__:Scores")])), sweep.getter("card"))
    plain = len({float(v) if v else None for v in NUMBERS})  # 1 and 1.0 one, -0.0 and 0 one, the blank one
    assert store["value"] == str(plain), store
    assert memory["value"] == str(plain), memory  # OI-261: numbers in memory too


RULE = {"direction": "last", "count": 2, "unit": "hours"}


def relative(controller):
    column_chart(controller)
    assert controller.addPageRelativeTimeFilter(
        controller._active_model_table_id(), "When", "last", 2, "hours"), controller.statusMessage
    controller._relative_filter_anchor_time = NOW


def test_relative_time_filter(both):
    memory, store = drawn(both, relative, sweep.series())
    want = sum(float(r[3]) for r in data() if r[3] and NOW - timedelta(hours=2)
               <= datetime.fromisoformat(r[0]).replace(tzinfo=timezone.utc) <= NOW)
    assert memory == store, both[2].statusMessage
    assert sum(item["value"] for item in store) == pytest.approx(want)


@pytest.mark.parametrize("column,value,keep", [
    ("When", stamp(2), lambda r: r[0] >= stamp(2)),
    ("Clock", "11:00:00", lambda r: r[1] >= "11:00:00"),
])
def test_date_time_and_time_filters(both, column, value, keep):
    memory, store = drawn(both, lambda c: column_chart(c, sweep.page_rule(column, "greater_than_or_equal", value)),
                          sweep.series())
    assert memory == store, both[2].statusMessage
    assert sum(item["value"] for item in store) == pytest.approx(sum(float(r[3]) for r in data() if r[3] and keep(r)))


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Region")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Clock")]),
])
def test_text_size_is_left_out_as_in_memory(both, vtype, wells):
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    want: dict[str, list[float]] = {}
    for row in data():
        sums_of = want.setdefault(row[2], [0.0, 0.0])  # " West" is its own point
        sums_of[0] += float(row[4])
        sums_of[1] += float(row[3] or 0)
    assert sorted((p["x"], p["y"]) for p in store) == sorted((x, y) for region, (x, y) in want.items()
                                                            if any(r[3] for r in data() if r[2] == region))
    if wells[3][1] == "Region":  # UX34.A1 (OI-821): a Text column with a word is counted, also as a Size
        rows_of = {region: sum(1 for r in data() if r[2] == region and r[2].strip()) for region in want}
        assert sorted(p["size"] for p in store if "size" in p) == sorted(
            float(n) for region, n in rows_of.items() if n and any(r[3] for r in data() if r[2] == region)), store
    else:
        assert not any("size" in p for p in store)


def test_empty_card_prompt(both):
    memory, store = drawn(both, lambda c: sweep.add(c, "card", []), sweep.getter("card"))
    assert memory["value"] == "Add a field"
    assert store == memory


@pytest.mark.parametrize("values", [["2"], ["2", "3"]])
@pytest.mark.parametrize("operator", ["is_any_of", "is_none_of"])
def test_number_list_filter_on_odd_cells(operator, values):
    """OI-245. No import types a column with x or 1,000 as a number, so the row condition is run on such cells itself."""
    import duckdb

    from analytics_studio import controller as studio
    from analytics_studio.store import dax_route

    cells = ["1", "2", "3.0", "x", "1,000", "", " "]
    clause = {"operator": operator, "values": values}
    compiled = studio._compile_report_filter(
        {"clauses": [clause], "logic": "and"}, "whole_number", NOW.date(), NOW)
    want = [c for c in cells if studio._report_filter_matches(c, compiled, "whole_number")]
    connection = duckdb.connect()
    connection.execute("CREATE TABLE t(n VARCHAR, i INTEGER)")
    connection.executemany("INSERT INTO t VALUES (?, ?)", [(c, i) for i, c in enumerate(cells)])
    sql = dax_route._row_clause("n", "whole_number", clause)
    assert [r[0] for r in connection.execute(f"SELECT n FROM t WHERE {sql} ORDER BY i").fetchall()] == want


def test_duration_odd_forms_convert_as_in_memory(both, app=None):
    from analytics_studio.power_query_values import duration_cell_text, is_cell_error

    app, memory, store = both
    for controller in (memory, store):
        sweep.reset(controller)
        assert controller.setColumnType("Wait", "duration"), controller.statusMessage
        deadline = time.monotonic() + 30
        while controller._large_import_job is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
    want = [r["Wait"] for r in memory._query_candidates[memory._active_source_id].rows][: len(WAITS)]
    want = ["" if v is None or is_cell_error(v) else duration_cell_text(v) for v in want]
    app.processEvents()
    model = store.dataModel
    names = [str(model.headerData(i, Qt.Orientation.Horizontal)).split("\n")[0] for i in range(model.columnCount())]
    got = [model.data(model.index(row, names.index("Wait"))) for row in range(len(WAITS))]
    assert got == want, store.statusMessage
    plain = ["1.02:03:04", "00:00:01.5000000", "-00:00:01", "1000.00:00:00", "00:00:10", "", "", ""]  # days with a fraction are not converted
    assert got == plain


def test_drill_through_from_a_related_category(app_qt, tmp_path):
    """OI-200: page 2 takes customers[Segment]; drilling from a Segment column of a large table filters it."""
    import test_ux11_store_relationship as star

    controller = star.build(app_qt, tmp_path)
    star.relate(controller)
    star.add(controller, "column", "c", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])
    controller.add_page()
    second = controller._active_page_id
    controller.selectTable(star.table_source(controller, "customers"))
    controller.selectVisual("")
    assert controller.addDrillThroughField("Segment"), controller.statusMessage
    controller.selectTable(star.table_source(controller, "sales"))
    star.add(controller, "column", "d", [("X-axis", "sales", "Channel"), ("Y-axis", "sales", "Amount")])
    controller.setActivePage(0)
    star.series(app_qt, controller, "c")
    assert [t["id"] for t in controller.drillThroughTargets("c", "Retail")] == [second], controller.statusMessage
    assert controller.drillThrough("c", "Retail", second), controller.statusMessage
    want = star.total_by(lambda r: r[1], lambda r: star.by_segment(r) == "Retail")
    assert star.series(app_qt, controller, "d") == want
    assert controller.drillThroughBack()


@pytest.fixture(scope="module")
def app_qt():
    return QApplication.instance() or QApplication(["ux14"])


def test_top_n_on_a_field_that_is_not_the_axis(tmp_path_factory):
    both = pair(tmp_path_factory, HEADERS, data())
    def rule(controller):
        column_chart(controller)
        page = controller._active_page()
        table = controller._active_model_table_id()
        page["visual_filters"] = [{
            "table_id": table, "column": "Wait", "visual_name": "v", "logic": "and",
            "clauses": [{"operator": "top_n", "direction": "top", "count": 2,
                         "order_by": {"table_id": table, "column": "Qty"}}]}]
        controller._report_filter_context_cache.clear()
        controller._refresh_report()

    memory, store = drawn(both, rule, sweep.series())
    assert store == memory and store, (both[2].statusMessage, both[2].visualErrorMessage("v"))
    totals: dict[str, int] = {}
    for row in data():
        label = row[6].strip() or "Unknown"
        totals[label] = totals.get(label, 0) + int(row[4])
    chosen = sorted(totals, key=lambda name: (-totals[name], name.casefold(), name))[:2]
    want = sum(float(r[3]) for r in data() if r[3] and (r[6].strip() or "Unknown") in chosen)
    assert sum(item["value"] for item in store) == pytest.approx(want)


def test_relative_date_counts_from_the_same_day_as_in_memory(both):
    """The local day and the UTC day differ for some hours of each night: both paths count from the anchor day."""
    store = both[2]
    saved = store._relative_filter_anchor_date
    store._relative_filter_anchor_date = NOW.date()
    try:
        built = store._store_relative_date({"logic": "and", "clauses": [
            {"operator": "relative_date", "direction": "this", "unit": "days", "count": 1, "include_today": True}]})
    finally:
        store._relative_filter_anchor_date = saved
    assert [c["value"] for c in built["clauses"]] == [NOW.date().isoformat()] * 2


def test_a_date_time_filter_with_too_many_values_to_name_is_sent_as_one_text(both, monkeypatch):
    """UX15.2 (expectation change, OI-202): above the list size the kept cells go as ONE text, no longer a refusal."""
    from analytics_studio.store import dax_route

    monkeypatch.setattr(dax_route, "_CELL_FILTER_LITERALS", 1)
    answer = dax_route.route_cell_filter(
        both[2]._project, "When", lambda text: text >= stamp(2), project_store=both[2]._project_store,
        candidates=both[2]._loaded_candidates)
    assert isinstance(answer, dax_route.RowCondition) and "string_split" in answer.sql, answer


def test_top_n_on_a_field_with_2500_values(tmp_path_factory):
    rows = [["2026-01-10T10:00:00", "10:00:00", f"C{i:04d}", str(i % 997 + 1), "1", "1", ""] for i in range(2500)]
    both = pair(tmp_path_factory, HEADERS, rows)
    memory, store = drawn(both, lambda c: column_chart(c, lambda c: c.addVisualTopNFilter(
        "v", c._active_model_table_id(), "Region", "top", 3, "Amount")), sweep.series())
    totals = {r[2]: float(r[3]) for r in rows}
    chosen = sorted(totals, key=lambda name: (-totals[name], name.casefold(), name))[:3]
    assert memory == store, both[2].statusMessage
    assert sorted((item["label"], item["value"]) for item in store) == sorted((name, totals[name]) for name in chosen)


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Tag")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Tag"), ("Size", "Tag")]),
    ("map", [("Latitude", "Qty"), ("Longitude", "Qty"), ("Location", "Region"), ("Size", "Tag")]),
])
def test_text_size_holding_some_numbers(tmp_path_factory, vtype, wells):
    tags, regions = ["x", "5", "5", "1,000", "", "2.5"], ["North", "South"]
    rows = [[regions[i % 2], str(i % 7), "1", tags[i % len(tags)]] for i in range(60)]
    both = pair(tmp_path_factory, ["Region", "Amount", "Qty", "Tag"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    numbers = {"5": 5.0, "1,000": 1000.0, "2.5": 2.5}
    key = 3 if ("Details", "Tag") in wells else 0
    want: dict[str, float] = {}
    for row in rows:
        if row[3] in numbers:
            want[row[key]] = want.get(row[key], 0.0) + numbers[row[3]]
    if vtype == "scatter":  # UX34.A1 (OI-821): counted, so the size is the filled cells
        want = {}
        for row in rows:
            if row[3]:
                want[row[key]] = want.get(row[key], 0.0) + 1
    sized = [p["size"] for p in store if p.get("size") is not None]
    assert sorted(sized) == sorted(want.values()), store
