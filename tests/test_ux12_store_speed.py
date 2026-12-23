"""UX12.2: a report change on a large table asks the store only for what changed, and never draws an old answer.

Every change is applied to two controllers without a reset in between: the in-memory one is the reference, the
large-table one keeps answers by key. A key that forgot an input would show the old number.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402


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
