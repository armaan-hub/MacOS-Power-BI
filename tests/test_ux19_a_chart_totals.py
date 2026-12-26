"""UX19.A4 (owed by UX18.5): one cell per chart type that shows a total, on rows the test writes itself (fixed seeds).

The chart hunt tool compares what the real app shows with plain Python on the CSV and with a DAX query of the same model.
charts.csv: blank categories and blank values. neg.csv: the same rows with Value2 drawn again, mostly negative, for card,
gauge, table and matrix. A cell that compared nothing does not count.
Known (OI-300, NEEDS-PBI-CHECK): a gauge with a negative value draws an empty arc; its number must still be right.
"""

from __future__ import annotations

import os
import random
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402
import ux17_hunt_data as data  # noqa: E402

H1, H2 = "H1 negative values (Value2)", "H2 blank categories and blank values"
CASES = [(f"{type_id}-{option.split()[0]}", type_id, option)
         for option, types in ((H2, ("card", "gauge", "kpi", "table", "matrix", "waterfall", "donut")),
                               (H1, ("card", "gauge", "table", "matrix")))
         for type_id in types]


@pytest.fixture(scope="module")
def chart_app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ux19_a4_charts")
    rows = data.write_chart_data(folder)["charts.csv"]
    rnd = random.Random(1904)
    at = data.CHART_COLS.index("Value2")
    negative = [[row[c] for c in data.CHART_COLS] for row in rows]
    for row in negative:
        row[at] = f"{rnd.uniform(-500, 250):.2f}"
    assert sum(float(row[at]) for row in negative) < 0
    data.write_csv(folder / "neg.csv", data.CHART_COLS, negative)
    session = hunt.ChartHunt(folder, tmp_path_factory.mktemp("ux19_a4_out"), "light")
    yield session
    session.stop_session()
    session.close_refs()


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_the_shown_total_equals_python_and_the_dax_query(chart_app, case) -> None:
    cell_id, type_id, option = case
    shape = option.split()[0]
    res = chart_app.run_cell({"id": cell_id, "part": "S", "type": type_id, "option_or_shape": option, "shape": shape})
    print(cell_id, res["status"], res["reason"], res["csv"], chart_app.compared, chart_app.eq_py, chart_app.eq_dax,
          res["references"].get("py_total"), res["references"].get("dax_total"))
    assert res["csv"] == ("neg.csv" if shape == "H1" else "charts.csv")
    # OI-300 (NEEDS-PBI-CHECK, not measured): the negative gauge may pass or give exactly the "empty visual" finding.
    empty_gauge = cell_id == "gauge-H1" and res["status"] == "FINDING" and res["reason"].startswith("empty visual:")
    assert res["status"] == "PASS" or empty_gauge, f"{res['status']}: {res['reason']} {res['differences'][:4]}"
    assert not res["differences"], res["differences"][:4]
    assert chart_app.compared and chart_app.eq_py == chart_app.compared, (chart_app.compared, chart_app.eq_py)
    assert res["references"]["dax_total"] == pytest.approx(res["references"]["py_total"], abs=1e-6)
