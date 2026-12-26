"""UX20.B2 OI-280: small multiples. Low bar panels: mark numbers never stand on each other and no value labels pile up;
above 12 categories and in scatter panels no numbers, the card says to hover, and the
hover shows the category. Real app (offscreen), light and dark."""

from __future__ import annotations

import csv
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402

NOTE = "Hover a mark to read its category"
NAMES = [f"Cat-{n:02d}" for n in range(16)]
ROWS = [{"Few": NAMES[n % 4], "Twelve": NAMES[n % 12], "Many": NAMES[n % 16], "Region": ("N", "S", "E", "W")[(n // 16) % 4],
         "Value1": f"{100 + n}.5", "Value2": str(50 + (n * 7) % 90)} for n in range(192)]
SHOTS = Path(__import__("os").environ.get("UX20B2_SHOTS") or tempfile.mkdtemp(prefix="ux20b2_"))


@pytest.fixture(scope="module", params=["light", "dark"])
def app(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux20b2k_{request.param}")
    with (data / "charts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ROWS[0]))
        writer.writeheader()
        writer.writerows(ROWS)
    out = SHOTS / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("charts.csv")
    yield session, out
    session.stop_session()
    session.close_refs()


def _visual(session, out, name: str, type_id: str, *wells: tuple[str, str]) -> list[dict]:
    session.new_clean_page([])
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in wells:
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")
    d.shot(out / f"ux20_b2_oi280_{name}.png")
    return list(hunt.walk_tree(d.snapshot(json=True)["tree"]))


def _marks(nodes) -> list[dict]:
    return [n for n in nodes if (n.get("objectName") or "").startswith("smallMultipleMark_") and n.get("visible", True)]


def _key(nodes) -> str:
    return next((str(n.get("text")) for n in nodes if n.get("objectName") == "smallMultiplesKey" and n.get("visible", True)), "")


@pytest.mark.parametrize("type_id", ["bar", "stackedBar"])
def test_low_bar_panel_numbers_do_not_overlap(app, type_id: str) -> None:
    session, out = app
    nodes = _visual(session, out, f"low_{type_id}", type_id, ("Twelve", "X_axis"), ("Value1", "Y_axis"),
                    ("Region", "Small_multiples"))
    marks = _marks(nodes)
    assert marks, "no numbered panel"
    for i, a in enumerate(marks):
        for b in marks[i + 1:]:
            ax, ay, aw, ah = a["geometry"]
            bx, by, bw, bh = b["geometry"]
            # the digits are 7 px high inside a taller text box
            assert not (ax < bx + bw and bx < ax + aw and abs((ay + ah / 2) - (by + bh / 2)) < 7), (a, b)


@pytest.mark.parametrize("type_id", ["column", "scatter"])
def test_many_categories_and_scatter_read_on_hover(app, type_id: str) -> None:
    session, out = app
    wells = ([("Many", "X_axis"), ("Value1", "Y_axis")] if type_id == "column"
             else [("Value1", "X_axis"), ("Value2", "Y_axis"), ("Many", "Details")])
    nodes = _visual(session, out, f"hover_{type_id}", type_id, ("Region", "Small_multiples"), *wells)
    assert not _marks(nodes)
    assert _key(nodes) == NOTE, _key(nodes)
    if type_id == "column":
        card = next(n for n in nodes if (n.get("objectName") or "").startswith("chartCard_") and n.get("visible", True))
        panel = next(n for n in nodes if (n.get("objectName") or "").startswith("smallMultiplePanel_"))
        x, y, w, h = panel["geometry"]
        cx, cy, cw, ch = card["geometry"]
        def categories_shown() -> list[str]:  # the bar rectangles of the snapshot also name the categories
            return re.findall(r"Cat-\d+", re.sub(r"bar\[Cat-\d+\]", "", session.driver.snapshot()["text"]))

        before = categories_shown()
        session.driver.hover(f"name={card['objectName']}", offset=(x + w // 2 - cx, y + h * 2 // 3 - cy))
        session.driver.wait("idle")
        assert len(categories_shown()) > len(before), "no category shown on hover"
