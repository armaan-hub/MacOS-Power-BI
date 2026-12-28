"""UX27.B5 OI-190: a visual's Count / Distinct count does not take a space-like text as blank.

The in-memory import already holds a plain-space cell as ""; that cell is left uncounted on both engines.
"""
import json
from pathlib import Path

import pytest

from test_ux19_a3_large import drawn, pair, sweep

PBI = json.loads((Path(__file__).with_name("ux27_b5_pbi_fixtures.json")).read_text())["OI-190"]["answer"]
NOTES = ["Paid", "\u00a0", "\u3000", "", " "]
BLOCKS = 200


def built(tmp_path_factory, notes):
    rows = [[f"R{i % 3}", notes[i % len(notes)], str(i % 5), "1"] for i in range(BLOCKS * len(notes))]
    return pair(tmp_path_factory, ["Region", "Note", "Amount", "Qty"], rows)


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return built(tmp_path_factory, NOTES[:4])


@pytest.fixture(scope="module")
def spaced(tmp_path_factory):
    return built(tmp_path_factory, NOTES)


def values(both, vtype, how):
    if vtype == "matrix":
        wells, well = [("Rows", "Qty"), ("Values", "Note")], "Values"
    else:
        wells = [("X-axis", "Qty"), ("Y-axis", "Note")] if vtype == "column" else [("Value", "Note")]
        well = wells[-1][0]
    out = drawn(both, lambda c: sweep.add(c, vtype, wells, agg={(well, "Note"): how}), sweep.getter(vtype))
    if vtype == "matrix":
        return [int(r["rows"][0]["values"][-1].replace(",", "")) for r in out]
    return [int((r[0] if isinstance(r, list) else r)["value"]) for r in out]


@pytest.mark.parametrize("vtype", ["column", "gauge", "matrix"])
def test_count_counts_no_break_and_ideographic_spaces(both, vtype):
    expected = (PBI["COUNTA"] - 1) * BLOCKS  # COUNTA 4 without the plain space cell
    assert values(both, vtype, "Count") == [expected, expected]


def test_distinct_count_counts_them(both):
    # a visual leaves the empty text out: Paid, U+00A0, U+3000
    assert values(both, "matrix", "Distinct count") == [3, 3]


def test_a_plain_space_cell_is_counted_alike_by_both_tables(spaced):
    # the in-memory import holds it as "", so neither counts it (Power BI does: not fixed, see the report)
    assert values(spaced, "column", "Count") == [(PBI["COUNTA"] - 1) * BLOCKS] * 2
