"""Expected values of the large journeys D83-D93 (UX11.1): plain Python on the synthetic rows, money as whole cents (int).
No import from the app, no pandas. Committed before the first run of D83-D93; a later change is an expectation change."""

from __future__ import annotations

from typing import Iterable

# sales.csv columns
DATE, REGION, PRODUCT, CHANNEL, CUSTOMER, CITY, QTY, AMOUNT, WAIT = 1, 2, 3, 4, 5, 6, 9, 11, 12


def cents(text: str) -> int:
    whole, _, part = text.partition(".")
    return int(whole) * 100 + int((part + "00")[:2])


def _sums(pairs: Iterable[tuple]) -> dict:
    out: dict = {}
    for key, value in pairs:
        out[key] = out.get(key, 0) + value
    return out


def _view(rows) -> dict:
    """What D83's four visuals show for one selection of rows."""
    total = sum(cents(r[AMOUNT]) for r in rows)
    price = sum(cents(r[10]) for r in rows)
    return {"total": total, "avg_price": price / len(rows) / 100,
            "regions": _sums((r[REGION], cents(r[AMOUNT])) for r in rows),
            "table": _sums(((r[REGION], r[PRODUCT]), cents(r[AMOUNT])) for r in rows)}


def d83(rows) -> dict:
    """Cards, column chart, table, slicer on Region (East), then the page filter Amount > 500 (slicer cleared)."""
    return {"rows": len(rows), "region": "East", "all": _view(rows),
            "picked": _view([r for r in rows if r[REGION] == "East"]),
            "filtered": _view([r for r in rows if cents(r[AMOUNT]) > 50_000])}


def d84(rows) -> dict:
    return {"amount": _sums((r[REGION], cents(r[AMOUNT])) for r in rows),
            "qty": _sums((r[REGION], int(r[QTY])) for r in rows),
            "pieces": _sums(((r[REGION], r[CHANNEL]), cents(r[AMOUNT])) for r in rows)}


def d85(rows) -> dict:
    """Panel per Channel: the two year sums of each."""
    return {"panels": _sums(((r[CHANNEL], r[DATE][:4]), cents(r[AMOUNT])) for r in rows)}


def d86(rows) -> dict:
    return {"pieces": _sums(((r[REGION], r[CHANNEL]), cents(r[AMOUNT])) for r in rows),
            "regions": _sums((r[REGION], cents(r[AMOUNT])) for r in rows)}


def d87(rows) -> dict:
    return {"amount": sum(cents(r[AMOUNT]) for r in rows), "qty": sum(int(r[QTY]) for r in rows), "orders": len(rows),
            "regions": {k: (v, _sums((r[REGION], int(r[QTY])) for r in rows)[k])
                        for k, v in _sums((r[REGION], cents(r[AMOUNT])) for r in rows).items()},
            "hover": "East"}


def d88(rows) -> dict:
    qty = _sums((r[PRODUCT], int(r[QTY])) for r in rows)
    amount = _sums((r[PRODUCT], cents(r[AMOUNT])) for r in rows)
    return {"points": {k: (qty[k], amount[k]) for k in qty}, "bubbles": _sums((r[CITY], cents(r[AMOUNT])) for r in rows)}


def quarter(day: str) -> str:
    return f"Qtr {(int(day[5:7]) - 1) // 3 + 1}"


def d89(rows) -> dict:
    return {"years": _sums((r[DATE][:4], cents(r[AMOUNT])) for r in rows),
            "quarters_2024": _sums((quarter(r[DATE]), cents(r[AMOUNT])) for r in rows if r[DATE][:4] == "2024"),
            "from": "2024-07-01", "filtered_total": sum(cents(r[AMOUNT]) for r in rows if r[DATE] >= "2024-07-01")}


def d90(rows, customer_rows) -> dict:
    who = {c[0]: (c[1], c[2]) for c in customer_rows}

    def view(sel) -> dict:
        cells = _sums(((who[r[CUSTOMER]][0], r[CHANNEL]), cents(r[AMOUNT])) for r in sel)
        return {"segments": _sums((k[0], v) for k, v in cells.items()), "channels": _sums((k[1], v) for k, v in cells.items()),
                "cells": cells, "total": sum(cells.values())}

    country = "Borduria"
    return {"country": country, "all": view(rows), "picked": view([r for r in rows if who[r[CUSTOMER]][1] == country])}


def wait_quarters(text: str) -> int:
    days, _, clock = text.partition(".")
    return int(days) * 4 + int(clock[:2]) // 6


def d91(rows) -> dict:
    return {"first": [r[WAIT] for r in rows[:5]], "days": sum(wait_quarters(r[WAIT]) for r in rows) / 4}


def d92(rows) -> dict:
    """sales_1m.csv rows (Region 2, Product 3, Qty 5, Amount 6), one pass. Slicer picks Gasket, then Qty > 5."""
    product = "Gasket"
    total, regions = [0, 0, 0], [{}, {}, {}]
    count = 0
    for r in rows:
        count += 1
        value = cents(r[6])
        picked = r[3] == product
        for i, keep in enumerate((True, picked, picked and int(r[5]) > 5)):
            if keep:
                total[i] += value
                regions[i][r[2]] = regions[i].get(r[2], 0) + value
    view = [{"total": total[i], "regions": regions[i]} for i in range(3)]
    return {"rows": count, "product": product, "all": view[0], "picked": view[1], "filtered": view[2]}


def d93(rows) -> dict:
    """sales_1m.csv rows (Region 2, Channel 4, Amount 6): the matrix with its subtotals; the bar East is clicked."""
    cells: dict = {}
    for r in rows:
        key = (r[2], r[4])
        cells[key] = cells.get(key, 0) + cents(r[6])
    regions = _sums((k[0], v) for k, v in cells.items())
    return {"region": "East", "cells": cells, "regions": regions, "channels": _sums((k[1], v) for k, v in cells.items()),
            "total": sum(cells.values()), "picked_total": regions["East"]}


def d94(rows, customer_rows) -> dict:
    """D94 large file first: the rows and picks of D90, only the order of loading differs, so the values are D90's."""
    return d90(rows, customer_rows)
