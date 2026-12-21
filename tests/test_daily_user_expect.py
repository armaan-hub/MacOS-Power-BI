"""UX9.1 Part A: the expected values of the user journeys D59-D70, pinned, and the shape of their synthetic data (no app run)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from daily import user_data as ud  # noqa: E402
from daily import user_expect as ue  # noqa: E402


def test_data_shapes_and_rules(tmp_path):
    messy = ud.write_sales_messy_csv(tmp_path / "sales_messy.csv")
    assert len(messy) == 240
    assert sum(1 for r in messy if not r[3]) == 8
    assert len(messy) - len({tuple(r) for r in messy}) == 12
    orders = ud.write_orders_csv(tmp_path / "orders.csv")
    customers = ud.write_customers_csv(tmp_path / "customers.csv")
    assert len(orders) == ud.N_ORDERS and len(customers) == 20
    assert {r[1] for r in orders} <= {c[0] for c in customers}  # every foreign key matches
    assert len({r[0] for r in orders}) == len(orders)
    assert all("," not in cell and len(cell.split(".")[-1]) <= 2 for r in orders for cell in (r[5],))
    assert ue.d70(orders)["distinct"]
    assert {r[6][:4] for r in orders} == {"2023", "2024"} and all(r[7] == r[6][:7] for r in orders)
    ledger = ud.write_ledger_csv(tmp_path / "ledger.csv")
    assert {r[1] for r in ledger} == set(ud.ACCOUNTS) and all(r[2] and r[3] for r in ledger)
    assert {"2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01"} <= {r[0] for r in ledger}
    daily = ud.write_sales_daily_csv(tmp_path / "sales_daily.csv")
    assert len(daily) == 90 and daily[0][0] == "2024-01-01" and daily[-1][0] == "2024-03-30"
    parts = ud.write_append_merge_files(tmp_path)
    assert (len(parts["q1"]), len(parts["q2"])) == (40, 50)
    assert {r[0] for r in parts["q1"] + parts["q2"]} <= {p[0] for p in parts["products"]}
    assert len(set(ue.d69(parts["q1"], parts["q2"], parts["products"])["categories"].values())) == 3
    assert all(path.read_text().count("\n") > 1 for path in tmp_path.glob("*.csv"))


def test_d59_clean_up():
    out = ue.d59(ud.sales_messy())
    assert out["rows"] == 220  # 240 - 12 duplicates - 8 empty Amount
    assert out["sum"] == 103020.1
    assert out["regions"] == ["East", "North", "South", "West"]
    assert out["region_sums"] == {"East": 22039.06, "North": 28843.65, "South": 26019.81, "West": 26117.58}
    assert round(sum(out["region_sums"].values()), 2) == out["sum"]


def test_d59_function_on_small_hand_rows():
    rows = [["1", "  east", "P", "10.00"], ["1", "  east", "P", "10.00"], ["2", "EAST ", "P", ""], ["3", "west coast", "P", "2.50"]]
    out = ue.d59(rows)
    assert out == {"rows": 2, "sum": 12.5, "regions": ["East", "West Coast"], "region_sums": {"East": 10.0, "West Coast": 2.5}}


def test_d60_matrix():
    out = ue.d60(ud.customers(), ud.orders())
    assert out["segments"] == ["Online", "Retail", "Wholesale"] and out["years"] == [2023, 2024]
    assert out["cells"] == {("Online", 2023): 10398.58, ("Online", 2024): 13324.17, ("Retail", 2023): 9253.68,
                            ("Retail", 2024): 8448.36, ("Wholesale", 2023): 12433.38, ("Wholesale", 2024): 7130.9}
    assert out["row_totals"] == {"Online": 23722.75, "Retail": 17702.04, "Wholesale": 19564.28}
    assert out["col_totals"] == {2023: 32085.64, 2024: 28903.43}
    assert out["grand"] == 60989.07


def test_d61_d62_page_and_cross_filter():
    orders = ud.orders()
    page = ue.d61(orders)
    assert page["card"] == 60989.07
    assert page["regions"] == {"East": 13771.0, "North": 13463.39, "South": 17003.46, "West": 16751.22}
    assert len(page["months"]) == 24 and round(sum(page["months"].values()), 2) == page["card"]
    assert page["products"]["Bracket"] == (293, 12512.12) and page["products"]["Gadget"] == (213, 7604.17)
    east = ue.d62(orders)
    assert east["card"] == 13771.0 and east["products"]["Gizmo"] == (10, 189.63) and east["totals"] == page
    assert round(sum(a for _, a in east["products"].values()), 2) == east["card"]


def test_d63_d64_slicer_and_page_filter():
    orders = ud.orders()
    out = ue.d63(orders)
    assert out["card"] == 6943.46 and out["rows"] == 26
    assert out["regions"] == {"East": 1460.42, "North": 2226.34, "South": 1729.05, "West": 1527.65}
    assert round(sum(out["regions"].values()), 2) == out["card"]
    assert ue.d64(orders) == {**out, "visuals": 5}


def test_d65_ledger():
    out = ue.d65(ud.ledger())
    assert out["rows"] == 40
    assert out["accounts"] == {"Cash": -2376.52, "Rent": -2013.8, "Sales": -171.64, "Travel": 384.27, "Utilities": -448.35, "Wages": -180.56}
    assert out["total"] == out["card"] == -4806.6 and out["group_by"] == out["accounts"]
    assert round(sum(out["accounts"].values()), 2) == out["total"]


def test_d65_boundaries_are_inclusive():
    rows = [["2024-01-31", "A", "5.00", "0.00"], ["2024-02-01", "A", "7.00", "1.00"], ["2024-02-29", "B", "0.00", "2.00"], ["2024-03-01", "B", "9.00", "0.00"]]
    out = ue.d65(rows)
    assert out["rows"] == 2 and out["accounts"] == {"A": 6.0, "B": -2.0} and out["total"] == 4.0


def test_d66_month_over_month():
    out = ue.d66(ud.sales_daily())
    assert out["months"] == [1, 2, 3]
    assert out["rev"] == {1: 15282.42, 2: 11686.0, 3: 15796.81}
    assert out["prev"] == {1: None, 2: 15282.42, 3: 11686.0}


def test_d67_dashboard_picks():
    out = ue.d67(ud.orders())
    assert out["card_first"] == 7750.83 and out["card_second"] == 7825.03
    assert out["products_first"]["Hinge"] == 2109.78 and round(sum(out["products_first"].values()), 2) == out["card_first"]
    assert out["card_first"] != out["card_second"]


def test_d68_drill_through():
    out = ue.d68(ud.orders())
    assert (out["region"], out["rows"], out["sum"]) == ("West", 84, 16751.22)
    assert len(out["order_ids"]) == 84


def test_d69_append_merge():
    out = ue.d69(ud.quarter_sales(1), ud.quarter_sales(2), ud.products())
    assert out["rows"] == 90 and out["total"] == 24504.03
    assert out["categories"] == {"Hardware": 6219.8, "Service": 10662.9, "Software": 7621.33}
    assert round(sum(out["categories"].values()), 2) == out["total"]


def test_d70_top_five():
    out = ue.d70(ud.orders())
    assert out["rows"] == 5 and out["distinct"]
    assert out["top"] == [("C020", 5510.17), ("C009", 4733.62), ("C011", 4033.22), ("C001", 3667.39), ("C004", 3338.67)]
    amounts = [a for _, a in out["top"]]
    assert amounts == sorted(amounts, reverse=True)
