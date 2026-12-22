"""UX10.1: pins the expected values of the user journeys D71-D82 (no app run)."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from daily import user_data as ud  # noqa: E402
from daily import user_data2 as u  # noqa: E402
from daily import user_expect2 as e  # noqa: E402


def test_data_rules():
    assert len(u.places()) == 180 and all(r[1].count("-") == 1 for r in u.places())
    assert len(u.invoices()) == 120
    assert sum(r[1] in ("n/a", "tbc") for r in u.invoices()) == 9 and sum(r[2] == "?" for r in u.invoices()) == 5
    assert len(u.star_orders()) == 400 and len(u.shipments()) == 200 and len(u.two_years()) == 731
    for r in u.shipments():
        days = (date.fromisoformat(r[2]) - date.fromisoformat(r[1])).days
        assert 1 <= days <= 40 and r[1][:4] == r[2][:4] == "2024"
    pairs = {tuple(r) for r in u.bridge()}
    assert len(pairs) == 20 and {a for _, a in pairs} == {r[0] for r in u.accounts()}
    assert {p for p, _ in pairs} == {r[0] for r in u.people()}


def test_d71_to_d73():
    d71 = e.d71(u.places())
    assert d71["rows"] == 6 and d71["groups"][("Aland", "Big")] == (9396.89, 31)
    assert sum(n for _, n in d71["groups"].values()) == 180
    d72 = e.d72(u.budget(), u.metrics(), u.MONTHS[:6])
    assert d72["budget_rows"] == 48 and d72["cells"][("Cash", "Jan")] == 1303.0 and d72["stores"]["S01"] == (1165.0, 1220.0)
    assert e.d73(u.invoices()) == {"rows": 115, "sum": 15727.98}


def test_d74_to_d77():
    d74 = e.d74(ud.customers(), u.star_products(), u.star_orders())
    assert d74["country"] == "Aland" and d74["all"]["total"] == 40759.01 and d74["all"]["online"] == 14386.7
    assert d74["picked"]["total"] == 9389.83 and d74["picked"]["total"] < d74["all"]["total"] and len(d74["cells"]) == 9
    d75 = e.d75(u.accounts(), u.people(), u.bridge())
    assert d75["total"] == 38430.02 and d75["sum_of_rows"] == 60090.01 and d75["people"]["Avery"] == 10015.56
    d76 = e.d76(u.shipments())["months"]
    assert all(o is not None and s is not None for o, s in d76.values())
    assert d76 == D76
    d77 = e.d77(u.two_years())["months"]
    assert d77[1] == (13614.1, 13614.1, 13303.43) and d77[12] == (12932.23, 161798.54, 15738.74)


def test_d78_to_d82():
    d78 = e.d78(u.month_orders())
    assert [m for m, _ in d78["months"]] == u.MONTHS and d78["threshold"] == 6038 and d78["coloured"] == ["North", "South"]
    d79 = e.d79(ud.orders())
    assert d79["years"] == {"2023": 32085.64, "2024": 28903.43}
    assert d79["quarters_2024"] == {"Qtr 1": 7512.55, "Qtr 2": 7441.84, "Qtr 3": 6364.56, "Qtr 4": 7584.48}
    d80 = e.d80(ud.orders())
    assert d80["total"] == 60989.07 and d80["regions"] == {"East": 13771.0, "South": 17003.46, "North": 13463.39, "West": 16751.22}
    d82 = e.d82(u.big())
    assert d82["rows"] == 100000 and d82["all"]["total"] == 3078585.15
    assert d82["picked"]["total"] == 517257.88 and d82["filtered"]["total"] == 420124.4


D76 = {
    1: (3282.67, 1213.26),
    2: (2667.84, 2979.74),
    3: (4124.42, 2745.65),
    4: (3487.38, 4296.83),
    5: (5081.98, 2784.57),
    6: (5385.37, 5697.31),
    7: (3219.33, 4851.88),
    8: (5819.65, 4351.13),
    9: (5864.16, 4304.18),
    10: (6226.16, 6769.87),
    11: (3499.33, 6830.1),
    12: (5559.66, 7393.43),
}
