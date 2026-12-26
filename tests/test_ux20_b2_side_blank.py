"""UX20.B2 OI-411: the blank category of bar, stacked bar and 100 % stacked bar has the side label "(Blank)", in the
real app (offscreen), light and dark. Expected labels are plain Python on the synthetic rows below."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402

CATEGORIES = ["Accessories", "Bikes", ""]
ROWS = [{"Category": CATEGORIES[n % 3], "Region": ("North", "South")[n % 2], "Value1": f"{(n % 3) * 900 + 5000 + n}.25"}
        for n in range(24)]
SHOTS = Path(os.environ.get("UX20B2_SHOTS") or tempfile.mkdtemp(prefix="ux20b2_"))


@pytest.fixture(scope="module", params=["light", "dark"])
def app(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux20b2_{request.param}")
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


def _visual(session, type_id: str, *wells: tuple[str, str]) -> None:
    session.new_clean_page([])
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in wells:
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")


def _readout(session) -> dict:
    return next(n["chart_readout"] for n in hunt.walk_tree(session.driver.snapshot(json=True)["tree"])
                if n.get("chart_readout"))


@pytest.mark.parametrize("legend", [False, True])
@pytest.mark.parametrize("type_id", ["bar", "stackedBar", "bar100"])
def test_blank_side_label(app, type_id: str, legend: bool) -> None:
    session, out = app
    wells = [("Category", "X_axis"), ("Value1", "Y_axis")] + ([("Region", "Legend")] if legend else [])
    _visual(session, type_id, *wells)
    session.driver.shot(out / f"ux20_b2_oi411_{type_id}{'_legend' if legend else ''}.png")
    labels = _readout(session).get("axis_labels") or []
    assert sorted(labels) == sorted(c or "(Blank)" for c in CATEGORIES), labels
