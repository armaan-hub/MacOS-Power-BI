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


def test_a_blank_pick_of_a_text_column_keeps_its_rows(tmp_path_factory):
    """A stacked chart of two values names empty text (Blank). Plain Python: 900 rows of Amount 1; Kind is empty on 300,
    Region R0 holds 300, both 100."""
    rows = [[f"R{i % 3}", ["A", "B", ""][(i // 3) % 3], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Kind", "Amount", "Qty"], rows)
    app = both[0]
    for name, c in zip(("memory", "large"), both[1:]):
        sweep.reset(c)
        sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
        c.add_page()
        detail = c._active_page_id
        sweep.add(c, "column", [("X-axis", "Kind"), ("Y-axis", "Amount")], title="k")
        c.setActivePage(0)
        c.setActivePage(1)
        assert c.addDrillThroughField("Region"), c.statusMessage
        c.setActivePage(0)
        sweep.add(c, "stackedColumn", [("X-axis", "Kind"), ("Y-axis", "Amount"), ("Y-axis", "Qty")], title="s")
        labels = [p["label"] for p in sweep.settle(app, c, lambda x: x.visualSeries("s"))]
        assert "(Blank)" in labels, (name, labels)
        c.toggle_cross_filter("s", "(Blank)")
        source = sweep.settle(app, c, lambda x: x.visualSeries("r"))
        assert {p["label"]: p["value"] for p in source} == {"R0": 100, "R1": 100, "R2": 100}, (name, source)
        assert c.drillThrough("r", "R0", detail), c.statusMessage
        target = sweep.settle(app, c, lambda x: x.visualSeries("k"))
        assert [p["value"] for p in target] == [100], (name, target, c._drill_through["carried"])


def test_a_literal_blank_cell_keeps_the_pick_to_itself(tmp_path_factory):
    """`Kind` holds the cell (Blank), B and empty cells, 300 each: (Blank) picks its own 100 rows of each region."""
    rows = [[f"R{i % 3}", ["(Blank)", "B", ""][(i // 3) % 3], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Kind", "Amount", "Qty"], rows)
    app = both[0]
    want = {f"R{n}": sum(1 for r in rows if r[0] == f"R{n}" and r[1] == "(Blank)") for n in range(3)}  # 100 each
    for name, c in zip(("memory", "large"), both[1:]):
        for kind, wells in (("slicer", [("Fields", "Kind")]), ("column", [("X-axis", "Kind"), ("Y-axis", "Amount")])):
            sweep.reset(c)
            sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
            sweep.add(c, kind, wells, title="s")
            c.add_page()  # for the pick carried by drill-through (Keep all filters)
            detail = c._active_page_id
            sweep.add(c, "column", [("X-axis", "Kind"), ("Y-axis", "Amount")], title="k")
            c.setActivePage(0)
            c.setActivePage([p["id"] for p in c._project["report"]["pages"]].index(detail))
            assert c.addDrillThroughField("Region"), c.statusMessage
            c.setActivePage(0)
            c.toggle_cross_filter("s", "(Blank)")
            source = sweep.settle(app, c, lambda x: x.visualSeries("r"))
            assert {p["label"]: p["value"] for p in source} == want, (name, kind, source)
            assert c.drillThrough("r", "R0", detail), c.statusMessage
            target = sweep.settle(app, c, lambda x: x.visualSeries("k"))
            assert [p["value"] for p in target] == [100], (name, kind, target)
        sweep.reset(c)  # the pick of a data point, in its page tooltip
        sweep.add(c, "column", [("X-axis", "Kind"), ("Y-axis", "Amount")], title="s")
        c.add_page()
        c.rename_page(c._active_page_id, "Tip")
        sweep.add(c, "card", [("Fields", "Amount")], title="tip total")
        c.setPageTooltip(True)
        c.setActivePage(0)
        c.selectVisual("s")
        c.set_visual_property("tooltip_type", "Report page")
        c.set_visual_property("tooltip_page", "Tip")
        c.selectVisual("")
        content = sweep.settle(app, c, lambda x: x.tooltipPageContent("s", "(Blank)"))
        want_tip = sum(1 for r in rows if r[1] == "(Blank)")  # 300
        assert content["ok"] and float(_card(content, "tip total").replace(",", "")) == want_tip, (name, content)
