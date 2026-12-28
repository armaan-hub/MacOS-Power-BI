"""UX26.A3 OI-602: a pick refused by a time-out is asked again when the user clicks; a refresh does not ask again.

Expected values: plain Python on the 900 rows of test_ux24_b1_drill_pick."""
from __future__ import annotations

import sys
from unittest.mock import patch

from analytics_studio.store import dax_route
from test_ux24_b1_drill_pick import ROWS, _card, _setup, _step, built, sweep  # noqa: F401


def test_a_click_asks_a_refused_pick_again(built):
    app, c = _setup(built, "large", "column", 2)
    _step(c, "drillExpandAll")
    sweep.settle(app, c, lambda x: x.visualSeries("s"))
    c._pick_rows_cache.clear()
    real = c._store_all_grains
    asked = []

    def stub(*args, **kwargs):
        if sys._getframe(1).f_code.co_name != "_pick_level_values":
            return real(*args, **kwargs)
        asked.append(1)
        return dax_route.RouteRefusal("The calculation took too long.", "test", dax_route.CODE_BUSY)

    with patch.object(c, "_store_all_grains", new=stub):
        c.toggle_cross_filter("s", "R0 C0")
        assert c.statusMessage.endswith("The calculation took too long.") and not c._cross_filters, c.statusMessage
        before = len(asked)
        for _ in range(3):
            c._refresh_report()
        assert len(asked) == before, asked  # a refresh never asks a kept refusal again
    c.toggle_cross_filter("s", "R0 C0")  # the same data and filters, and the query now answers
    assert _card(app, c) == sum(1 for r in ROWS if r[0] == "R0" and r[1] == "C0"), c.statusMessage
    assert c.statusMessage == "", c.statusMessage  # the old refusal is not left in the status bar
    c._cross_filters.clear()
    c._pick_rows_cache.clear()
    with patch.object(c, "_store_all_grains", new=stub):
        c.toggle_cross_filter("s", "R0 C0")
    c._set_status("Unrelated message.")
    c.toggle_cross_filter("s", "R0 C0")  # drops the kept refusal
    assert c.statusMessage == "Unrelated message.", c.statusMessage
    c._cross_filters.clear()
    c._pick_rows_cache.clear()
