"""UX13.1: what the sweep tools say about themselves is what they do (OI-212 b, OI-104, OI-115)."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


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
