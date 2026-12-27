"""UX23.A2 OI-540: a Between range is the two bounds the user set, so it follows any later filter change.
Expected values: plain Python on 3,000 rows, i = 0..2999: N = i % 1500, Region = R{i%3}, Amount = 1."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import pair, sweep

ROWS = [[f"R{i % 3}", str(i % 1500), "1", "1"] for i in range(3000)]


def _count(region=None):
    return sum(1 for r in ROWS if (region is None or r[0] == region) and 0 <= int(r[1]) <= 299)


@pytest.fixture(scope="module")
def wide(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "N", "Amount", "Qty"], ROWS, convert=[("N", "whole_number")])


def _card(app, c, title="k"):
    found = sweep.settle(app, c, lambda x: x.visualCardData(title))
    return float(str(found["value"]).replace(",", ""))


def _filtered_range(app, c):
    """A card and a Between slicer on N, range 0 to 299 set under the page filter Region = R0."""
    sweep.reset(c)
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    c.selectVisual("b")
    c.set_visual_property("slicerStyle", "Between")
    assert c.addPageFilter(c._active_model_table_id(), "Region", "R0"), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "299"), c.statusMessage
    assert _card(app, c) == _count("R0")  # 200


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_range_follows_a_removed_page_filter(wide, size):
    app, c = wide[0], wide[size]
    _filtered_range(app, c)
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c) == _count(), c.statusMessage  # 600


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_reopened_range_follows_a_removed_page_filter(wide, tmp_path, size):
    app, c = wide[0], wide[size]
    _filtered_range(app, c)
    out = tmp_path / "r.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    assert _card(app, c) == _count("R0"), c.statusMessage  # 200
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c) == _count(), c.statusMessage  # 600


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_a_bookmarked_range_follows_a_removed_page_filter(wide, size):
    app, c = wide[0], wide[size]
    _filtered_range(app, c)
    made = c.addBookmark()
    assert c.set_slicer_range("b", "", "")
    assert c.applyBookmark(made), c.statusMessage
    assert _card(app, c) == _count("R0")  # 200
    assert c.removePageFilter(0), c.statusMessage
    assert _card(app, c) == _count(), c.statusMessage  # 600


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
def test_drill_through_carries_the_bounds_not_the_old_list(wide, size):
    """The source's page filter is gone before the drill: the carried range gives every value 0..299 of the clicked region."""
    app, c = wide[0], wide[size]
    sweep.reset(c)
    sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")], title="r")
    c.add_page()
    target = c._active_page_id
    sweep.add(c, "card", [("Fields", "Amount")], title="k")
    c.setActivePage(0)
    c.setActivePage(1)  # the drill-through well takes no selected visual
    assert c.addDrillThroughField("Region"), c.statusMessage
    c.setActivePage(0)
    sweep.add(c, "slicer", [("Fields", "N")], title="b")
    c.selectVisual("b")
    c.set_visual_property("slicerStyle", "Between")
    assert c.addPageFilter(c._active_model_table_id(), "N", "0"), c.statusMessage  # only N = 0 is listed
    sweep.settle(app, c, lambda x: x.visualSeries("b"))
    assert c.set_slicer_range("b", "0", "299"), c.statusMessage
    assert c.removePageFilter(0), c.statusMessage
    sweep.settle(app, c, lambda x: x.visualSeries("r"))
    assert c.drillThrough("r", "R0", target), c.statusMessage
    assert _card(app, c) == _count("R0"), c.statusMessage  # 200


def test_a_project_written_by_the_old_code_opens_with_the_same_rows(tmp_path):
    """tests/fixtures/ux23_a2_old.npa was written by fix37 code (90 synthetic rows, N = i % 15, Region = i % 3): page 1 a range
    0 to 5 under the page filter R0, page 2 a range 3 to 4 and a bookmark of it."""
    import shutil
    from pathlib import Path

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from analytics_studio.controller import StudioController

    for name in ("ux23_a2_old.npa", "ux23_a2_old.csv"):
        shutil.copy(Path(__file__).resolve().parent / "fixtures" / name, tmp_path / name)
    app = QApplication.instance() or QApplication(["ux23 a2"])
    c = StudioController(app, QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert c.open_project_path(tmp_path / "ux23_a2_old.npa"), c.statusMessage
    rows = [(i % 3, i % 15) for i in range(90)]
    assert _card(app, c) == sum(1 for r, n in rows if r == 0 and n <= 5)  # 12
    c.setActivePage(1)
    assert _card(app, c) == sum(1 for _r, n in rows if 3 <= n <= 4)  # 12
    assert c.set_slicer_range("b", "", "")
    made = c.bookmarks[0]["id"]
    assert c.applyBookmark(made), c.statusMessage
    assert _card(app, c) == sum(1 for _r, n in rows if 3 <= n <= 4)  # 12
