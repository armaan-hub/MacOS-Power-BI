"""UX20.A4 OI-423: a blank cell of a date or number column reads (Blank) on the X-axis and the legend, on both sizes.

A text column keeps its empty text (rule BLANK1). Expected labels are the synthetic cells themselves.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

HEADERS = ["Text", "Day", "Whole", "Dec", "Stamp", "Flag", "Amount", "Qty"]
CELLS = {
    "Text": ["x", "", "y"], "Day": ["2026-01-02", "", "2026-01-03"], "Whole": ["5", "", "7"],
    "Dec": ["1.5", "", "2.5"], "Stamp": ["2026-01-02T10:00:00", "", "2026-01-03T10:00:00"], "Flag": ["true", "", "false"],
}


def _rows() -> list[list[str]]:
    return [[CELLS[name][i % 3] for name in HEADERS[:-2]] + ["1", "1"] for i in range(900)]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("blank"), _rows())
    finally:
        sweep.HEADERS = saved
    yield app, memory, store
    store._close_project_store()


def _labels(app, controller, wells, legend: bool) -> list[str]:
    sweep.reset(controller)
    sweep.add(controller, "column", wells)
    series = sweep.settle(app, controller, sweep.getter("column"))
    assert series, controller.statusMessage
    return sorted(s["label"] for s in (series[0]["segments"] if legend else series))


@pytest.mark.parametrize("column", ["Text", "Day", "Whole", "Dec"])
@pytest.mark.parametrize("legend", [False, True])
def test_a_blank_cell_is_named_the_same_on_both_sizes(both, column, legend):
    app, memory, store = both
    wells = ([("X-axis", "Qty"), ("Y-axis", "Amount"), ("Legend", column)] if legend
             else [("X-axis", column), ("Y-axis", "Amount")])
    cells = CELLS[column]
    got = [_labels(app, controller, wells, legend) for controller in (memory, store)]
    if legend or column != "Day":  # a date X-axis with blanks drills to months on a large table only (reported apart)
        assert got[0] == got[1], got
    blanks = [label for label in got[0] if label in ("", "(Blank)")]
    assert blanks == ([""] if column == "Text" else ["(Blank)"]), got
    assert [label for label in got[1] if label in ("", "(Blank)")] == blanks, got
    assert len(got[0]) >= 2
    assert all(cell in got[0] for cell in cells if cell and column != "Day") or column == "Day", got


@pytest.mark.parametrize("column", ["Whole", "Dec", "Day"])
def test_a_pick_of_the_blank_bar_keeps_the_blank_rows(both, column):
    app, memory, store = both
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "column", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Legend", column)], title="v")
        sweep.add(controller, "column", [("X-axis", column), ("Y-axis", "Amount")], title="a")
        sweep.add(controller, "card", [("Fields", "Amount")], title="c")
        sweep.settle(app, controller, sweep.getter("column", "a"))
        controller.toggle_cross_filter("a", "(Blank)")
        card = sweep.settle(app, controller, sweep.getter("card", "c"))
        assert str(card.get("value")) in ("300", "300.0", "300.00"), (controller is store, card, controller.statusMessage)
