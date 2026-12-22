"""UX11.1: pins the expected values of the large journeys D83-D93 on a small seeded sample (no app run)."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from daily import user_data3 as u  # noqa: E402
from daily import user_expect3 as e  # noqa: E402

N = 2000


def test_data_rules():
    rows, people = u.sales(N), u.customers()
    assert len(rows) == N and len(people) == 500 and len({c[0] for c in people}) == 500
    assert {r[5] for r in rows} <= {c[0] for c in people}
    assert {len(u.REGIONS), len(u.PRODUCTS), len(u.CHANNELS), len(u.CITIES)} == {5, 12, 3, 20}
    assert len({c[1] for c in people}) == 3 and len({c[2] for c in people}) == 6
    assert len({(r[6], r[7], r[8]) for r in rows}) == 20, "one Lat / Long pair per city"
    assert all(all(cell != "" for cell in r) for r in rows)
    assert min(r[1] for r in rows) >= "2023-01-01" and max(r[1] for r in rows) <= "2024-12-31"
    assert all(e.cents(r[11]) == int(r[9]) * e.cents(r[10]) for r in rows)
    assert all(e.wait_quarters(r[12]) >= 1 and r[12].split(".")[1][:2] in ("00", "06", "12", "18") for r in rows)
    assert u.wait_text(5) == "1.06:00:00" and e.wait_quarters("1.06:00:00") == 5 and u.money(5) == "0.05"


def test_writers_stream_the_same_rows(tmp_path: Path):
    rows = u.write_sales(tmp_path / "sales.csv", N)
    u.write_sales_1m(tmp_path / "sales_1m.csv", N)
    with (tmp_path / "sales.csv").open(newline="") as handle:
        assert list(csv.reader(handle)) == [u.SALES_HEADER] + rows
    with (tmp_path / "sales_1m.csv").open(newline="") as handle:
        assert list(csv.reader(handle)) == [u.SALES_1M_HEADER] + list(u.sales_1m_rows(N))


def test_d83_to_d89():
    rows = u.sales(N)
    d83 = e.d83(rows)
    assert d83["all"]["total"] == 495674739 and d83["picked"]["total"] == d83["all"]["regions"]["East"]
    assert len(d83["all"]["table"]) == 60 and round(d83["all"]["avg_price"], 4) == 493.7222
    assert d83["filtered"]["total"] < d83["all"]["total"]
    d84 = e.d84(rows)
    assert len(d84["pieces"]) == 15 and sum(d84["pieces"].values()) == sum(d84["amount"].values()) == 495674739
    assert sum(d84["qty"].values()) == 10087
    assert len(e.d85(rows)["panels"]) == 6 and sum(e.d85(rows)["panels"].values()) == 495674739
    assert e.d86(rows)["regions"] == d84["amount"]
    d87 = e.d87(rows)
    assert (d87["amount"], d87["qty"], d87["orders"]) == (495674739, 10087, N) and len(d87["regions"]) == 5
    d88 = e.d88(rows)
    assert len(d88["points"]) == 12 and len(d88["bubbles"]) == 20
    d89 = e.d89(rows)
    assert sorted(d89["years"]) == ["2023", "2024"] and sum(d89["quarters_2024"].values()) == d89["years"]["2024"]
    assert 0 < d89["filtered_total"] < d89["years"]["2024"]


def test_d90_to_d93():
    rows = u.sales(N)
    d90 = e.d90(rows, u.customers())
    assert d90["all"]["total"] == 495674739 and len(d90["all"]["cells"]) == 9 and d90["picked"]["total"] < d90["all"]["total"]
    d91 = e.d91(rows)
    assert d91["days"] == sum(e.wait_quarters(r[12]) for r in rows) / 4 and len(d91["first"]) == 5
    d92 = e.d92(u.sales_1m_rows(N))
    assert d92["rows"] == N and sum(d92["all"]["regions"].values()) == d92["all"]["total"]
    assert d92["filtered"]["total"] < d92["picked"]["total"] < d92["all"]["total"]
    d93 = e.d93(u.sales_1m_rows(N))
    assert len(d93["cells"]) == 15 and d93["total"] == d92["all"]["total"] and d93["picked_total"] == d93["regions"]["East"]
