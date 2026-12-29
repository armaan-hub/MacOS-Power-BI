"""UX28.A1: large table and model. Expected values: plain Python on the synthetic rows AND the small table."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.test_ux19_a3_large import drawn, pair, same, sweep
from tests.ux28_b4_large_pair import column as cells_of

HEADERS = ["V", "Region", "Amount", "Qty"]


@pytest.mark.parametrize("cells", [
    ["1000e-3", "abc", "2.5"],
    ["-10e-1", " 100e0 ", "+2E0", "1.50e1", "0e0", "1e-3", "1.2345678901234567e3", "", "null", "abc", "1,000", "-7.50", "0e-3", "-0.00e0"],
    [f"{i}e-1" for i in range(1500)] + ["abc"],  # over CONVERT_JOIN_ABOVE engine answers
], ids=["own", "forms", "many"])
def test_oi714_change_type_to_decimal_takes_exponent_text(tmp_path_factory, cells):
    rows = [[cells[i % len(cells)], f"R{i % 3}", "1", "1"] for i in range(max(900, len(cells)))]
    both = pair(tmp_path_factory, HEADERS, rows, [("V", "decimal_number")])

    def number(text):
        text = text.strip().replace(",", "")
        return None if text in ("", "null", "abc") else Decimal(text)

    expected = sum(n for n in (number(r[0]) for r in rows) if n is not None)
    shown = same(both, "gauge", [("Value", "V")])
    assert shown["value"] == pytest.approx(float(expected))
    same(both, "table", [("Fields", "Region"), ("Fields", "V")])
    if "0e-3" in cells:  # an exponent zero is written "0" or "-0", as the small table writes it
        memory, store = drawn(both, lambda c: sweep.add(c, "slicer", [("Fields", "V")]),
                              lambda c: c.slicerItems("v", ""))
        labels = [[i["label"] for i in items if i["label"] not in ("", "(null)")] for items in (memory, store)]
        # the small slicer shows "-0" and "0" as one item, the large one as two (so for plain "0"/"-0" cells too)
        assert [x for x in labels[1] if x != "0"] == labels[0]


@pytest.mark.parametrize("cell", ["1e-7", "1e3", "+2E2"])  # the small table writes these with an exponent
def test_oi714_an_exponent_the_small_table_keeps_is_written_with_the_same_text(tmp_path_factory, cell):
    assert "E" in str(Decimal(cell))
    rows = [[cell if i % 2 else "abc", "R", "1", "1"] for i in range(900)]
    _app, memory, large = pair(tmp_path_factory, HEADERS, rows, [("V", "decimal_number")])
    for controller in (memory, large):  # UX29.B1: no longer refused; plain Python gives the small table's text
        shown = [None if value is None else str(value) for value in cells_of(None, controller, "V")[:2]]
        assert shown == [None, str(Decimal(cell))]


# ---- OI-547: a Top N by a decimal column is cut in the store -----------------------------------------------------
def _price(i: int) -> str:
    if i % 11 == 0:
        return ""
    if i % 7 == 0:
        return "-50.25"  # many groups tie at the bottom
    if i % 13 == 0:
        return "900.75"  # and at the top
    return f"{(i * 37) % 800}.{i % 100:02d}"


@pytest.mark.parametrize("direction", ["top", "bottom"])
@pytest.mark.parametrize("count", [1, 5, 40, 1000])
def test_oi547_top_n_by_decimal_same_as_python_and_small(tmp_path_factory, monkeypatch, direction, count):
    from analytics_studio.store import dax_route

    cuts = []
    original = dax_route._top_n_cut
    monkeypatch.setattr(dax_route, "_top_n_cut", lambda *a: cuts.append(original(*a)) or cuts[-1])
    rows = [["" if i % 17 == 0 else f"c-{i % 700:04d}", _price(i), "1", "1"] for i in range(1500)]
    totals: dict[str, Decimal] = {}
    for key, price, _a, _q in rows:
        if price:
            totals[key or "Unknown"] = totals.get(key or "Unknown", Decimal(0)) + Decimal(price)
    ranked = sorted(totals, key=lambda k: (totals[k] if direction == "bottom" else -totals[k], k.casefold(), k))
    both = pair(tmp_path_factory, ["City", "Price", "Amount", "Qty"], rows)

    def setup(c):
        sweep.add(c, "table", [("Fields", "City"), ("Fields", "Price")])
        table = c._active_model_table_id()
        assert c.addVisualTopNFilter("v", table, "City", direction, count, "Price"), c.statusMessage

    from tests.test_ux19_a3_large import drawn

    small, large = drawn(both, setup, lambda c: c.visualTableData("v"))
    assert cuts and cuts[-1] is not None  # the store cuts
    assert not sweep.first_difference(small, large), sweep.first_difference(small, large)
    shown = {r["values"][0] or "Unknown" for r in large["rows"]}
    if count <= 5:
        assert {name.replace("(Blank)", "Unknown") for name in shown} == set(ranked[:count])


def test_oi547_a_sum_past_28_digits_is_refused_with_and_without_the_cut(tmp_path_factory, monkeypatch):
    from analytics_studio.store import dax_route

    big = "9" * 26 + ".25"
    rows = [["big" if i < 3 else f"c-{i:04d}", big if i < 200 else f"{i}.50", "1", "1"] for i in range(900)]
    messages = []
    for cut in (True, False):
        with monkeypatch.context() as patch:
            if not cut:
                patch.setattr(dax_route, "_top_n_cut", lambda *a: None)
            dax_route._TOP_N_CACHE.clear()
            app, _memory, large = pair(tmp_path_factory, ["City", "Price", "Amount", "Qty"], rows)
            sweep.reset(large)
            sweep.add(large, "table", [("Fields", "City"), ("Fields", "Price")])
            assert large.addVisualTopNFilter("v", large._active_model_table_id(), "City", "bottom", 2, "Price")
            got = sweep.settle(app, large, lambda c: c.visualTableData("v"))
            messages.append((got.get("rows", []), large.statusMessage))
    assert messages[0] == messages[1], messages


# ---- OI-630: Replace Values on a date/time column keeps one spelling --------------------------------------------
SPACED = ["2026-01-05 08:30:00", "2026-01-06 09:00:00", "2026-01-07 00:00:00", ""]


@pytest.mark.parametrize("cells,convert,value,replacement,expected", [
    (SPACED, None, SPACED[1], SPACED[0], {SPACED[0]: 450, SPACED[2]: 225, "": 225}),  # the row's own
    (SPACED[:3] + ["abc"], "datetime", SPACED[1], SPACED[0],  # converted cells are written with T
     {"2026-01-05T08:30:00": 450, "2026-01-07T00:00:00": 225, "": 225}),
], ids=["row", "converted"])
def test_oi630_replaced_date_times_have_the_small_table_spelling(
        tmp_path_factory, cells, convert, value, replacement, expected):
    from tests.test_ux25_b2_writers import add, edit

    rows = [[cells[i % 4], "R", "1", "1"] for i in range(900)]
    app, small, large = pair(tmp_path_factory, ["D", "Region", "Amount", "Qty"], rows,
                             [("D", convert)] if convert else ())
    edit(small, lambda d: add(d, {"op": "replace_value", "column": "D", "value": value, "replacement": replacement}))
    assert large.replaceActiveStoreValue("D", value, replacement), large.statusMessage
    for c in (small, large):
        while c._large_import_job is not None:
            app.processEvents()
        sweep.reset(c)
        sweep.add(c, "table", [("Fields", "D"), ("Fields", "Amount")])
        got = sweep.settle(app, c, lambda x: x.visualTableData("v"))
        assert {r["values"][0]: int(r["values"][1]) for r in got["rows"]} == expected, c is large


# ---- OI-552: the refusal of a filter on failed cells names a next step that works -------------------------------
def test_oi552_the_failed_cell_filter_refusal_names_a_step_that_works(tmp_path_factory):
    rows = [[["1", "2", "abc", ""][i % 4], "R", "1", "1"] for i in range(900)]
    app, _small, large = pair(tmp_path_factory, ["V", "Region", "Amount", "Qty"], rows)

    def run(call):
        ok = call()
        while large._large_import_job is not None:
            app.processEvents()
        return ok

    assert run(lambda: large.setColumnType("V", "whole_number"))
    run(lambda: large.filterActiveStoreRows("V", "greater_than", "1"))
    assert "Undo the type change first, then filter the column as text." in large.statusMessage
    assert run(lambda: large.undoActiveStoreStep())
    assert run(lambda: large.filterActiveStoreRows("V", "equals", "1"))
    assert "225 rows left" in large.statusMessage


# ---- OI-471: the matrix header of a blank date ------------------------------------------------------------------
@pytest.mark.parametrize("wells", [
    [("Rows", "Day"), ("Values", "Amount")], [("Rows", "Region"), ("Columns", "Day"), ("Values", "Amount")],
], ids=["rows", "columns"])
def test_oi471_a_blank_date_header_is_the_small_tables(tmp_path_factory, wells):
    days = ["2026-01-02", "", "2026-02-03"]
    rows = [[f"R{i % 2}", days[i % 3], "1", "1"] for i in range(900)]
    both = pair(tmp_path_factory, ["Region", "Day", "Amount", "Qty"], rows)
    shown = same(both, "matrix", wells)
    if wells[0][1] == "Day":
        assert [(r["category"], r["values"][1]) for r in shown["rows"]] == [
            ("", "300"), ("2026-01-02", "300"), ("2026-02-03", "300")]
    else:
        assert shown["columns"] == ["Region", "", "2026-01-02", "2026-02-03"]
    if wells[0][1] == "Day":
        # a pick of the blank header filters the other visual the same way at both sizes (300 blank rows)
        app, small, large = both
        picked = []
        for c in (small, large):
            sweep.add(c, "gauge", [("Value", "Amount")], title="g")
            c.toggle_cross_filter("v", shown["rows"][0]["category"])
            picked.append(sweep.settle(app, c, lambda x: x.visualGaugeData("g"))["value"])
        assert picked == [300.0, 300.0], picked
