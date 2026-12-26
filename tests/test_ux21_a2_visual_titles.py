"""UX21.A2 OI-466: no way of making a visual gives a page two equal titles (Visual interactions finds visuals by title).

The text box names are the ones qml/Main.qml passes: "Text Box <visuals on the page + 1>"."""
from __future__ import annotations

from test_ux7_drill_through import _build_report, _controller


def _titles(controller):
    return [str(v.get("title")) for v in controller._project["report"]["pages"][controller.activePageIndex]["visuals"]]


def _unique(controller, step):
    titles = _titles(controller)
    assert len(titles) == len(set(titles)), (step, titles)


def test_every_way_of_making_a_visual_keeps_titles_apart(tmp_path):
    controller = _controller(tmp_path)
    _build_report(controller)
    source_page = controller._project["report"]["pages"][0]["id"]
    detail_page = controller._project["report"]["pages"][1]["id"]
    for _ in range(2):
        controller.add_visual("text_box", f"Text Box {len(controller.activeVisualObjects) + 1}", 100, 100, 200, 80)
    visuals = controller._project["report"]["pages"][controller.activePageIndex]["visuals"]
    controller.remove_visual(visuals[-2]["id"])  # the next "count + 1" name is then the one still there
    controller.add_visual("text_box", f"Text Box {len(controller.activeVisualObjects) + 1}", 100, 100, 200, 80)
    _unique(controller, "text box after a delete")
    for _ in range(2):
        controller.add_blank_visual("column")
    _unique(controller, "new visual")
    controller.selectVisual("by region")
    controller.copy_selected_visual()
    controller.paste_visual()
    controller.paste_visual()
    _unique(controller, "paste")
    controller._record_report_step()  # the app records a step on a timer
    controller.set_visual_type(_titles(controller)[-1], "line")
    _unique(controller, "change type")
    controller._record_report_step()
    assert controller.undo() and controller.redo()
    _unique(controller, "undo and redo")
    controller.selectVisual("by region")
    controller.set_visual_property("title", "product slicer")
    _unique(controller, "rename to a title in use")
    assert controller.setSlicerSync("product slicer", detail_page, True)
    assert controller.setSlicerVisibleOn("product slicer", detail_page, True)
    controller.setActivePage(1)
    _unique(controller, "copy to another page")
    controller.duplicate_page(source_page)
    _unique(controller, "duplicate page")


def test_a_second_visual_given_a_title_in_use_gets_its_own(tmp_path):
    controller = _controller(tmp_path)
    for _ in range(2):
        controller.add_visual("text_box", "Text Box 1", 20, 20, 300, 200)
    _unique(controller, "add_visual")
    assert _titles(controller)[0] == "Text Box 1"
