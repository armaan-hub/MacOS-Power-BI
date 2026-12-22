"""Expected numbers of the user journeys D71-D82 (UX10.1), in plain Python from the rows user_data2.py wrote.

No import from analytics_studio, no pandas. Written and committed BEFORE any D71-D82 journey ran. Any later change to this file is an
expectation change (listed apart, Thinker sign-off, never counted as progress). Money is summed with Decimal and returned as float
rounded to 2 places."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _f(value: Decimal) -> float:
    return float(round(value, 2))


def _sum(pairs) -> dict:
    out: dict = defaultdict(Decimal)
    for key, value in pairs:
        out[key] += Decimal(value)
    return {k: _f(v) for k, v in out.items()}


def _total(values) -> float:
    return _f(sum((Decimal(v) for v in values), Decimal(0)))


def d71(rows) -> dict:
    """Split Place at "-", Size = Big if Amount >= 200 else Small, group by (Country, Size): Sum of Amount and row count."""
    keyed = [((r[1].split("-")[1], "Big" if Decimal(r[2]) >= 200 else "Small"), r[2]) for r in rows]
    totals = _sum(keyed)
    return {"rows": len(totals), "groups": {k: (v, sum(1 for key, _ in keyed if key == k)) for k, v in totals.items()}}


def d72(budget, metrics, months) -> dict:
    cells = {(r[0], m): float(r[1 + i]) for r in budget for i, m in enumerate(months)}
    stores = sorted({r[0] for r in metrics})
    sums = {m: _sum((r[0], r[3]) for r in metrics if r[2] == m) for m in ("Units", "Revenue")}
    return {"budget_rows": len(cells), "cells": cells, "stores": {s: (sums["Units"][s], sums["Revenue"][s]) for s in stores}}


def d73(rows) -> dict:
    kept = [r for r in rows if r[2].isdigit()]
    return {"rows": len(kept), "sum": _total(r[1] if r[1] not in ("n/a", "tbc") else "0" for r in kept)}


def d74(customers, products, orders) -> dict:
    segment = {r[0]: r[1] for r in customers}
    country = {r[0]: r[2] for r in customers}
    category = {r[0]: r[1] for r in products}
    pick = sorted(country.values())[1]

    def view(rows) -> dict:
        return {"total": _total(r[4] for r in rows), "online": _total(r[4] for r in rows if segment[r[1]] == "Online"),
                "categories": _sum((category[r[2]], r[4]) for r in rows)}

    return {"country": pick, "all": view(orders), "picked": view([r for r in orders if country[r[1]] == pick]),
            "cells": _sum(((segment[r[1]], category[r[2]]), r[4]) for r in orders)}


def d75(accounts, people, bridge) -> dict:
    balance = {r[0]: r[1] for r in accounts}
    name = {r[0]: r[1] for r in people}
    per = _sum((name[p], balance[a]) for p, a in bridge)
    return {"people": per, "total": _total(balance.values()), "sum_of_rows": _f(sum(Decimal(str(v)) for v in per.values()))}


def d76(rows) -> dict:
    ordered = _sum((int(r[1][5:7]), r[3]) for r in rows)
    shipped = _sum((int(r[2][5:7]), r[3]) for r in rows)
    return {"months": {m: (ordered.get(m), shipped.get(m)) for m in range(1, 13)}}


def d77(rows) -> dict:
    now = _sum((int(d[5:7]), v) for d, v in rows if d.startswith("2024"))
    last = _sum((int(d[5:7]), v) for d, v in rows if d.startswith("2023"))
    out, running = {}, Decimal(0)
    for m in range(1, 13):
        running += sum((Decimal(v) for d, v in rows if d.startswith(f"2024-{m:02d}")), Decimal(0))
        out[m] = (now[m], _f(running), last[m])
    return {"months": out}


def d78(rows) -> dict:
    months = _sum((r[1], r[4]) for r in rows)
    regions = _sum((r[3], r[4]) for r in rows)
    ordered = sorted(regions.values())
    threshold = int((ordered[1] + ordered[2]) // 2)
    assert ordered[1] < threshold <= ordered[2], "no whole number between the 2nd and 3rd Region sum"
    return {"months": [(m, months[m]) for m in MONTHS if m in months], "regions": regions, "threshold": threshold,
            "coloured": sorted(k for k, v in regions.items() if v >= threshold)}


def d79(rows) -> dict:
    """orders.csv of D61: OrderDate is column 6, Amount column 5."""
    years = _sum((r[6][:4], r[5]) for r in rows)
    quarters = _sum((f"Qtr {(int(r[6][5:7]) - 1) // 3 + 1}", r[5]) for r in rows if r[6].startswith("2024"))
    return {"years": years, "quarters_2024": quarters}


def d80(rows) -> dict:
    """orders.csv: Region is column 2, Amount column 5 (D81 uses the same numbers)."""
    return {"total": _total(r[5] for r in rows), "regions": _sum((r[2], r[5]) for r in rows)}


def d82(rows) -> dict:
    """big.csv: Region 2, Product 3, Qty 5, Amount 7. The slicer picks Gadget, then the page filter keeps Qty greater than 5."""
    def view(sel) -> dict:
        return {"total": _total(r[7] for r in sel), "regions": _sum((r[2], r[7]) for r in sel)}

    picked = [r for r in rows if r[3] == "Gadget"]
    return {"rows": len(rows), "product": "Gadget", "all": view(rows), "picked": view(picked),
            "filtered": view([r for r in picked if int(r[5]) > 5])}
