"""Seeded synthetic files for the user journeys D71-D82 (UX10.1). Written by code into the run's data folder; nothing from real files.

Rules (so a FAIL is never an open measurement): dot decimals, no all-empty column, no blank cells, dates as yyyy-mm-dd,
no Percentage-looking column, no ties in any sort, every foreign key matches, at most 2 decimals."""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

from daily.data import write_csv
from daily.user_data import CATEGORIES, PRODUCTS, REGIONS, customers, CUSTOMER_HEADER

CITIES = ["Lakeside", "Hillford", "Stonebay", "Elmcross", "Ashport"]
LANDS = ["Aland", "Borduria", "Carpania"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
BUDGET_ACCOUNTS = ["Cash", "Rent", "Sales", "Wages", "Utilities", "Travel", "Repairs", "Insurance"]
STORES = ["S01", "S02", "S03", "S04", "S05", "S06"]
PEOPLE = ["Avery", "Blake", "Casey", "Devon", "Emery", "Finley", "Gray", "Harper"]
BIG_ROWS = 100_000


def cents(value: int) -> str:
    return f"{value / 100:.2f}"


def _write(path: Path, header: list[str], rows: list[list[str]]) -> list[list[str]]:
    write_csv(path, header, rows)
    return rows


PLACES_HEADER = ["OrderID", "Place", "Amount"]


def places() -> list[list[str]]:
    rng = random.Random(71)
    return [[str(1000 + i), f"{rng.choice(CITIES)}-{rng.choice(LANDS)}", cents(rng.randint(500, 40000))] for i in range(180)]


BUDGET_HEADER = ["Account"] + MONTHS[:6]
METRICS_HEADER = ["Store", "Week", "Metric", "Value"]


def budget() -> list[list[str]]:
    rng = random.Random(72)
    return [[a] + [str(rng.randint(100, 9000)) for _ in range(6)] for a in BUDGET_ACCOUNTS]


def metrics() -> list[list[str]]:
    rng = random.Random(720)
    return [[s, f"W{w}", m, str(rng.randint(10, 500))] for s in STORES for w in range(1, 6) for m in ("Units", "Revenue")]


INVOICE_HEADER = ["InvoiceID", "Amount", "Qty"]


def invoices() -> list[list[str]]:
    rng = random.Random(73)
    rows = [[str(5000 + i), cents(rng.randint(100, 30000)), str(rng.randint(1, 20))] for i in range(120)]
    picks = rng.sample(range(120), 14)
    for n, i in enumerate(picks[:9]):
        rows[i][1] = "n/a" if n % 2 == 0 else "tbc"
    for i in picks[9:]:
        rows[i][2] = "?"
    return rows


STAR_CUSTOMER_HEADER = CUSTOMER_HEADER
STAR_PRODUCT_HEADER = ["ProductID", "Category"]
STAR_ORDER_HEADER = ["OrderID", "CustomerID", "ProductID", "Qty", "Amount"]


def star_products() -> list[list[str]]:
    return [[f"P{i:02d}", CATEGORIES[i % 3]] for i in range(1, 13)]


def star_orders() -> list[list[str]]:
    rng = random.Random(74)
    return [[str(2000 + i), f"C{rng.randint(1, 20):03d}", f"P{rng.randint(1, 12):02d}", str(rng.randint(1, 9)),
             cents(rng.randint(100, 20000))] for i in range(400)]


ACCOUNT_HEADER = ["AccountID", "Balance"]
PEOPLE_HEADER = ["PersonID", "Name"]
BRIDGE_HEADER = ["PersonID", "AccountID"]


def accounts() -> list[list[str]]:
    rng = random.Random(75)
    return [[f"A{i:02d}", cents(rng.randint(10000, 500000))] for i in range(1, 13)]


def people() -> list[list[str]]:
    return [[f"H{i}", name] for i, name in enumerate(PEOPLE, 1)]


def bridge() -> list[list[str]]:
    """20 pairs: every account one owner (round robin over the people), plus 8 second owners (joint accounts)."""
    owners = [(f"H{(i - 1) % 8 + 1}", f"A{i:02d}") for i in range(1, 13)]
    joint = [(f"H{(i + 2) % 8 + 1}", f"A{i:02d}") for i in range(1, 9)]
    return [list(p) for p in owners + joint]


SHIPMENT_HEADER = ["OrderID", "OrderDate", "ShipDate", "Amount"]


def shipments() -> list[list[str]]:
    rng = random.Random(76)
    rows = []
    for i in range(200):
        ordered = date(2024, 1, 1) + timedelta(days=rng.randrange(365))  # up to 30 Dec, so every month has orders
        shipped = ordered + timedelta(days=rng.randint(1, min(40, (date(2024, 12, 31) - ordered).days)))  # same year
        rows.append([str(3000 + i), ordered.isoformat(), shipped.isoformat(), cents(rng.randint(500, 50000))])
    return rows


YEARS_HEADER = ["Date", "Revenue"]


def two_years() -> list[list[str]]:
    rng = random.Random(77)
    first, last = date(2023, 1, 1), date(2024, 12, 31)
    return [[(first + timedelta(days=i)).isoformat(), cents(rng.randint(1000, 90000))] for i in range((last - first).days + 1)]


MONTHLY_HEADER = ["OrderID", "MonthName", "MonthNo", "Region", "Amount"]


def month_orders() -> list[list[str]]:
    rng = random.Random(78)
    rows = []
    for i in range(240):
        m = rng.randrange(12) if i >= 12 else i  # every month has a row
        rows.append([str(4000 + i), MONTHS[m], str(m + 1), REGIONS[rng.randrange(4)], cents(rng.randint(100, 20000))])
    return rows


BIG_HEADER = ["OrderID", "Date", "Region", "Product", "Channel", "Qty", "Price", "Amount"]


def big() -> list[list[str]]:
    rng = random.Random(82)
    days = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(366)]
    rows = []
    for i in range(BIG_ROWS):
        qty, price = rng.randint(1, 12), rng.randint(50, 900)
        rows.append([str(100000 + i), rng.choice(days), rng.choice(REGIONS), rng.choice(PRODUCTS),
                     rng.choice(["Web", "Shop", "Phone"]), str(qty), cents(price), cents(qty * price)])
    return rows


def write_places(path: Path) -> list[list[str]]:
    return _write(path, PLACES_HEADER, places())


def write_budget(path: Path) -> list[list[str]]:
    return _write(path, BUDGET_HEADER, budget())


def write_metrics(path: Path) -> list[list[str]]:
    return _write(path, METRICS_HEADER, metrics())


def write_invoices(path: Path) -> list[list[str]]:
    return _write(path, INVOICE_HEADER, invoices())


def write_star(folder: Path) -> dict[str, list[list[str]]]:
    return {"customers": _write(folder / "customers.csv", STAR_CUSTOMER_HEADER, customers()),
            "products": _write(folder / "products.csv", STAR_PRODUCT_HEADER, star_products()),
            "orders2": _write(folder / "orders2.csv", STAR_ORDER_HEADER, star_orders())}


def write_bridge(folder: Path) -> dict[str, list[list[str]]]:
    return {"accounts": _write(folder / "accounts.csv", ACCOUNT_HEADER, accounts()),
            "people": _write(folder / "people.csv", PEOPLE_HEADER, people()),
            "bridge": _write(folder / "bridge.csv", BRIDGE_HEADER, bridge())}


def write_shipments(path: Path) -> list[list[str]]:
    return _write(path, SHIPMENT_HEADER, shipments())


def write_two_years(path: Path) -> list[list[str]]:
    return _write(path, YEARS_HEADER, two_years())


def write_month_orders(path: Path) -> list[list[str]]:
    return _write(path, MONTHLY_HEADER, month_orders())


def write_big(path: Path) -> list[list[str]]:
    return _write(path, BIG_HEADER, big())
