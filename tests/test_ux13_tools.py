"""UX13.1: what the sweep tools say about themselves is what they do (OI-212 b, OI-104, OI-115).

UX13.5: the sweep and timing tools (OI-214 change counting and load time, OI-130 the click spot of a mark)."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import chart_sweep  # noqa: E402
import large_timing  # noqa: E402
from daily import j_large  # noqa: E402


def test_store_sweep_doc_names_both_reasons_for_exit_1():
    import store_sweep

    doc = " ".join((store_sweep.__doc__ or "").split())
    source = inspect.getsource(store_sweep)
    # the code exits 1 on a CRASH and on a newly refused case ...
    assert 'return 1 if counts["CRASH"] or newly else 0' in source
    # ... and the docstring says both (it said "exit 1 only on a CRASH")
    assert "only on a CRASH" not in doc
    assert "EXPECTED_REFUSED" in doc and "NEWLY REFUSED" in doc


def test_a_row_that_rests_on_docs_is_unchecked_never_pass():
    """OI-104, OI-115: the app following a docs-only rule is UNCHECKED with the open question; breaking its own rule is a GAP."""
    import chart_sweep

    report = chart_sweep.Report()
    report.docs_check("order", True, "order A, B, C", "a text axis is sorted descending", chart_sweep.ORDER_QUESTION)
    report.docs_check("order", False, "order C, B, A", "a text axis is sorted descending", chart_sweep.ORDER_QUESTION)
    ok_row, bad_row = report.rows
    assert ok_row["status"] == "UNCHECKED" and "NEEDS-PBI-CHECK" in ok_row["app"] and "not a measured Power BI answer" in ok_row["app"]
    assert bad_row["status"] == "GAP"
    assert report.counts()["PASS"] == 0


def test_the_order_and_pie_label_rows_use_the_docs_rule():
    import chart_sweep

    source = inspect.getsource(chart_sweep.check_case_inprocess) + inspect.getsource(chart_sweep.check_data_labels_on)
    assert 'r.docs_check("order"' in source and 'r.docs_check("data_labels"' in source
    assert 'r.check("order", ok, text, "a text axis' not in source


def test_the_map_types_have_s13_legend_cases():
    """OI-087: the Legend well of map, filledMap and shapeMap is tested, not N/A."""
    import chart_sweep

    cases = {case.id: case for case in chart_sweep.build_cases()}
    for case_id in ("map_S13_location", "map_S13_latlong", "filledMap_S13", "shapeMap_S13"):
        assert ("Legend", "Channel") in cases[case_id].binds, case_id
    pairs = {(row["type"], row["shape"]) for row in chart_sweep.na_combinations(list(cases.values()))}
    assert not {("map", "S13"), ("filledMap", "S13"), ("shapeMap", "S13")} & pairs


@pytest.mark.parametrize("command,args,expected", [
    ("key", {"keys": "Delete"}, True),
    ("key", {"keys": "Ctrl+Z"}, True),
    ("key", {"keys": "Down", "on": "name=typeValueCombo"}, False),
    ("type", {"locator": "name=slicerFrom_x", "text": "5"}, True),
    ("type", {"locator": "name=pageFilterValueCombo", "text": "500"}, False),  # the Apply click is the change
    ("call", {"name": "add_blank_visual"}, True),
])
def test_is_change_knows_key_type_and_call(command, args, expected):
    assert j_large.is_change(command, args) is expected


def test_targets_are_counted_per_step_beside_per_command():
    state = {"changes": [("table", "drag a", 1.5), ("table", "drag b", 1.5), ("card", "drag c", 1.0)], "seconds": {"load": 2.0}}
    got = j_large.targets_of("D83", state)
    assert (got["changes"], got["within"]) == (3, 3)
    assert (got["steps"], got["steps_within"]) == (2, 1)  # the table step: 3 s of app time, target 2 s


def test_load_app_time_is_never_below_the_polled_wait():
    assert large_timing.app_time(0.4, 6.5) == 6.5
    assert large_timing.app_time(7.0, 6.5) == 7.0
    assert large_timing.app_time(0.4, None) == 0.4


def test_the_click_spot_is_the_centre_of_a_region_mark_in_the_snapshot():
    text = ('  Canvas#chartCanvas_Sales @10,20 400x300 plot=@50,30 300x250 bar[North]@60,100 40x80 bar[South]@120,140 40x40')
    assert chart_sweep.mark_spot(text, "chartCanvas_Sales", {"North": 1.0, "South": 2.0}) == (80, 140)
    assert chart_sweep.mark_spot(text, "chartCanvas_Sales", {"West": 1.0}) is None
    assert chart_sweep.mark_spot("Canvas#chartCanvas_Sales @10,20 400x300", "chartCanvas_Sales", {"North": 1.0}) is None
