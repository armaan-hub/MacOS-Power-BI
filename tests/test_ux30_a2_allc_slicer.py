"""UX30.A2 OI-755: ALL(c) drops the slicer pick on c, so c = 5 answers, on an import-typed column. 9 = 1 + 8."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import store_sweep as sweep  # noqa: E402
from ux28_b4_large_pair import pair  # noqa: E402


def test_all_of_the_picked_column_still_answers():
    app, small, large = pair('q,c\n1,5\n2,"1,000"\n4,1000\n8,5\n')
    for c in (small, large):
        sweep.reset(c)
        tables = c._project.get("data_model", {}).get("tables")
        table = tables[0]["name"] if tables else "sales"
        assert c.create_measure("m", f"CALCULATE(SUM('{table}'[q]), ALL('{table}'[c]), '{table}'[c] = 5)"), c.statusMessage
        sweep.add(c, "slicer", [("Fields", "c")], title="s")
        sweep.add(c, "card", [("Fields", "__dax_measure__:m")], title="k")
        labels = [str(i["label"]) for i in sweep.settle(app, c, lambda c: c.slicerItems("s", ""))]
        pick = next(label for label in labels if label.replace(",", "") == "1000")
        c.selectVisual("")
        c.toggle_cross_filter("s", pick)
        value = sweep.settle(app, c, lambda c: c.visualCardData("k")).get("value")
        assert str(value) in ("9", "9.0"), (value, c.statusMessage)
