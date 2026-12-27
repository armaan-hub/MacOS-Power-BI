"""UX23.A4: OI-546 (a slicer that is not synced keeps its pick across pages).

Expected values: plain Python on the synthetic rows. OI-546: the 900 rows of the A2 table, k = (i // 3) % 10."""
from __future__ import annotations

import pytest

from test_ux19_a3_large import sweep
from test_ux23_a2_table import _build, _card, _count, _drill, _marked, _style, numbers  # noqa: F401

SIZES = [1, 2]
IDS = ["memory", "large"]

# ---- OI-546 ---------------------------------------------------------------------------------------------------------------
STYLES = {"list": "Vertical list", "dropdown": "Dropdown", "tile": "Tile"}


def _picked(app, c, style, single=False):
    """Page 1: chart, card "sc" and slicer "s" with 8 picked; page 2 is the other page."""

    def source():
        sweep.add(c, "slicer", [("Fields", "N")], title="s")
        _style(c, "s", STYLES[style])
        if single:
            c.set_visual_property("slicerSelection", "Single select")

    target = _build(app, c, source, lambda: None)
    c.toggle_cross_filter("s", "8")
    assert _card(app, c, "sc") == _count(lambda k: k == 8)  # 90
    return target


def _away_and_back(c):
    c.setActivePage(1)
    c.setActivePage(0)


def _shows(app, c, picks):
    want = _count(lambda k: str(k) in picks) if picks else _count()
    assert _card(app, c, "sc") == want, c._cross_filters
    _marked(app, c, "s", picks)


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("style", STYLES)
def test_a_pick_survives_a_page_change(numbers, style, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, style)
    _away_and_back(c)
    _shows(app, c, ["8"])
    _away_and_back(c)
    _shows(app, c, ["8"])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_cleared_pick_stays_cleared(numbers, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list")
    _away_and_back(c)
    _shows(app, c, ["8"])
    c.toggle_cross_filter("s", "8")
    _away_and_back(c)
    _shows(app, c, [])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_single_select_slicer_keeps_one_value(numbers, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list", single=True)
    c.toggle_cross_filter("s", "3")
    _away_and_back(c)
    _shows(app, c, ["3"])


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_leaving_a_drill_through_by_its_tab_keeps_the_source_pick(numbers, size):
    app, c = numbers[0], numbers[size]
    target = _picked(app, c, "list")
    _drill(app, c, target)
    c.setActivePage(0)
    _shows(app, c, ["8"])
    _drill(app, c, target)
    assert c.drillThroughBack(), c.statusMessage
    _shows(app, c, ["8"])
    c.toggle_cross_filter("s", "8")
    _away_and_back(c)
    _shows(app, c, [])  # Back must not leave a stored copy that brings the cleared pick back


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_a_report_saved_from_another_page_keeps_the_pick(numbers, tmp_path, size):
    app, c = numbers[0], numbers[size]
    _picked(app, c, "list")
    c.setActivePage(1)
    out = tmp_path / "r.npa"
    assert c._save_to(out), c.statusMessage
    assert c.open_project_path(out), c.statusMessage
    c.setActivePage(0)
    _shows(app, c, ["8"])
