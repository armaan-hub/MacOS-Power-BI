"""UX25.A4 OI-583: a saved Between range on a large field with more than 2,000 values, after reopening the project."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from analytics_studio.controller import StudioController
from test_ux19_a3_large import pair, sweep

VALUES = 2500


@pytest.mark.parametrize("kind", ["number", "date"])
@pytest.mark.parametrize("values", [100, VALUES])
def test_the_saved_bounds_are_shown_after_reopening(tmp_path_factory, values, kind):
    def text(k):
        return str(k) if kind == "number" else (date(2015, 1, 1) + timedelta(days=k - 1)).isoformat()
    rows = [[f"R{i % 3}", text(i % values + 1), "1", "1"] for i in range(5000)]
    app, _memory, c = pair(tmp_path_factory, ["Region", "Num", "Qty", "Amount"], rows, convert=[("Num", "whole_number" if kind == "number" else "date")])
    assert c._store_tables_loaded()
    sweep.add(c, "slicer", [("Fields", "Num")], title="s")
    c.selectVisual("s")
    c.set_visual_property("slicerStyle", "Between")
    sweep.settle(app, c, lambda x: x.slicerSettings("s"))
    assert c.set_slicer_range("s", text(10), text(40)), c.statusMessage
    path = tmp_path_factory.mktemp("save") / "s.npa"
    assert c._save_to(path), c.statusMessage
    c._close_project_store()
    again = StudioController()
    again._effective_app_data_dir = lambda: str(path.parent)  # type: ignore[method-assign]
    assert again.open_project_path(path), again.statusMessage
    for _ in range(3):
        found = sweep.settle(app, again, lambda x: x.slicerSettings("s"))
    def number(k):
        return float(k) if kind == "number" else float(date.fromisoformat(text(k)).toordinal())

    assert (found["lowText"], found["highText"], found["lowValue"], found["highValue"]) == (text(10), text(40), number(10), number(40)), found
    assert (found["boundLow"], found["boundHigh"]) == (number(1), number(values)), found
    message = sweep.settle(app, again, lambda x: (x.slicerItems("s", ""), x.visualErrorMessage("s")))[1]
    assert message == "", message  # filled boxes: no "too many groups" line above them
    again._close_project_store()
