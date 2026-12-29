"""UX28.A4 OI-740: an all-blank Legend and no value field: the export of a small table holds the rows per category."""
from collections import Counter

import pytest

from test_ux19_a3_large import pair, sweep

REGIONS = [f"R{i % 3}" for i in range(899)] + ["R0"]


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return pair(tmp_path_factory, ["Region", "E", "Amount", "Qty"], [[r, "", "1", "2"] for r in REGIONS])


@pytest.mark.parametrize("size", [1, 2], ids=["memory", "large"])
@pytest.mark.parametrize("kind", ["column", "bar", "line", "area", "funnel", "waterfall"])
def test_blank_legend_without_value_exports_counts(both, tmp_path, kind, size):
    controller = both[size]
    sweep.reset(controller)
    sweep.add(controller, kind, [("X-axis", "Region"), ("Legend", "E")])
    sweep.settle(both[0], controller, lambda c: c.visualSeries("v"))
    out = tmp_path / "v.csv"
    assert controller.export_visual_data_path("v", str(out))
    rows = out.read_text(encoding="utf-8-sig").splitlines()[1:]
    assert sorted(rows) == sorted(f"{name},{count}" for name, count in Counter(REGIONS).items())
