"""UX17.5: a fixed slice of both UX17 hunts, re-run by the chapter gate on every change (the real app, offscreen).

Data: tests/ux17_hunt_data.py, written into a temp dir (seeds 1717 / 1718, fewer rows than the hunts). The inputs are therefore
NOT the hunts' inputs and there is no saved Power BI answer for this BASE: every expected value is the hunt tool's plain-Python
invariant or plain Python on the rows below (two text rules are the measured answers of tests/pq_ux18_answers.json: a missing
end delimiter keeps the rest, a missing start delimiter gives empty text). Nothing is compared with an earlier answer of the app.

A case fails on any status other than the one written for it, so FINDING, CRASH and NOT-DRIVEN (nothing was checked) all fail.
"""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as charts  # noqa: E402
import pq_ribbon_hunt as pq  # noqa: E402
import ux17_hunt_data as data  # noqa: E402

PQ_ROWS = data.pq_rows()
IN = {name: i for i, name in enumerate(data.PQ_HEADERS) if name != "Amount"}


def _text(name: str) -> list[str]:
    return ["" if r[IN[name]] is None else str(r[IN[name]]) for r in PQ_ROWS]


def _col(res: dict, name: str) -> list:
    i = res["columns_after"].index(name)
    return [row[i]["v"] for row in res["rows_after_cells"]]


def _new_col(res: dict) -> list:
    new = [h for h in res["columns_after"] if h not in data.PQ_HEADERS and h not in ("Amount_1", "Column14")]
    assert len(new) == 1, res["columns_after"]
    return _col(res, new[0])


def _before_e(value: str) -> str:
    return value.split("e", 1)[0]


def _between_a(value: str) -> str:
    return value.split("a", 1)[1].split("a", 1)[0] if "a" in value else ""


def _check_month(res):
    assert [int(v) for v in _col(res, "Date")] == [int(v[5:7]) for v in _text("Date")]


def _check_decimal(res):
    assert [float(v) for v in _col(res, "Qty")] == [float(v) for v in _text("Qty")]
    assert res["types_after"][res["columns_after"].index("Qty")] != "Whole Number"


def _check_split(res):
    cols = [h for h in res["columns_after"] if h.startswith("Product.")]
    assert len(cols) >= 2, res["columns_after"]
    parts = zip(*(_col(res, name) for name in cols))
    # nothing is lost whichever split the dialog defaults to: the pieces joined give the value back
    assert [";".join(v for v in row if v is not None) for row in parts] == _text("Product")


def _check_distinct(res):
    assert [v or "" for v in _col(res, "Region")] == list(dict.fromkeys(_text("Region")))


def _check_group(res):
    keys = _col(res, "Region")
    assert sorted(k or "" for k in keys) == sorted(set(_text("Region"))), keys


def _check_unpivot(res):
    attribute, value = _col(res, "Attribute"), _col(res, "Value")
    assert [float(v) for a, v in zip(attribute, value) if a == "Qty"] == [float(v) for v in _text("Qty")]


def _check_fill(res):
    raw = [r[5] for r in PQ_ROWS]  # the second Amount, shown as Amount_1
    assert None in raw
    want, last = [], None
    for value in raw:
        last = last if value is None else value
        want.append(last)
    got = _col(res, "Amount_1")
    assert [None if v in (None, "") else int(v) for v in got] == want, got


def _after_e(value: str) -> str:
    return value.split("e", 1)[1] if "e" in value else ""


# the split dialog opens on the first column unless a column is kept selected
pq.RECIPES.setdefault("C31", {"cols": ["Product"]})
pq.RECIPES["R097"] = {"cols": ["Amount_1"]}  # Region's blanks are empty text, which Fill Down leaves alone
pq.RECIPES["R216-after"] = {"cols": ["Region"], "fields": {"splitColumnDelimiterEdit": "e"}}

PQ_CASES = [  # (id, place, command, expected status, extra check)  -- one per family, then every line of a row FIXED in UX17
    ("R047", "Home", "Remove Rows > Remove Top Rows", "PASS", None),
    ("C06", "column right-click", "Remove Duplicates", "DRIVEN-UNCHECKED", _check_distinct),
    ("R146", "Transform", "Uppercase", "PASS", None),
    ("R114", "Transform", "Scientific > Absolute Value", "PASS", None),
    ("R074", "Transform", "Date > Month", "DRIVEN-UNCHECKED", _check_month),
    ("R011", "Home", "Data Type: Any > Decimal Number", "DRIVEN-UNCHECKED", _check_decimal),
    ("C31", "column right-click", "Split Column > By Delimiter...", "DRIVEN-UNCHECKED", _check_split),
    ("R002", "Home", "Append Queries", "PASS", None),
    ("R022", "Home", "Group By", "DRIVEN-UNCHECKED", _check_group),
    ("C36", "column right-click", "Unpivot Other Columns", "DRIVEN-UNCHECKED", _check_unpivot),
    ("R097", "Transform", "Fill Down", "DRIVEN-UNCHECKED", _check_fill),
    ("R048", "Home", "Replace Values", "PASS", None),
    ("R149", "Add Column", "Custom Column", "PASS", None),
    ("C04", "column right-click", "Duplicate Column", "DRIVEN-UNCHECKED",
     lambda res: _equal(_new_col(res), _text("Region"))),
    ("R233", "View", "Formula Bar", "PASS", None),
    # OI-329 (the source column is kept: the tool's untouched-column invariant) and the new column's values
    ("R216", "Add Column", "Text Before/After Delimiter", "DRIVEN-UNCHECKED",
     lambda res: _equal(_new_col(res), [_before_e(v) for v in _text("Region")])),
    ("R216-after", "Add Column", "Text Before/After Delimiter", "DRIVEN-UNCHECKED",
     lambda res: _equal(_new_col(res), [_after_e(v) for v in _text("Region")])),
    ("R217", "Add Column", "Text Between Delimiters", "DRIVEN-UNCHECKED",
     lambda res: _equal(_new_col(res), [_between_a(v) for v in _text("Notes")])),
    # OI-331 (the new names keep their spaces: the tool's promote rule)
    ("R059", "Home", "Use First Row as Headers", "PASS", lambda res: _has(res["columns_after"], " east")),
]


def _has(names: list, name: str) -> None:
    assert name in names, names


def _equal(got: list, want: list) -> None:
    assert [v or "" for v in got] == want


@pytest.fixture(scope="module")
def pq_app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ux17_slice_pq")
    data.write_csv(folder / "pq_messy.csv", data.PQ_HEADERS, PQ_ROWS)
    app = pq.Hunt(folder, "csv", folder / "out", "light", no_m=True)
    (folder / "out" / "png").mkdir(parents=True)
    app.start()
    yield app, folder / "out" / "png"
    app.stop()


@pytest.mark.parametrize("case", PQ_CASES, ids=[c[0] for c in PQ_CASES])
def test_power_query_slice(pq_app, case, monkeypatch) -> None:
    app, shots = pq_app
    line_id, place, command, status, check = case
    if line_id == "R216-after":  # the tool types into line edits only: the test picks the dialog's second side
        finish = app.finish_dialog

        def pick_after(*args, **kwargs):
            app.d.key("Down", on="name=powerQueryStep_option_combo")
            return finish(*args, **kwargs)

        monkeypatch.setattr(app, "finish_dialog", pick_after)
    res = app.run_line({"id": line_id, "place": place, "command": command}, shots)
    pq.honest_status(res)
    assert res["status"] == status, f"{line_id} {res['status']}: {res.get('reason')}"
    if check:
        check(res)


def test_power_query_edit_settings_then_insert_step(pq_app) -> None:
    """OI-332: Edit Settings, then Insert Step After in the SAME app session (it used to abort the app). One test, so that
    pytest-xdist cannot put the two on different workers."""
    app, shots = pq_app
    for line_id, command, status in (("S01", "Edit Settings…", "DRIVEN-UNCHECKED"),  # the tool reads nothing here
                                     ("S05", "Insert Step After", "PASS")):          # this line catches the crash
        res = app.run_line({"id": line_id, "place": "step right-click", "command": command}, shots)
        pq.honest_status(res)
        assert res["status"] == status, f"{line_id} {res['status']}: {res.get('reason')}"


# ----------------------------------------------------------------------------------------------------------- charts

H1, H2, H4 = "H1 negative values (Value2)", "H2 blank categories and blank values", "H4 500 categories"
# (id, type, option or shape, the tool's status, a part of its reason) -- every cell of a row FIXED in UX17 and one per option
# group. Two statuses are not PASS by design, and each such case still fails on FINDING or CRASH of anything else:
#   OI-341 / OI-396: labels wider than their columns are shortened, so O033 and O123 pass;
#   OI-346: the tool cannot read the percent labels of a pie or donut; the legend check below is what the case is for;
#   OI-343: the Data labels / Legend switches that changed nothing are gone ("NOT-OFFERED").
CHART_CASES = [
    ("O007", "bar", "small multiples", "PASS", ""),                        # OI-340
    ("O157", "scatter", "small multiples", "FINDING", "0 values drawn"),   # OI-340, see _check_panels
    ("O033", "stackedColumn", "data labels", "PASS", "compared 7 data labels"),  # OI-396 (was NO VALUE SHOWN)
    ("O123", "ribbon", "data labels", "PASS", "compared 7 data labels"),         # OI-396 (was NO VALUE SHOWN)
    ("O163", "pie", "data labels", "NO VALUE SHOWN", ""),
    ("O173", "donut", "data labels", "NO VALUE SHOWN", ""),
    ("S081", "pie", H1, "PASS", ""),                                       # OI-346
    ("S086", "donut", H1, "PASS", ""),                                     # OI-346
    ("S096", "map", H1, "PASS", ""),                                       # OI-339
    ("O252", "slicer", "legend", "NOT-OFFERED", "no Legend format card"),                       # OI-343
    ("O253", "slicer", "data labels", "NOT-OFFERED", "no Data labels toggle"),
    ("O262", "table", "legend", "NOT-OFFERED", "no Legend format card"),
    ("O263", "table", "data labels", "NOT-OFFERED", "no Data labels toggle"),
    ("O272", "matrix", "legend", "NOT-OFFERED", "no Legend format card"),
    ("O273", "matrix", "data labels", "NOT-OFFERED", "no Data labels toggle"),
    ("O003", "bar", "data labels", "PASS", "compared 7 data labels"),     # labels drawn and their numbers compared
    ("O004", "bar", "title", "PASS", "title updated"),
    ("sort", "column", "sort", "PASS", ""),
    ("topn", "bar", "Top N", "PASS", ""),
    ("drill", "line", "drill", "PASS", ""),
    ("xfilter", "column", "cross-filter click", "PASS", ""),
    ("export", "lineClusteredColumn", "export data", "PASS", ""),
    ("blanks", "table", H2, "PASS", ""),
    ("many", "bar", H4, "PASS", ""),  # last: it needs another file, so another app session
]
BLANK_ROW_CASES = [("O269", "table"), ("O279", "matrix")]  # OI-342: the hunt tool cannot click a row, so the test does
DARK_CASES = [("O033", "stackedColumn", "data labels"), ("O163", "pie", "data labels"), ("O007", "bar", "small multiples"),
              ("S096", "map", H1)]


def _cell(cell_id: str, type_id: str, option: str) -> dict:
    shape = option.split(" ")[0] if option[:1] == "H" else None
    return {"id": cell_id, "part": "S" if shape else "O", "type": type_id, "option_or_shape": option, "shape": shape}


@pytest.fixture(scope="module")
def chart_data(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ux17_slice_charts")
    return folder, data.write_chart_data(folder)


@pytest.fixture(scope="module")
def chart_app(chart_data, tmp_path_factory):
    session = charts.ChartHunt(chart_data[0], tmp_path_factory.mktemp("ux17_slice_light"), "light")
    yield session, chart_data[1]
    session.stop_session()
    session.close_refs()


@pytest.fixture(scope="module")
def dark_app(chart_data, tmp_path_factory):
    session = charts.ChartHunt(chart_data[0], tmp_path_factory.mktemp("ux17_slice_dark"), "dark", shots_only=True)
    yield session
    session.stop_session()
    session.close_refs()


def _nodes(session):
    return list(charts.walk_tree(session.driver.snapshot(json=True)["tree"]))


@pytest.mark.parametrize("cell_id,type_id", BLANK_ROW_CASES, ids=[c[0] for c in BLANK_ROW_CASES])
def test_chart_slice_blank_row_click(chart_app, cell_id: str, type_id: str) -> None:
    session, rows = chart_app
    if session.driver is None or session.csv_name != "charts.csv":
        session.start_session("charts.csv")
    clicks: list[str] = []
    session.new_clean_page(clicks)
    cell = _cell(cell_id, type_id, "cross-filter click")
    ok, missing, _ = session.build_visual(cell, session.get_ref("charts.csv"), clicks)
    assert ok, missing
    d = session.driver
    d.click("name=ribbonCommand_insert.newVisual")
    d.wait("idle")
    d.click("name=visualTypeButton_card")
    d.wait("idle")
    d.drag("name=reportFieldName_Value1", "name=visualFieldDrop_Fields")
    d.wait("idle")
    source = next(c for c in charts.find_visual_cards(d.snapshot(json=True)["tree"])
                  if c["objectName"].startswith(("tableCard_", "matrixCard_")))
    shown = charts.table_texts(source)["rows"]
    index = next(i for i, r in enumerate(shown) if r and charts.normalize_cat(r[0]) == "")
    row = next(n for n in _nodes(session) if (n.get("objectName") or "").startswith("tableRow_")
               and n["objectName"].endswith(f"_{index}") and n.get("visible", True))
    d.click(f"name={row['objectName']}", offset=(30, row["geometry"][3] // 2))
    d.wait("idle")
    card = next(c for c in charts.find_visual_cards(d.snapshot(json=True)["tree"]) if c["objectName"].startswith("cardVisual_"))
    texts = [str(n.get("text", "")) for n in charts.walk_tree([card])]
    [value] = [t for t in texts if charts.parse_display_number(t)]  # the card's one number
    want = sum(float(r["Value1"]) for r in rows["charts.csv"] if r["Category"] == "" and r["Value1"])
    ok, detail, _ = charts.compare_number(value, want)
    assert ok, detail


def _check_panels(session) -> None:
    """OI-340: every drawn panel keeps a plot with a height and at least one point (the tool judges a scatter by category labels,
    which a scatter does not have, so its own verdict here says nothing)."""
    plots = [n for n in _nodes(session) if (n.get("objectName") or "").startswith("chartCanvas_") and "::" in n["objectName"]
             and n.get("visible", True)]
    assert plots
    assert min(n["geometry"][3] for n in plots) >= 20, [n["geometry"] for n in plots]
    points = [n.get("marks") for n in _nodes(session) if (n.get("chart_readout") or {}).get("chart_type") == "scatter"
              and n.get("marks") is not None and n["geometry"][3] < 180]  # the panels, not the card around them
    assert len(points) == len(plots) and all(points), points


@pytest.mark.parametrize("case", CHART_CASES, ids=[c[0] for c in CHART_CASES])
def test_chart_slice(chart_app, case) -> None:
    session, _rows = chart_app
    cell_id, type_id, option, status, why = case
    res = session.run_cell(_cell(cell_id, type_id, option))
    assert res["status"] == status and why in res["reason"], f"{cell_id} {res['status']}: {res['reason']}"
    if cell_id == "O157":
        _check_panels(session)
    if type_id in {"pie", "donut"}:  # OI-346: the blank category (the data has blank ones) is named in the legend
        readout = next(n["chart_readout"] for n in _nodes(session) if n.get("chart_readout"))
        names = [str(e.get("text", "")) for e in readout.get("legend_entries") or []]
        assert "(Blank)" in names and "" not in names, names


@pytest.mark.parametrize("case", DARK_CASES, ids=[f"{c[0]}-dark" for c in DARK_CASES])
def test_chart_slice_dark(dark_app, case) -> None:
    res = dark_app.run_cell(_cell(*case))
    assert res["status"] == "PASS", f"{case[0]} {res['status']}: {res['reason']}"
    assert res["pixel_checks"]["not_empty"] and not res["pixel_checks"]["low_contrast_count"], res["pixel_checks"]


def test_blank_categories_are_in_the_data(chart_data) -> None:
    """The legend and blank-row cases mean nothing without blank categories and negative values in the rows."""
    values = defaultdict(int)
    for row in chart_data[1]["charts.csv"]:
        values["blank"] += row["Category"] == ""
        values["negative"] += row["Value2"].startswith("-")
    assert values["blank"] > 0 and values["negative"] > 0
