"""UX17.2: three chart rows in the real app (offscreen), fields dragged from the Fields pane.

F-ch-1 map Size is the true sum (negatives included); F-ch-2 Small multiples panels keep a visible plot at the default card
size; F-ch-3 / OI-396 a data label wider than its stacked
segment is never drawn whole (shortened, else left out). Expected values are plain Python on the rows below.
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402

CATEGORIES = [f"Cat{i:02d}" for i in range(8)]
PLACES = [("Australia", -25.0, 134.0), ("Japan", 36.0, 138.0), ("Brazil", -10.0, -52.0)]
ROWS: list[dict[str, str]] = []
for n in range(48):
    country, lat, lon = PLACES[n % 3]
    ROWS.append({
        "Category": CATEGORIES[n % 8],
        "SubCategory": f"Sub-{n % 24:02d}",
        "Flag": "Yes" if n % 2 else "No",
        "Country": country, "Lat": str(lat), "Lon": str(lon),
        "Value1": f"{123456789 + n}.25",  # long labels: wider than a column of eight
        "Value2": str(-700 - n if n % 4 == 0 else 100 + n),
    })


@pytest.fixture(scope="module", params=["light", "dark"])
def app(request, tmp_path_factory):
    data = tmp_path_factory.mktemp(f"ux17_{request.param}")
    with (data / "charts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ROWS[0]))
        writer.writeheader()
        writer.writerows(ROWS)
    out = Path(os.environ.get("UX17_SHOTS") or tempfile.mkdtemp(prefix="ux17_charts_")) / request.param
    out.mkdir(parents=True, exist_ok=True)
    session = hunt.ChartHunt(data, out, request.param, shots_only=True)
    session.start_session("charts.csv")
    yield session, out
    session.stop_session()
    session.close_refs()


def _build(session, type_id: str, option: str = "", shape: str | None = None, part: str = "O"):
    clicks: list[str] = []
    session.new_clean_page(clicks)
    cell = {"id": f"{type_id}_{option or shape}", "part": part, "type": type_id, "option_or_shape": option, "shape": shape}
    ok, missing, _ = session.build_visual(cell, session.get_ref("charts.csv"), clicks)
    assert ok, missing
    return clicks


def _labels_on(session) -> None:
    d = session.driver
    d.click("name=visualTab_format")
    d.wait("idle")
    if "visualPropertyToggle_show_data_labels" not in d.snapshot()["text"]:
        d.click("name=formatSubTab_Visual")
        d.wait("idle")
    if "visualPropertyToggle_show_data_labels checked" not in d.snapshot()["text"]:
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")


def _nodes(session):
    return list(hunt.walk_tree(session.driver.snapshot(json=True)["tree"]))


def test_map_size_is_the_true_sum(app) -> None:
    session, out = app
    clicks = _build(session, "map", shape="H1", part="S")
    session.driver.shot(out / "map.png")
    exported = session._try_export("map_size", clicks)
    assert exported, "no export"
    expected: dict[str, float] = defaultdict(float)
    for row in ROWS:
        expected[row["Country"]] += float(row["Value2"])
    assert any(float(v) < 0 for v in (r["Value2"] for r in ROWS))
    shown = {line[0]: float(line[exported[0].index(next(h for h in exported[0] if "Value2" in h or h == "Size"))])
             for line in exported[1:]}
    assert shown == pytest.approx(dict(expected))


@pytest.mark.parametrize("type_id", ["column", "line", "scatter"])
def test_small_multiple_panels_keep_a_plot(app, type_id: str) -> None:
    session, out = app
    _build(session, type_id, option="small multiples")
    session.driver.shot(out / f"small_{type_id}.png")
    nodes = _nodes(session)
    canvases = [n for n in nodes if (n.get("objectName") or "").startswith("chartCanvas_") and "::" in n["objectName"]
                and n.get("visible", True)]
    assert canvases
    assert min(n["geometry"][3] for n in canvases) >= 20, [n["geometry"] for n in canvases]
    more = next(str(n.get("text")) for n in nodes if n.get("objectName") == "smallMultiplesMore" and n.get("visible", True))
    assert len(canvases) + int(more.split()[0]) == len({r["SubCategory"] for r in ROWS})


@pytest.mark.parametrize("type_id", ["stackedColumn", "ribbon", "stackedBar"])
def test_label_wider_than_its_segment_is_not_drawn(app, type_id: str) -> None:
    session, out = app
    clicks: list[str] = []
    session.new_clean_page(clicks)
    d = session.driver
    d.click("name=visualTab_build")
    d.wait("idle")
    d.click(f"name=visualTypeButton_{type_id}")
    d.wait("idle")
    for field, well in (("Category", "X_axis"), ("Value1", "Y_axis")):
        d.drag(f"name=reportFieldName_{field}", f"name=visualFieldDrop_{well}")
        d.wait("idle")
    _labels_on(session)
    d.shot(out / f"labels_{type_id}.png")
    nodes = _nodes(session)
    readout = next(n["chart_readout"] for n in nodes if n.get("chart_readout"))
    labels = readout.get("value_labels") or []
    if type_id == "stackedBar":  # a horizontal bar can be long enough for the whole label: every drawn one is a whole sum
        sums: dict[str, float] = defaultdict(float)
        for row in ROWS:
            sums[row["Category"]] += float(row["Value1"])
        assert all(float(t.replace(",", "")) in [pytest.approx(v) for v in sums.values()] for t in labels), labels
    else:  # OI-396: the whole sum is wider than the column, so it is shortened to millions (was: no label)
        sums: dict[str, float] = defaultdict(float)
        for row in ROWS:
            sums[row["Category"]] += float(row["Value1"])
        assert labels and all(t.endswith("M") for t in labels), labels
        for text in labels:  # each is a category's sum in millions, to the decimals shown
            half = 500_000 / 10 ** len(text[:-1].partition(".")[2])
            assert any(abs(float(text[:-1]) * 1_000_000 - v) <= half + 1e-6 for v in sums.values()), (text, sorted(sums.values()))
