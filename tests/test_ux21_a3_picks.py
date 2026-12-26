"""UX21.A3 OI-472 (hidden synced pick in a page tooltip) and OI-473 (a (Blank) pick of a text column)."""
from __future__ import annotations

from test_ux19_a3_large import pair, sweep
from test_ux8_tooltip_pages import _build_report, _card, _controller, _sales, _text

HIDDEN = "hidden product"


def test_the_hidden_synced_pick_goes_into_a_page_tooltip(tmp_path):
    controller = _controller(tmp_path)
    _build_report(controller)
    pages = controller._project["report"]["pages"]
    source_id = pages[0]["id"]
    pages[0]["visuals"][:] = [v for v in pages[0]["visuals"] if v["title"] != "product slicer"]
    controller.add_page()
    controller.add_visual("slicer", HIDDEN, 20, 20, 200, 200)
    controller.add_field_to_well("Fields", "Product")
    assert controller.setSlicerSync(HIDDEN, source_id, True)
    controller.toggle_cross_filter(HIDDEN, "A")
    controller.setActivePage(0)
    content = controller.tooltipPageContent("by region", "North")
    want = _sales(lambda r: r[0] == "North" and r[1] == "A")  # plain Python: 10 with the pick, 17 without
    assert content["ok"] and _card(content, "tip total") == _text(want), content

