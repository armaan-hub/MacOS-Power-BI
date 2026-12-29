"""UX30.A1 OI-782: a pick of a number slicer is its number: a pick kept as another spelling still ticks its item, a
click on that item takes it off, and a bookmark that holds it applies it, small and large."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair, settle  # noqa: E402


def test_pick_saved_as_another_spelling_is_the_same_item():
    app, small, large = pair("V,Qty\n2.5,1\n2.50,1\n3,1\nabc,1\n")
    for c in (small, large):
        assert c.setColumnType("V", "decimal_number"), c.statusMessage
        settle(app, c)
        sweep.reset(c)
        sweep.add(c, "slicer", [("Fields", "V")], title="s")

        def items():
            found = sweep.settle(app, c, lambda c: c.slicerItems("s", ""))
            return [(i["label"], i["selected"]) for i in found if i["label"] in ("2.5", "2.50", "3")]

        assert items() == [("2.5", False), ("3", False)]
        c._cross_filters["s"] = ["2.50"]  # what a project or bookmark saved by the old code holds
        c._cross_filter_sources["s"] = c._cross_filter_source_of("s")
        assert items() == [("2.5", True), ("3", False)]
        assert c.addBookmark()
        sweep.settle(app, c, lambda c: c.slicerItems("s", ""))
        c.slicer_select_all("s")
        assert items() == [("2.5", False), ("3", False)]
        assert c.applyBookmark(c.bookmarks[0]["id"]), c.statusMessage
        assert items() == [("2.5", True), ("3", False)]
        c.selectVisual("")
        c.toggle_cross_filter("s", "2.5")
        assert items() == [("2.5", False), ("3", False)] and "s" not in c._cross_filters
