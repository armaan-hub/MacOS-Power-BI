"""UX24.B4 OI-564: a right click on the drill-through page itself says nothing that is false."""
from __future__ import annotations

from pathlib import Path

from test_ux7_drill_through import _build_report, _controller


def test_the_page_that_takes_the_field_is_not_said_to_be_missing(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)  # page 2 "Detail" is the only drill-through page, and it takes Region
    controller.setActivePage(1)
    controller.add_visual("column", "here by region", 460, 20, 300, 240)
    controller.add_field_to_well("X-axis", "Region")
    controller.add_field_to_well("Y-axis", "Sales")
    controller._set_status("")
    assert controller.drillThroughTargets("here by region", "North") == []
    assert controller.statusMessage == ""


def test_another_page_still_says_that_no_page_takes_the_field(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    _build_report(controller)
    controller._set_status("")
    assert controller.drillThroughTargets("product slicer", "A") == []  # Product is on no page's drill-through well
    assert controller.statusMessage == "No drill-through page takes Product."
