"""UX18.3 chart rows. Expected values are plain Python on the rows below."""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import test_ux14_charts as charts  # noqa: E402

# OI-380: South has a blank first value (A) and B = 5, so no treemap tile is drawn for it
TREE = [("North", 10, 1), ("South", "", 5), ("West", 7, 4), ("West", 1, "")]


@pytest.mark.parametrize("vtype", ["treemap", "funnel", "waterfall", "ribbon"])
def test_export_keeps_a_category_with_a_blank_first_value(tmp_path, vtype) -> None:
    controller = charts._from_csv(tmp_path, "Region,A,B", TREE, "gaps")
    charts._add(controller, vtype, "v", 40, 40, 600, 420, ("X-axis", "Region"), ("Y-axis", "A"), ("Y-axis", "B"))
    target = tmp_path / "out.csv"
    assert controller.export_visual_data_path("v", target), controller.statusMessage
    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    got = {r[0]: r[1:] for r in rows[1:]}
    want = {}
    for region in ("North", "South", "West"):
        found = [[r[i] for r in TREE if r[0] == region and r[i] != ""] for i in (1, 2)]
        want[region] = [str(sum(v)) if v else "" for v in found]
    assert got == want, rows
