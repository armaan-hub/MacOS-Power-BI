"""UX21.A2 OI-138 (drill-through part): Keep all filters carries the pick of a hidden synced slicer of the source page."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep
from test_ux7_drill_through import ROWS, _build_report, _card_total, _controller, _sales, _text

HIDDEN = "hidden product"


def _add_hidden_slicer(controller) -> None:
    """A third page holds a Product slicer synced to page 1 only, which has no copy of it: there it filters while hidden."""
    pages = controller._project["report"]["pages"]
    source_id = pages[0]["id"]
    controller.add_page()
    controller.add_visual("slicer", HIDDEN, 20, 20, 200, 200)
    controller.add_field_to_well("Fields", "Product")
    assert controller.setSlicerSync(HIDDEN, source_id, True)
    controller.toggle_cross_filter(HIDDEN, "A")
    controller.setActivePage(0)


@pytest.mark.parametrize("keep", [True, False], ids=["keep_all", "keep_off"])
def test_the_hidden_synced_pick_goes_with_a_drill_through(tmp_path, keep):
    controller = _controller(tmp_path)
    detail_id = _build_report(controller)
    visuals = controller._project["report"]["pages"][0]["visuals"]
    visuals[:] = [v for v in visuals if v["title"] != "product slicer"]  # no copy of the slicer on the source page
    if not keep:
        controller.setActivePage(1)
        controller.setDrillThroughKeepAll(False)
        controller.setActivePage(0)
    _add_hidden_slicer(controller)
    assert controller.drillThrough("by region", "North", detail_id)
    want = _sales(lambda r: r[0] == "North" and (not keep or r[1] == "A"))  # plain Python: 10 with the pick, 17 without
    assert _card_total(controller) == _text(want), controller.activeDrillThroughFilters


def test_the_same_on_a_large_table(tmp_path_factory):
    """plain Python: 900 rows of Amount 1; Region R0 and Kind A hold 150 of them, R0 alone 300."""
    rows = [[f"R{i % 3}", "AB"[i % 2], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Kind", "Amount", "Qty"], rows)
    app = both[0]
    for name, controller in zip(("memory", "large"), both[1:]):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        source_id = controller._active_page_id
        controller.add_page()
        detail_id = controller._active_page_id
        sweep.add(controller, "column", [("X-axis", "Kind"), ("Y-axis", "Amount")], title="k")
        controller.setActivePage(0)
        controller.setActivePage(1)
        assert controller.addDrillThroughField("Region"), controller.statusMessage
        controller.add_page()
        sweep.add(controller, "slicer", [("Fields", "Kind")], title="s")
        assert controller.setSlicerSync("s", source_id, True)
        controller.toggle_cross_filter("s", "A")
        controller.setActivePage(0)
        sweep.settle(app, controller, lambda c: c.visualSeries("r"))
        assert controller.drillThrough("r", "R0", detail_id), controller.statusMessage
        series = sweep.settle(app, controller, lambda c: c.visualSeries("k"))
        assert {p["label"]: p["value"] for p in series} == {"A": 150}, (name, series, controller.statusMessage)
