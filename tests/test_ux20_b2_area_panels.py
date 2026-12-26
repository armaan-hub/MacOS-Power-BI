"""UX20.B2 OI-433: stacked and 100 % stacked area in Small multiples with Data labels on draw a label in every panel,
4.5:1 or more on its plate. Real app (offscreen), light and dark."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402
from test_ux20_b2_label_ink import _ratio  # noqa: E402
from test_ux20_b2_side_blank import _visual, app  # noqa: E402,F401


@pytest.mark.parametrize("type_id", ["area100", "stackedArea"])
def test_every_area_panel_draws_a_label(app, type_id: str) -> None:
    session, out = app
    _visual(session, type_id, ("Category", "X_axis"), ("Value1", "Y_axis"), ("Region", "Small_multiples"))
    d = session.driver
    d.click("name=visualTab_format")
    d.wait("idle")
    if "visualPropertyToggle_show_data_labels" not in d.snapshot()["text"]:
        d.click("name=formatSubTab_Visual")
        d.wait("idle")
    if "visualPropertyToggle_show_data_labels checked" not in d.snapshot()["text"]:
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")
    d.shot(out / f"ux20_b2_oi433_{type_id}.png")
    panels = [n["chart_readout"] for n in hunt.walk_tree(d.snapshot(json=True)["tree"])
              if n.get("chart_readout") and not str(n.get("objectName") or "").startswith("chartCard_")]
    assert len(panels) == 2, len(panels)  # Region has two values
    for readout in panels:
        assert readout.get("value_labels"), "a panel has no label"
        for plate in readout["label_plates"]:
            assert _ratio(plate["ink"], plate["plate"]) >= 4.5, plate
