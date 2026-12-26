"""UX20.B2 OI-303: card, table and chart frames keep four sides on a scaled page (three page scales), real app."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402
from test_ux18_charts import _sides_missing  # noqa: E402
from test_ux20_b2_side_blank import app  # noqa: E402,F401

PREFIXES = ("chartCard_", "tableCard_", "cardVisual_")


def _nodes(session):
    return list(hunt.walk_tree(session.driver.snapshot(json=True)["tree"]))


def test_frames_have_four_sides_at_three_page_scales(app) -> None:
    session, out = app
    session.new_clean_page([])
    d = session.driver
    done: set[str] = set()
    for type_id, field, well in (("column", "Category", "X_axis"), ("table", "Category", "Fields"),
                                 ("card", "Value1", "Fields"), ("slicer", "Region", "Fields")):  # the last one is selected
        d.click("name=visualTab_build")
        d.wait("idle")
        d.click(f"name=visualTypeButton_{type_id}")
        d.wait("idle")
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")
        if type_id != "slicer":  # an empty spot of the page: nothing is selected, so the next tile adds a new visual
            card = next(n["objectName"] for n in _nodes(session) if (n.get("objectName") or "").startswith(PREFIXES)
                        and n.get("visible", True) and n["objectName"] not in done)
            done.add(card)
            d.click(f"name={card}", modifiers=["shift"])
            d.wait("idle")
    missing = {}
    for step in range(3):
        shot = out / f"ux20_b2_oi303_{step}.png"
        d.shot(shot)
        frames = {n["objectName"]: n["geometry"] for n in _nodes(session)
                  if (n.get("objectName") or "").startswith(PREFIXES) and n.get("visible", True)}
        assert len(frames) >= 3, list(frames)
        for name, rect in frames.items():
            lost = _sides_missing(shot, rect)
            if lost:
                missing[(step, name, tuple(rect))] = lost
        d.click("name=zoomOutButton")
        d.wait("idle")
    assert not missing, missing
