"""UX20.A4 OI-424: a large table draws a number or date/time column as a chart Legend, as the small table does.

Expected values: the in-memory path on the same rows AND plain Python sums of the synthetic rows.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import store_sweep as sweep  # noqa: E402

HEADERS = ["Region", "Whole", "Dec", "Stamp", "Day", "Amount", "Qty"]
WHOLE = ["5", "-3", "100", "", "7"]
DEC = ["1.5", "-0.25", "10", "", "2.00"]
STAMP = ["2026-01-02T00:00:00", "2026-01-01T23:59:59", "", "2026-01-10T10:30:00", "2025-12-31T00:00:00"]
DAY = ["2026-01-02", "2026-01-01", "", "2026-01-10", "2025-12-31"]
COLUMNS = {"Whole": WHOLE, "Dec": DEC, "Stamp": STAMP}


def _rows() -> list[list[str]]:
    return [[f"R{i % 3}", WHOLE[i % 5], DEC[i % 5], STAMP[i % 5], DAY[i % 5], str(i % 11 + 1), "1"] for i in range(1_000)]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    saved = sweep.HEADERS
    sweep.HEADERS = HEADERS
    try:
        app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("legend"), _rows())
    finally:
        sweep.HEADERS = saved
    yield app, memory, store
    store._close_project_store()


CHARTS = [("column", "Legend"), ("stackedColumn", "Legend"), ("line", "Legend"),
          ("lineClusteredColumn", "Column legend"), ("waterfall", "Breakdown")]


@pytest.mark.parametrize("column", list(COLUMNS))
@pytest.mark.parametrize("vtype,well", CHARTS)
def test_the_legend_draws_as_in_memory(both, vtype, well, column):
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Region"), ("Y-axis", "Amount"), (well, column)])
        out.append(sweep.settle(app, controller, sweep.getter(vtype)))
    want, got = out
    assert got, store.visualErrorMessage("v")
    assert not sweep.first_difference(want, got), (sweep.first_difference(want, got), store.statusMessage)
    if vtype == "column":  # plain Python: every (region, legend cell) sum is drawn once
        sums: dict[tuple[str, str], int] = {}
        for row in _rows():
            key = (row[0], row[HEADERS.index(column)])
            sums[key] = sums.get(key, 0) + int(row[5])
        drawn = sorted(s["value"] for group in got for s in group["segments"])
        assert drawn == sorted(sums.values())


@pytest.mark.parametrize("column", ["Whole", "Dec"])
def test_a_pie_details_number_column_draws_as_in_memory(both, column):
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, "pie", [("Legend", "Region"), ("Y-axis", "Amount"), ("Details", column)])
        out.append(sweep.settle(app, controller, sweep.getter("pie")))
    want, got = out
    assert got, store.visualErrorMessage("v")
    assert not sweep.first_difference(want, got), (sweep.first_difference(want, got), store.statusMessage)
