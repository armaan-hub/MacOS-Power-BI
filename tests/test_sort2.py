"""SORT2 pass 1: the order of Table.Pivot rows and cell lists against Power BI's saved answers.

tests/pq_sort2_answers.json holds the Table.Pivot probes of the SORT2 corpus (Power BI answers, 2026-12-07). Every row
must either equal Power BI's answer (the engine computes it) or be listed in GAP with a reason, in which case the
engine must raise its explicit gap ("not supported by this engine yet") and never a different value. SKIP rows read a
workbook file that is not in the repository; they are counted, not claimed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

DATA = Path(__file__).with_name("pq_sort2_answers.json")

GAP_TYPED = "pivot aggregation over a typed column: the engine refuses it (unchanged in SORT2 pass 1)"
# id -> reason the engine still refuses the row (explicit gap, never a different value)
GAP: dict[str, str] = {
    "04a:pivot_ord": GAP_TYPED,
    "04a:pivot_ord_id": GAP_TYPED,
    "04a:pivot_ord_idbuf": GAP_TYPED,
    "22:pv_sum_each": GAP_TYPED,
    "22:pv_avg": GAP_TYPED,
    **{f"29:{name}": GAP_TYPED for name in (
        "pv_n10_k3", "pv_n16_k4", "pv_n17_k4", "pv_n20_k3", "pv_n40_k5", "pv_n100_k8", "pv_2key_n40", "pv_2key_n100")},
}
# id -> reason the row reads a workbook that is not in the repository (not replayed here)
SKIP_WORKBOOK = "reads corp_sales.xlsx through File.Contents (workbook not in the repository)"
SKIP: dict[str, str] = {
    "25:c154_pivot": SKIP_WORKBOOK,
    "27:c154_table": SKIP_WORKBOOK,
    "28:pv_order": SKIP_WORKBOOK,
    "28:pv_sum_p5": SKIP_WORKBOOK,
    "28:pv_sum_p5_each": SKIP_WORKBOOK,
    "28:pv_sum_p5_buf": SKIP_WORKBOOK,
}

ROWS = json.loads(DATA.read_text(encoding="utf-8"))
GAP_MARK = "not supported by this engine yet"


def test_pivot_answer_file_has_expected_rows():
    assert len(ROWS) == 22
    assert all("/Users" not in row["m"] and "/Users" not in row["answer"] for row in ROWS)
    assert not set(GAP) - {row["id"] for row in ROWS}
    assert not set(SKIP) - {row["id"] for row in ROWS}


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_pivot_probe_matches_power_bi(row):
    if row["id"] in SKIP:
        pytest.skip(SKIP[row["id"]])
    text = evaluate_to_text(row["m"])
    if row["id"] in GAP:
        assert text.startswith("ERR:") and GAP_MARK in text, text[:200]
        return
    assert text == row["answer"]


# A pivot over an untyped column with 40 rows and ties on the key (Power BI answer model: the rows are sorted by the
# key with the .NET introsort, then each cell list follows that order). Expected cells from the model, pass 1.
TIE_TABLE = "{\"Q\",\"X\",51},{\"R\",\"X\",10},{\"R\",\"X\",47},{\"R\",\"X\",65},{\"P\",\"X\",12},{\"Q\",\"Y\",9},{\"P\",\"X\",71},{\"Q\",\"X\",73},{\"P\",\"X\",81},{\"R\",\"X\",74},{\"R\",\"Y\",7},{\"P\",\"X\",72},{\"P\",\"Y\",54},{\"P\",\"X\",74},{\"Q\",\"X\",14},{\"R\",\"X\",48},{\"P\",\"X\",73},{\"P\",\"X\",64},{\"R\",\"Y\",41},{\"Q\",\"Y\",47},{\"Q\",\"X\",24},{\"R\",\"X\",11},{\"R\",\"Y\",68},{\"Q\",\"Y\",94},{\"Q\",\"Y\",78},{\"P\",\"X\",66},{\"Q\",\"X\",97},{\"Q\",\"X\",63},{\"Q\",\"X\",86},{\"P\",\"Y\",44},{\"R\",\"Y\",77},{\"Q\",\"Y\",9},{\"P\",\"Y\",61},{\"R\",\"X\",8},{\"R\",\"Y\",83},{\"R\",\"Y\",37},{\"R\",\"Y\",86},{\"Q\",\"X\",60},{\"Q\",\"X\",79},{\"P\",\"Y\",8}"
TIE_EXPECTED = {
    "P": ("64|73|12|71|81|66|74|72", "8|61|44|54"),
    "Q": ("63|86|60|97|24|51|14|73|79", "78|94|9|47|9"),
    "R": ("10|8|47|74|48|65|11", "86|37|83|77|7|41|68"),
}


def test_pivot_ties_follow_the_sorted_key_order():
    m = (
        "let\n    T = #table({\"K\", \"A\", \"V\"}, {" + TIE_TABLE + "}),\n"
        "    R = Table.Pivot(T, {\"X\", \"Y\"}, \"A\", \"V\", each Text.Combine(List.Transform(_, Text.From), \"|\"))\n"
        "in\n    R"
    )
    text = evaluate_to_text(m)
    for key, (x_cells, y_cells) in TIE_EXPECTED.items():
        assert f'text:"{key}"' in text
        assert f'text:"{x_cells}"' in text and f'text:"{y_cells}"' in text
    assert text.index('"P"') < text.index('"Q"') < text.index('"R"')
