"""Expected numbers of the user journeys D59-D70 (UX9.1), in plain Python from the rows user_data.py wrote.

No import from analytics_studio, no pandas. Written and committed BEFORE any D59-D70 journey ran. Any later change to this file is an
expectation change (listed apart, Thinker sign-off, never counted as progress). Money is summed with Decimal and returned as float
rounded to 2 places."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from daily import user_data as ud


def _f(value: Decimal) -> float:
    return float(round(value, 2))


def _words(text: str) -> str:
    """Capitalize Each Word: first letter of every space-separated word upper case, the rest lower case."""
    return " ".join(w[:1].upper() + w[1:].lower() for w in text.split(" "))


def d59(rows: list[list[str]]) -> dict:
    """Messy CSV: trim, capitalize each word, remove duplicate rows (all columns), drop rows with an empty Amount."""
    cleaned = [[r[0], _words(r[1].strip()), r[2], r[3]] for r in rows]
    seen: set[tuple[str, ...]] = set()
    unique = []
    for r in cleaned:
        key = tuple(r)
        if key not in seen:
            seen.add(key)
            unique.append(r)
    kept = [r for r in unique if r[3].strip()]
    by_region: dict[str, Decimal] = defaultdict(Decimal)
    for r in kept:
        by_region[r[1]] += Decimal(r[3])
    return {"rows": len(kept), "sum": _f(sum((Decimal(r[3]) for r in kept), Decimal(0))),
            "regions": sorted(by_region), "region_sums": {k: _f(v) for k, v in sorted(by_region.items())}}


def d60(customers: list[list[str]], orders: list[list[str]]) -> dict:
    """Matrix Segment x Year of OrderDate, Sum of Amount, with the row and column totals."""
    seg = {c[0]: c[1] for c in customers}
    cells: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for r in orders:
        cells[(seg[r[1]], int(r[6][:4]))] += Decimal(r[5])
    segments = sorted({k[0] for k in cells})
    years = sorted({k[1] for k in cells})
    row_tot = {s: _f(sum((cells[(s, y)] for y in years), Decimal(0))) for s in segments}
    col_tot = {y: _f(sum((cells[(s, y)] for s in segments), Decimal(0))) for y in years}
    return {"segments": segments, "years": years, "cells": {(s, y): _f(cells[(s, y)]) for s in segments for y in years},
            "row_totals": row_tot, "col_totals": col_tot, "grand": _f(sum(cells.values(), Decimal(0)))}


def d61(orders: list[list[str]]) -> dict:
    """The 4-visual page: card, Region x Sum of Amount, Month x Sum of Amount, table Product x (Sum of Qty, Sum of Amount)."""
    return {"card": _f(sum((Decimal(r[5]) for r in orders), Decimal(0))),
            "regions": _sum_by(orders, 2, 5), "months": _sum_by(orders, 7, 5),
            "products": {p: (int(q), a) for p, (q, a) in _products(orders).items()}}


def _sum_by(rows: list[list[str]], key: int, value: int) -> dict[str, float]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for r in rows:
        out[r[key]] += Decimal(r[value])
    return {k: _f(v) for k, v in sorted(out.items())}


def _products(rows: list[list[str]]) -> dict[str, tuple[Decimal, float]]:
    qty: dict[str, int] = defaultdict(int)
    amount: dict[str, Decimal] = defaultdict(Decimal)
    for r in rows:
        qty[r[3]] += int(r[4])
        amount[r[3]] += Decimal(r[5])
    return {p: (Decimal(qty[p]), _f(amount[p])) for p in sorted(qty)}


def d62(orders: list[list[str]], region: str = "East") -> dict:
    """Click one Region bar: card and table filtered to that Region; the second click gives d61's totals back."""
    part = [r for r in orders if r[2] == region]
    return {"region": region, "card": _f(sum((Decimal(r[5]) for r in part), Decimal(0))),
            "products": {p: (int(q), a) for p, (q, a) in _products(part).items()}, "totals": d61(orders)}


def d63(orders: list[list[str]], product: str = ud.PICK_PRODUCT, threshold: int = 100) -> dict:
    """Product slicer plus page filter Amount > 100: card and the bars per Region."""
    part = [r for r in orders if r[3] == product and Decimal(r[5]) > threshold]
    return {"product": product, "card": _f(sum((Decimal(r[5]) for r in part), Decimal(0))),
            "regions": _sum_by(part, 2, 5), "rows": len(part)}


def d64(orders: list[list[str]]) -> dict:
    """After Save, New, Open the saved file: the same as d63 plus the page shape."""
    return {**d63(orders), "visuals": 5}


def d65(rows: list[list[str]], first: str = "2024-02-01", last: str = "2024-02-29") -> dict:
    """Net = Debit - Credit, Date between the first and last day of the second month (both days included).
    Matrix Account x Sum of Net, the grand total, the card Net Total, and the Group By Account result."""
    lo, hi = date.fromisoformat(first), date.fromisoformat(last)
    kept = [r for r in rows if lo <= date.fromisoformat(r[0]) <= hi]
    net: dict[str, Decimal] = defaultdict(Decimal)
    for r in kept:
        net[r[1]] += Decimal(r[2]) - Decimal(r[3])
    total = sum((Decimal(r[2]) for r in kept), Decimal(0)) - sum((Decimal(r[3]) for r in kept), Decimal(0))
    return {"rows": len(kept), "accounts": {a: _f(v) for a, v in sorted(net.items())}, "total": _f(total),
            "card": _f(total), "group_by": {a: _f(v) for a, v in sorted(net.items())}}


def d66(rows: list[list[str]]) -> dict:
    """Rev per MonthNo and Prev = the previous month's Rev, None (blank) for month 1."""
    rev: dict[int, Decimal] = defaultdict(Decimal)
    for r in rows:
        rev[int(r[0][5:7])] += Decimal(r[1])
    months = sorted(rev)
    prev = {m: (_f(rev[m - 1]) if m - 1 in rev else None) for m in months}
    return {"months": months, "rev": {m: _f(rev[m]) for m in months}, "prev": prev}


def d67(orders: list[list[str]], first: tuple[str, int] = ("East", 2024), second: tuple[str, int] = ("West", 2023)) -> dict:
    """Region and Year slicers: the card for each pick (and Product x Sum of Amount for the first)."""
    def part(pick):
        return [r for r in orders if r[2] == pick[0] and int(r[6][:4]) == pick[1]]
    one, two = part(first), part(second)
    return {"first": first, "second": second,
            "card_first": _f(sum((Decimal(r[5]) for r in one), Decimal(0))),
            "card_second": _f(sum((Decimal(r[5]) for r in two), Decimal(0))),
            "products_first": _sum_by(one, 3, 5)}


def d68(orders: list[list[str]], region: str = "West") -> dict:
    """Drill through from the West bar: the Details table rows and their Sum of Amount."""
    part = [r for r in orders if r[2] == region]
    return {"region": region, "rows": len(part), "sum": _f(sum((Decimal(r[5]) for r in part), Decimal(0))),
            "order_ids": sorted(r[0] for r in part)}


def d69(q1: list[list[str]], q2: list[list[str]], products: list[list[str]]) -> dict:
    """Append Q1 + Q2, merge products on ProductID (Left Outer), Category x Sum of Amount."""
    appended = q1 + q2
    category = {p[0]: p[1] for p in products}
    by_cat: dict[str, Decimal] = defaultdict(Decimal)
    for r in appended:
        by_cat[category[r[0]]] += Decimal(r[2])
    return {"rows": len(appended), "categories": {k: _f(v) for k, v in sorted(by_cat.items())},
            "total": _f(sum((Decimal(r[2]) for r in appended), Decimal(0)))}


def d70(orders: list[list[str]], n: int = 5) -> dict:
    """Top N customers by Sum of Amount, largest first (no ties: user_data guarantees distinct customer totals)."""
    totals = _sum_by(orders, 1, 5)
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    return {"top": ranked[:n], "rows": n, "distinct": len({v for _, v in ranked}) == len(ranked)}
