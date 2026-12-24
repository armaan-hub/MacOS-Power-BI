"""UX15.2: large tables. Expected values: the in-memory path on the same rows AND plain Python on those rows."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import store_sweep as sweep  # noqa: E402

SHOTS = Path(__file__).resolve().parents[2] / "ux15_shots" / "ux15_2_png"


def pair(tmp_path_factory, headers, rows):
    saved = sweep.HEADERS
    sweep.HEADERS = headers
    try:
        return sweep.build_controllers(tmp_path_factory.mktemp("ux15"), rows)
    finally:
        sweep.HEADERS = saved


def drawn(both, setup, read):
    """(in memory, large) for the same visual."""
    app, memory, store = both
    out = []
    for controller in (memory, store):
        sweep.reset(controller)
        setup(controller)
        out.append(sweep.settle(app, controller, read))
    return out


# ---- OI-180: a text Size on a large table with 30,000 different Size texts --------------------------------------
@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Tag")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Id"), ("Size", "Tag")]),
    ("map", [("Latitude", "Qty"), ("Longitude", "Qty"), ("Location", "Region"), ("Size", "Tag")]),
])
def test_text_size_with_30000_different_texts_is_left_out_as_in_memory(tmp_path_factory, vtype, wells):
    rows = [[f"R{i % 40}", f"I{i % 150}", str(i % 7), "1", f"tag-{i:05d}"] for i in range(30_000)]
    both = pair(tmp_path_factory, ["Region", "Id", "Amount", "Qty", "Tag"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert store, both[2].visualErrorMessage("v")
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    key = 1 if wells[2][1] == "Id" else 0
    want: dict[str, float] = {}
    for row in rows:
        want[row[key]] = want.get(row[key], 0.0) + float(row[2])
    assert len(store) == len(want)
    if vtype == "scatter":
        assert not any("size" in p for p in store)


@pytest.mark.parametrize("vtype,wells", [
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Region"), ("Size", "Tag")]),
    ("scatter", [("X-axis", "Qty"), ("Y-axis", "Amount"), ("Details", "Id"), ("Size", "Tag")]),
    ("map", [("Latitude", "Qty"), ("Longitude", "Qty"), ("Location", "Region"), ("Size", "Tag")]),
])
def test_numeric_text_size_with_30000_different_texts_sums_as_in_memory(tmp_path_factory, vtype, wells):
    rows = [[f"R{i % 40}", f"I{i % 150}", str(i % 7), "1", f"{i}.25"] for i in range(30_000)]
    both = pair(tmp_path_factory, ["Region", "Id", "Amount", "Qty", "Tag"], rows)
    memory, store = drawn(both, lambda c: sweep.add(c, vtype, wells), sweep.getter(vtype))
    assert store, both[2].visualErrorMessage("v")
    assert not sweep.first_difference(memory, store), (sweep.first_difference(memory, store), both[2].statusMessage)
    key = 1 if wells[2][1] == "Id" else 0
    want: dict[str, float] = {}
    for row in rows:
        want[row[key]] = want.get(row[key], 0.0) + float(row[4])
    assert sorted(p["size"] for p in store) == pytest.approx(sorted(want.values()))


# ---- OI-262: Top N on a date/time and on a time column ---------------------------------------------------------
STAMPS = ["2026-01-10T00:00:00", "2026-01-10T23:59:59", "", "2026-01-09T10:30:00", "2026-01-09T10:30:00", "2026-01-08T08:00:00"]
CLOCKS = ["00:00:00", "23:59:59", "", "10:30:00", "12:00:00", "08:00:00"]


def _top_n_rows():
    # amounts chosen so that two cells tie (25) and one cell is blank; a cell with no amount is not ranked
    rows = []
    for i in range(240):
        k = i % 6
        rows.append([STAMPS[k], CLOCKS[k], f"C{i % 5}", ["30", "25", "25", "10", "", "5"][k], "1"])
    return rows


@pytest.mark.parametrize("column,cells", [("When", 0), ("Clock", 1)])
@pytest.mark.parametrize("direction,count", [("top", 2), ("top", 3), ("bottom", 2)])
def test_top_n_on_a_date_time_and_a_time_column(tmp_path_factory, column, cells, direction, count):
    rows = _top_n_rows()
    both = pair(tmp_path_factory, ["When", "Clock", "Region", "Amount", "Qty"], rows)
    memory, store = drawn(both, lambda c: (sweep.add(c, "column", [("X-axis", "Region"), ("Y-axis", "Amount")]),
                                           c.addVisualTopNFilter("v", c._active_model_table_id(), column, direction,
                                                                 count, "Amount")),
                          sweep.series())
    totals: dict[str, float] = {}
    for row in rows:
        label = row[cells].strip() or "Unknown"
        if row[3]:
            totals[label] = totals.get(label, 0.0) + float(row[3])
    sign = -1 if direction == "top" else 1
    chosen = sorted(totals, key=lambda name: (sign * totals[name], name.casefold(), name))[:count]
    want: dict[str, float] = {}
    for row in rows:
        if (row[cells].strip() or "Unknown") in chosen and row[3]:
            want[row[2]] = want.get(row[2], 0.0) + float(row[3])
    assert store, both[2].statusMessage
    assert memory == store, (both[2].statusMessage, both[2].visualErrorMessage("v"))
    assert sorted((p["label"], p["value"]) for p in store) == sorted(want.items())
