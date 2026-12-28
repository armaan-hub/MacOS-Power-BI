"""UX12.2: a report change on a large table asks the store only for what changed, and never draws an old answer.

Every change is applied to two controllers without a reset in between: the in-memory one is the reference, the
large-table one keeps answers by key. A key that forgot an input would show the old number.
"""

from __future__ import annotations

import csv
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402
from tests import test_ux11_store_relationship as star  # noqa: E402


@pytest.fixture(scope="module")
def pair(tmp_path_factory: pytest.TempPathFactory):
    data = sweep.rows()
    return (data, *sweep.build_controllers(tmp_path_factory.mktemp("ux122"), data))


@pytest.fixture
def two(pair):
    """Both controllers on an empty page with a column chart, a card and a slicer; `asked` lists the store requests."""
    data, app, memory, store = pair
    asked: list[tuple] = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Product"), ("Y-axis", "Amount")])
    real = store._store_submit

    def counted(slot, key, work):
        asked.append(slot)
        return real(slot, key, work)

    store._store_submit = counted
    yield data, app, memory, store, asked
    del store._store_submit


def chart(app, controller, title="v"):
    return sweep.settle(app, controller, lambda c: c.visualSeries(title))


def totals(data, keep=lambda row: True) -> dict[str, float]:
    product, amount = sweep.HEADERS.index("Product"), sweep.HEADERS.index("Amount")
    out: dict[str, Decimal] = {}
    for row in data:
        if keep(dict(zip(sweep.HEADERS, row))):
            out[row[product]] = out.get(row[product], Decimal(0)) + Decimal(row[amount])
    return {key: float(value) for key, value in out.items()}


def values(series) -> dict[str, float]:
    return {point["label"]: pytest.approx(point["value"]) for point in series}


def test_page_filter_then_clear_shows_each_number_and_the_clear_asks_nothing(two):
    data, app, _memory, store, asked = two
    assert values(chart(app, store)) == totals(data)
    assert store.addPageFilter(store._active_model_table_id(), "Region", "East")
    assert values(chart(app, store)) == totals(data, lambda r: r["Region"] == "East")
    asked.clear()
    store._active_page()["filters"] = []
    store._refresh_report()
    assert values(chart(app, store)) == totals(data), "the unfiltered answer comes back"
    assert asked == [], "it was remembered by its key"


@pytest.mark.parametrize("change", [
    lambda c: c.set_field_aggregation("Y-axis", "Amount", "count"),
    lambda c: c.set_field_aggregation("Y-axis", "Amount", "average"),
    lambda c: c.addPageFilter(c._active_model_table_id(), "Channel", sweep.CHANNELS[0]),
    lambda c: c.toggle_cross_filter("other", sweep.REGIONS[0]),
    lambda c: (c.selectVisual("v"), c.add_field_to_well("Legend", "Channel")),
], ids=["count", "average", "page_filter", "bar_click", "well"])
def test_a_changed_input_draws_the_new_number(two, change):
    _data, app, memory, store, _asked = two
    for controller in (memory, store):
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="other")
        controller.selectVisual("v")
    before = chart(app, store)
    assert before == chart(app, memory)
    for controller in (memory, store):
        change(controller)
    after = chart(app, store)
    assert after == chart(app, memory)
    assert after != before


def test_a_measure_and_a_measure_it_uses(two):
    data, app, _memory, store, _asked = two
    store.create_measure("Base", "SUM(sales[Amount])")
    store.create_measure("Twice", "[Base] * 2")
    sweep.add(store, "card", [("Fields", "__dax_measure__:Twice")], title="k")
    read = lambda: sweep.settle(app, store, lambda c: c.visualCardData("k"))["value"]  # noqa: E731
    one = read()
    store.update_measure("Base", "Base", "SUM(sales[Amount]) * 10")
    ten = read()
    assert ten != one
    whole = sum(totals(data).values())
    assert float(ten.replace(",", "")) == pytest.approx(whole * 20, rel=1e-6)


def test_a_change_to_one_visual_asks_for_that_visual_only(two):
    _data, app, _memory, store, asked = two
    sweep.add(store, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="other")
    chart(app, store)
    chart(app, store, "other")
    asked.clear()
    store.selectVisual("other")
    store.set_field_aggregation("Y-axis", "Amount", "count")
    chart(app, store)
    chart(app, store, "other")
    assert {slot[1] for slot in asked if slot[0] == "visual"} == {"other"}


def test_a_format_switch_that_changes_no_number_asks_nothing(two):
    _data, app, _memory, store, asked = two
    chart(app, store)
    asked.clear()
    store.selectVisual("v")
    store.set_visual_property("title_visible", False)
    store._refresh_report()
    chart(app, store)
    assert asked == []


def test_a_late_answer_for_an_old_key_is_never_drawn(two):
    data, app, _memory, store, _asked = two
    store.set_field_aggregation("Y-axis", "Amount", "count")
    store.visualSeries("v")  # the count request is running
    store.set_field_aggregation("Y-axis", "Amount", "sum")
    assert values(chart(app, store)) == totals(data)


def test_remembered_answers_are_bounded(two):
    _data, _app, _memory, store, _asked = two
    store._store_answers.clear()
    for number in range(StudioController._STORE_ANSWERS_MAX + 5):
        store._store_remember(("k", number), [1])
    assert len(store._store_answers) == StudioController._STORE_ANSWERS_MAX
    assert ("k", 0) not in store._store_answers
    store._store_remember(("big", 1), [1] * (StudioController._STORE_ANSWER_ROWS_MAX - 3))
    assert sum(size for _, size in store._store_answers.values()) <= StudioController._STORE_ANSWER_ROWS_MAX
    store._store_remember(("too big", 1), [1] * (StudioController._STORE_ANSWER_ROWS_MAX + 1))
    assert ("too big", 1) not in store._store_answers
    store._store_remember(("clock", "YEAR(TODAY())"), [1])
    assert ("clock", "YEAR(TODAY())") not in store._store_answers


def test_a_refresh_while_the_same_request_is_pending_submits_nothing_and_still_draws(two):
    data, app, _memory, store, asked = two
    store._store_answers.clear()
    store._store_state.clear()
    asked.clear()
    assert store.visualSeries("v") == []
    assert len(asked) == 1
    store._refresh_report()
    assert store.visualSeries("v") == []
    assert [slot for slot in asked if slot[0] == "visual"] == asked[:1]
    assert values(chart(app, store)) == totals(data)
    assert len([slot for slot in asked if slot[0] == "visual"]) == 1


# ------------------------------------------------------------------ changes that rewrite the table or the model
@pytest.fixture
def own(tmp_path: Path):
    """A large table of its own: the test changes its rows, columns or steps."""
    data = sweep.rows()
    app, _memory, store = sweep.build_controllers(tmp_path, data)
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Product"), ("Y-axis", "Amount")])
    yield data, app, store, tmp_path
    store._close_project_store()


def wait_for_job(app, store) -> None:
    deadline = time.monotonic() + 60
    while store._large_import_job is not None:
        assert time.monotonic() < deadline, "the store job did not end"
        app.processEvents()
        time.sleep(0.01)


def labels(series) -> list[str]:
    return [point["label"] for point in series]


def test_drill_draws_the_next_level(two):
    data, app, _memory, store, _asked = two
    sweep.add(store, "column", [("X-axis", "Date"), ("Y-axis", "Amount")], title="d")
    years: dict[str, Decimal] = {}
    quarters: dict[str, Decimal] = {}
    for row in data:
        day, amount = row[sweep.HEADERS.index("Date")], Decimal(row[sweep.HEADERS.index("Amount")])
        years[day[:4]] = years.get(day[:4], Decimal(0)) + amount
        name = f"Qtr {(int(day[5:7]) - 1) // 3 + 1}"
        quarters[name] = quarters.get(name, Decimal(0)) + amount
    assert values(chart(app, store, "d")) == {k: float(v) for k, v in years.items()}
    store.selectVisual("d")
    store.drillToNextLevel()
    assert values(chart(app, store, "d")) == {k: float(v) for k, v in quarters.items()}


def test_sort_changes_the_order(two):
    data, app, _memory, store, _asked = two
    ascending = sorted(totals(data), key=totals(data).get)
    assert labels(chart(app, store)) == ascending[::-1]
    store.selectVisual("v")
    store.set_visual_property("sort_by", "value")
    store.set_visual_property("sort_order", "asc")
    assert labels(chart(app, store)) == ascending


def test_top_n_keeps_the_three_largest(two):  # UX14.1: was refused on a large table
    data, app, _memory, store, _asked = two
    chart(app, store)
    assert store.addVisualTopNFilter("v", store._active_model_table_id(), "Product", "top", 3, "Amount")
    best = sorted(totals(data).items(), key=lambda item: -item[1])[:3]
    assert values(chart(app, store)) == dict(best)


def test_undo_and_redo_of_a_report_change_draw_the_right_number(two):
    data, app, _memory, store, _asked = two
    east = totals(data, lambda r: r["Region"] == "East")
    chart(app, store)
    assert store.addPageFilter(store._active_model_table_id(), "Region", "East")
    assert values(chart(app, store)) == east
    assert store.undo()
    assert values(chart(app, store)) == totals(data)
    assert store.redo()
    assert values(chart(app, store)) == east


def test_undo_and_redo_of_a_table_step_draw_the_right_number(own):
    data, app, store, _work = own
    source = str(store._active_store_candidate.source_id)
    first = totals(data[:1000])
    assert values(chart(app, store)) == totals(data)
    for _attempt in ("do", "redo"):
        assert store.keepTopStoreRows(source, 1000), store.statusMessage
        wait_for_job(app, store)
        assert values(chart(app, store)) == first
        assert store.undoLastStoreStep(source), store.statusMessage
        wait_for_job(app, store)
        assert values(chart(app, store)) == totals(data)


def test_data_refresh_draws_the_new_rows(own):
    data, app, store, work = own
    assert values(chart(app, store)) == totals(data)
    with (work / "sales.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([sweep.HEADERS, *data[:1000]])
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(StudioController, "_run_store_summary_dialog", lambda self, candidate: None):
        assert store.reloadLargeTable(), store.statusMessage
        wait_for_job(app, store)
    assert values(chart(app, store)) == totals(data[:1000])


def test_rename_of_a_used_column_is_refused_and_of_an_unused_one_keeps_the_numbers(own):
    data, app, store, _work = own
    source = str(store._active_store_candidate.source_id)
    chart(app, store)
    assert not store.renameStoreColumn(source, "Product", "Thing")
    assert "still used by visual 'v'" in store.statusMessage
    assert store.renameStoreColumn(source, "City", "Town"), store.statusMessage
    wait_for_job(app, store)
    assert values(chart(app, store)) == totals(data)


def test_column_type_change_draws_the_new_number(own):
    data, app, store, _work = own
    sweep.reset(store)
    sweep.add(store, "column", [("X-axis", "Date"), ("Y-axis", "Amount")])
    date, amount = sweep.HEADERS.index("Date"), sweep.HEADERS.index("Amount")
    days: dict[str, Decimal] = {}
    years: dict[str, Decimal] = {}
    for row in data:
        days[row[date]] = days.get(row[date], Decimal(0)) + Decimal(row[amount])
        years[row[date][:4]] = years.get(row[date][:4], Decimal(0)) + Decimal(row[amount])
    assert values(chart(app, store)) == {key: float(value) for key, value in years.items()}
    assert store.setColumnType("Date", "text"), store.statusMessage
    wait_for_job(app, store)
    # UX25 (plan 36.3): the text of a date is Power BI's en-US text, 1/5/2024 (pq_change_type_answers.json c0537)
    us = {f"{int(key[5:7])}/{int(key[8:])}/{key[:4]}": value for key, value in days.items()}
    assert values(chart(app, store)) == {key: float(value) for key, value in us.items()}


def test_a_relationship_change_draws_the_new_number(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    store = star.build(app, tmp_path)
    try:
        star.relate(store)
        star.add(store, "column", "s", [("X-axis", "customers", "Segment"), ("Y-axis", "sales", "Amount")])
        by_segment = star.total_by(star.by_segment)
        assert star.series(app, store, "s") == by_segment
        star.relate(store, from_column="Channel", to_column="Channel")  # no sales channel is a customer channel
        assert star.series(app, store, "s") == {"": sum(by_segment.values())}
        star.relate(store)
        assert star.series(app, store, "s") == by_segment
    finally:
        store._close_project_store()


# ---- UX15.4 (OI-220) ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("stop", [
    lambda store: store.cancelStoreCalculations(),            # the Cancel button: the answer has not arrived yet
    lambda store: store._store_requests._cancel_all_hook(),  # what a store write does to the running readers
], ids=["cancel", "store_write"])
def test_a_refresh_before_the_canceled_answer_asks_once(two, stop):
    data, app, _memory, store, asked = two
    chart(app, store)  # the request manager is there
    store._store_answers.clear()
    store._store_state.clear()
    asked.clear()
    assert store.visualSeries("v") == []  # pending
    stop(store)
    for _ in range(2):  # both before the event loop delivers anything
        store._refresh_report()
        store.visualSeries("v")
    assert len([slot for slot in asked if slot[0] == "visual"]) == 2, asked  # the first, then once more
    assert values(chart(app, store)) == totals(data)


def test_a_date_axis_on_a_large_table_is_grouped_by_year(two):
    data, app, _memory, store, _asked = two
    sweep.add(store, "column", [("X-axis", "Date"), ("Y-axis", "__dax_measure__:Total")], title="by date")
    store._store_answers.clear()
    store._store_state.clear()
    series = chart(app, store, "by date")
    date, amount = sweep.HEADERS.index("Date"), sweep.HEADERS.index("Amount")
    years = {str(row[date])[:4] for row in data if row[date]}
    assert len(series) == (len(years) if len(years) > 1 else len({str(row[date])[5:7] for row in data if row[date]}))
    assert sum(point["value"] for point in series) == pytest.approx(
        float(sum(Decimal(row[amount]) for row in data if row[date])))
