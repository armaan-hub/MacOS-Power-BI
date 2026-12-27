"""UX24.B1 OI-529: an unreadable hierarchy is asked once, and a page that takes a second axis field is offered."""
from __future__ import annotations

import sys

import pytest

from test_ux22_a1_pick_family import _detail_page
from test_ux24_b1_drill_pick import ROWS, SIZES, _card, _setup, _step, built, sweep  # noqa: F401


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
