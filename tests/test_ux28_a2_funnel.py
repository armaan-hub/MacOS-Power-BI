"""UX28.A2 OI-510: in the real app, the white line between two funnel bands stops where the tier text crosses it."""
import csv

import pytest
from PySide6.QtGui import QColor, QImage

from test_ux20_b2_side_blank import _visual
import chart_option_hunt as hunt  # tools/ is on the path through the module above
from test_ux21_b4_chart_text import _data_labels

NAMES = ("Accessories and more", "Bikes", "Clothing Outdoor")


@pytest.mark.parametrize("palette", ["light", "dark"])
def test_band_line_does_not_run_through_the_tier_text(tmp_path, palette: str) -> None:
    with (tmp_path / "eq.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Category", "Two", "V"])
        writer.writerows([name, "pq"[k // 3], 100000 * m] for name, m in zip(NAMES, (3, 2, 1)) for k in range(6))
    session = hunt.ChartHunt(tmp_path, tmp_path, palette, shots_only=True)
    session.start_session("eq.csv")
    try:
        _visual(session, "funnel", ("Category", "X_axis"), ("V", "Y_axis"), ("Two", "Legend"))
        _data_labels(session)
        session.driver.shot(tmp_path / "funnel.png")
        box = next(n["geometry"] for n in hunt.walk_tree(session.driver.snapshot(json=True)["tree"])
                   if str(n.get("objectName") or "").startswith("chartCard_") and n.get("chart_readout"))
    finally:
        session.stop_session()
        session.close_refs()
    image = QImage(str(tmp_path / "funnel.png"))
    left, top, width, height = (int(v) for v in box)
    colours = {}
    joined = 0  # pixel rows where the two band colours meet with no white between them
    for y in range(top, top + height):
        row = [colours.setdefault(image.pixel(x, y), QColor(image.pixel(x, y))) for x in range(left, left + width)]
        blue = [x for x, c in enumerate(row) if c.name() == "#0078d4"]
        green = [x for x, c in enumerate(row) if c.green() > c.red() > c.blue() and c.hsvSaturationF() > 0.5]
        if not blue or not green:
            continue
        edge = next((x for x in green if x > 4 and any(row[x - d].name() == "#0078d4" for d in (1, 2, 3))), None)
        if edge is not None and all(row[x].lightnessF() < 0.75 for x in range(edge - 3, edge)):
            joined += 1
    assert joined >= 18, joined  # three tiers, at least 6 rows of text each
