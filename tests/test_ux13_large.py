"""UX13.2: large tables after a click, and the last refusals.

One table of 5,000 rows, loaded in memory and as a large table (tools/store_sweep.py). Expected values are plain Python over
the same rows. PNGs go to UX13_2_PNG_DIR."""

from __future__ import annotations

import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import store_sweep as sweep  # noqa: E402

PNG_DIR = Path(os.environ.get("UX13_2_PNG_DIR") or Path(tempfile.gettempdir()) / "ux13_2_png")
DATA = sweep.rows()
COL = {name: i for i, name in enumerate(sweep.HEADERS)}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    app, memory, store = sweep.build_controllers(tmp_path_factory.mktemp("ux13_2"), DATA)
    yield app, memory, store
    store._close_project_store()


def totals(key, value="Amount", keep=lambda row: True):
    out: dict = defaultdict(float)
    for row in DATA:
        if keep(row):
            out[key(row)] += float(row[COL[value]] or 0)
    return dict(out)


def series(c):
    return {point["label"]: point["value"] for point in c.visualSeries("v")}


# OI-219: a measure drilled into a member is filtered to that member
@pytest.mark.parametrize("vtype", ["column", "line", "stackedColumn"])
@pytest.mark.parametrize("value", [sweep.MEASURE, "Amount"])
def test_a_drilled_chart_is_filtered_to_the_drilled_member(pair, vtype, value):
    app, memory, store = pair
    want = totals(lambda r: r[COL["Product"]], keep=lambda r: r[COL["Region"]] == "East")
    for controller in (memory, store):
        sweep.reset(controller)
        sweep.add(controller, vtype, [("X-axis", "Region"), ("X-axis", "Product"), ("Y-axis", value)])
        sweep.settle(app, controller, series)
        controller.setDrillMode(True)
        sweep.settle(app, controller, lambda c: c.toggle_cross_filter("v", "East") if not drilled(c) else None)
        assert sweep.settle(app, controller, series) == pytest.approx(want), controller.statusMessage


def drilled(c):
    return c.visualDrillState("v")["level"] == 1
