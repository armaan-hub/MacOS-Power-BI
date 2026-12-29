"""UX30.A1 OI-780: a large table draws an untyped column without one value on Legend and Small multiples as a small
table does: one blank member."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]

import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair  # noqa: E402


def test_all_blank_untyped_column_on_legend_and_small_multiples():
    app, small, large = pair("G,Q,E\nx,1,\ny,2,\nx,3,\ny,4,\n")
    for well, read in (("Legend", lambda c: c.visualSeries("v")), ("Small multiples", lambda c: c.visualPanels("v"))):
        got = []
        for c in (small, large):
            sweep.reset(c)
            sweep.add(c, "column", [("X-axis", "G"), ("Y-axis", "Q"), (well, "E")])
            got.append((sweep.settle(app, c, read), c._active_page()["visuals"][0]["fields"].get(well)))
        assert got[0][1] == ["E"] or got[0][1], got[0]
        assert got[1] == got[0], (well, large.statusMessage)
