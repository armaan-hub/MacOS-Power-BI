"""UX24.B1 OI-529: an unreadable hierarchy is asked once, and a page that takes a second axis field is offered."""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

from analytics_studio.store import dax_route
from test_ux22_a1_pick_family import _detail_page
from test_ux24_b1_drill_pick import ROWS, SIZES, _card, _setup, _step, built, sweep  # noqa: F401


@pytest.mark.parametrize("code", ["too_complex", "cancelled"], ids=["refusal", "time-out"])
def test_axis_rows_that_cannot_be_read_are_asked_once_per_data_and_filters(built, code):
    app, c = _setup(built, "large", "column", 2)
    c._cross_filters.clear()  # the other case's pick and filter stay on the shared report
    c._project["report"]["filters"] = []
    c._pick_rows_cache.clear()  # the other case's kept refusal would refuse the pick below
    _step(c, "drillExpandAll")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    c.toggle_cross_filter("s", "R0 C0")
    sweep.settle(app, c, lambda x: x.visualCardData("total"))
    real = c._store_all_grains
    asked = []

    def stub(*args, **kwargs):
        if sys._getframe(2).f_code.co_name != "_pick_level_values" \
                and sys._getframe(1).f_code.co_name != "_pick_level_values":
            return real(*args, **kwargs)
        asked.append(kwargs.get("filter_context"))
        return dax_route.RouteRefusal("The axis rows could not be read.", "test", code)

    c._pick_rows_cache.clear()
    visual = c._active_page()["visuals"][0]
    with patch.object(c, "_store_all_grains", new=stub):
        for _ in range(5):
            c._refresh_report()
        assert len(asked) == 1, asked
        c._project["report"].setdefault("filters", []).append(
            {"table_id": c._active_model_table_id(), "column": "Region", "logic": "and",
             "clauses": [{"operator": "is_any_of", "values": ["R0"]}]})
        for _ in range(5):
            c._refresh_report()
        assert len(asked) == 3, asked  # a changed filter: all rows, then the filtered rows, each once
    assert visual["title"] == "s"
    c._project["report"]["filters"] = []  # the report is shared: leave no filter, pick or kept refusal behind
    c._cross_filters.clear()
    c._pick_rows_cache.clear()


@pytest.mark.parametrize("size", SIZES)
def test_a_page_that_takes_only_the_second_field_is_offered(built, size):
    app, c = _setup(built, size, "column", 2)
    detail = _detail_page(c, "City", True)
    _step(c, "drillExpandAll")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    targets = c.drillThroughTargets("s", "R0 C0")
    assert [t["id"] for t in targets] == [detail], c.statusMessage
    assert c.drillThrough("s", "R0 C0", detail), c.statusMessage
    assert _card(app, c) == sum(1 for r in ROWS if r[0] == "R0" and r[1] == "C0")
