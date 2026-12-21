"""Seeded synthetic files for the user journeys D59-D70 (UX9.1). Written by code into the run's data folder; nothing from real files.

Rules (so a FAIL is never an open measurement): dot decimals only, no decimal comma, no all-empty column, dates as yyyy-mm-dd,
no Percentage-looking column, no ties in any Top N or sort, every foreign key matches, two decimals at most.
Amounts are written as text with two decimals; the expected values (user_expect.py) sum them with Decimal."""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from daily.data import write_csv

REGIONS = ["East", "West", "North", "South"]
PRODUCTS = ["Gadget", "Widget", "Sprocket", "Gizmo", "Bracket", "Hinge"]
SEGMENTS = ["Retail", "Wholesale", "Online"]
COUNTRIES = ["Aland", "Borduria", "Carpania", "Dorsia"]
CUSTOMER_HEADER = ["CustomerID", "Segment", "Country"]
ORDER_HEADER = ["OrderID", "CustomerID", "Region", "Product", "Qty", "Amount", "OrderDate", "Month"]
MESSY_HEADER = ["OrderId", "Region", "Product", "Amount"]
LEDGER_HEADER = ["Date", "Account", "Debit", "Credit"]
ACCOUNTS = ["Cash", "Rent", "Sales", "Wages", "Utilities", "Travel"]
DAILY_HEADER = ["Date", "Revenue"]
SALES_HEADER = ["ProductID", "Date", "Amount"]
PRODUCT_HEADER = ["ProductID", "Category"]
CATEGORIES = ["Hardware", "Software", "Service"]
PICK_PRODUCT = "Gadget"  # D63: the slicer choice (every Region has a Gadget row above 100)
N_ORDERS = 300


def money(rng: random.Random, low: int = 150, high: int = 60000) -> str:
    return f"{rng.randint(low, high) / 100:.2f}"


def to_dec(text: str) -> Decimal | None:
    return Decimal(text) if text.strip() else None


def customers() -> list[list[str]]:
    return [[f"C{i:03d}", SEGMENTS[i % 3], COUNTRIES[i % 4]] for i in range(1, 21)]


def orders(seed: int = 59) -> list[list[str]]:
    """300 orders over 2023-01-01 .. 2024-12-31. Re-seeds (deterministically) until every customer has a different total
    (no tie in a Top N), every Segment x Year cell and every Region x Product cell has rows, and each Region has a PICK_PRODUCT row above 100."""
    for attempt in range(200):
        rng = random.Random(seed + attempt)
        first = date(2023, 1, 1)
        rows = []
        for i in range(N_ORDERS):
            day = first + timedelta(days=rng.randrange(731))
            qty = rng.randint(1, 9)
            rows.append([str(1000 + i), f"C{rng.randint(1, 20):03d}", rng.choice(REGIONS), rng.choice(PRODUCTS), str(qty),
                         money(rng, 60, 40000), day.isoformat(), day.strftime("%Y-%m")])
        if _orders_ok(rows):
            return rows
    raise RuntimeError("no seed gave clean orders")


def _orders_ok(rows: list[list[str]]) -> bool:
    totals: dict[str, Decimal] = {}
    for r in rows:
        totals[r[1]] = totals.get(r[1], Decimal(0)) + Decimal(r[5])
    if len(totals) != 20 or len(set(totals.values())) != 20:
        return False
    seg = {c[0]: c[1] for c in customers()}
    cells = {(seg[r[1]], r[6][:4]) for r in rows}
    if len(cells) != len(SEGMENTS) * 2:
        return False
    if len({(r[2], r[3]) for r in rows}) != len(REGIONS) * len(PRODUCTS):
        return False
    region_totals = {g: sum(Decimal(r[5]) for r in rows if r[2] == g) for g in REGIONS}
    if len(set(region_totals.values())) != 4:
        return False
    for g in REGIONS:
        if not any(r[2] == g and r[3] == PICK_PRODUCT and Decimal(r[5]) > 100 for r in rows):
            return False
    # D63: some Amount <= 100 rows exist and none equals exactly 100.00 (a strict > filter has no boundary case)
    amounts = [Decimal(r[5]) for r in rows]
    return any(a <= 100 for a in amounts) and Decimal("100.00") not in amounts


def write_customers_csv(path: Path) -> list[list[str]]:
    rows = customers()
    write_csv(path, CUSTOMER_HEADER, rows)
    return rows


def write_orders_csv(path: Path) -> list[list[str]]:
    rows = orders()
    write_csv(path, ORDER_HEADER, rows)
    return rows


def sales_messy(seed: int = 5) -> list[list[str]]:
    """240 data rows: 228 distinct OrderIds + 12 exact duplicates of non-empty rows; 8 of the 228 have an empty Amount.
    Region text has stray spaces and mixed case of East / West / North / South."""
    rng = random.Random(seed)
    variants = {g: [g.lower(), g.upper(), f"  {g.lower()}", f"{g.title()} ", g.title(), f" {g.upper()}  "] for g in REGIONS}
    base = []
    for i in range(228):
        region = rng.choice(REGIONS)
        base.append([str(2000 + i), rng.choice(variants[region]), rng.choice(PRODUCTS), money(rng, 100, 90000)])
    for i in rng.sample(range(228), 8):
        base[i][3] = ""
    full = [i for i, r in enumerate(base) if r[3]]
    rows = list(base)
    for i in rng.sample(full, 12):
        rows.append(list(base[i]))
    rng.shuffle(rows)
    return rows


def write_sales_messy_csv(path: Path) -> list[list[str]]:
    rows = sales_messy()
    write_csv(path, MESSY_HEADER, rows)
    return rows


def ledger(seed: int = 11) -> list[list[str]]:
    """January-March 2024, six accounts, Debit and Credit always filled (0.00 on the idle side). Rows sit on the boundaries
    01-31, 02-01, 02-29 and 03-01 so a Between filter on February is tested at both ends."""
    rng = random.Random(seed)
    rows: list[list[str]] = []
    start = date(2024, 1, 1)
    for i in range(120):
        day = start + timedelta(days=rng.randrange(91))
        amount = money(rng, 1000, 90000)
        debit, credit = (amount, "0.00") if rng.random() < 0.5 else ("0.00", amount)
        rows.append([day.isoformat(), ACCOUNTS[i % 6], debit, credit])
    for day in ("2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01"):
        for account in ACCOUNTS[:2]:
            rows.append([day, account, money(rng, 1000, 90000), money(rng, 1000, 90000)])
    rng.shuffle(rows)
    return rows


def write_ledger_csv(path: Path) -> list[list[str]]:
    rows = ledger()
    write_csv(path, LEDGER_HEADER, rows)
    return rows


def sales_daily(seed: int = 21) -> list[list[str]]:
    """90 days from 2024-01-01 (2024-01-01 .. 2024-03-30), one revenue per day."""
    rng = random.Random(seed)
    return [[(date(2024, 1, 1) + timedelta(days=i)).isoformat(), money(rng, 5000, 90000)] for i in range(90)]


def write_sales_daily_csv(path: Path) -> list[list[str]]:
    rows = sales_daily()
    write_csv(path, DAILY_HEADER, rows)
    return rows


def products() -> list[list[str]]:
    return [[f"PR{i:02d}", CATEGORIES[i % 3]] for i in range(1, 9)]


def quarter_sales(quarter: int, seed: int = 31) -> list[list[str]]:
    """Q1 (40 rows, Jan-Mar) or Q2 (50 rows, Apr-Jun) 2024; every ProductID exists in products()."""
    rng = random.Random(seed + quarter)
    first, count = (date(2024, 1, 1), 40) if quarter == 1 else (date(2024, 4, 1), 50)
    return [[f"PR{rng.randint(1, 8):02d}", (first + timedelta(days=rng.randrange(91))).isoformat(), money(rng, 500, 50000)]
            for _ in range(count)]


def write_append_merge_files(folder: Path) -> dict[str, list[list[str]]]:
    q1, q2 = quarter_sales(1), quarter_sales(2)
    write_csv(folder / "sales_q1.csv", SALES_HEADER, q1)
    write_csv(folder / "sales_q2.csv", SALES_HEADER, q2)
    write_csv(folder / "products.csv", PRODUCT_HEADER, products())
    return {"q1": q1, "q2": q2, "products": products()}
