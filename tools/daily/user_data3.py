"""Seeded synthetic files for the large journeys D83-D93 (UX11.1). Written by code into the run's data folder; nothing from real files.

Rules (as UX10.1): dot decimals, no blank cell, dates as yyyy-mm-dd, every foreign key matches, no case variants of a name,
money has at most 2 decimals, every Wait is a multiple of 6 hours (an exact quarter of a day)."""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator

SALES_ROWS = 100_000
SALES_1M_ROWS = 1_000_000
CUSTOMERS = 500
FIRST_CUSTOMER = 1000

REGIONS = ["North", "South", "East", "West", "Central"]
PRODUCTS = ["Anvil", "Beacon", "Compass", "Dynamo", "Easel", "Funnel", "Gasket", "Hammer", "Inkwell", "Jigsaw", "Kettle", "Lantern"]
CHANNELS = ["Online", "Retail", "Partner"]
SEGMENTS = ["Consumer", "Business", "Public"]
COUNTRIES = ["Aland", "Borduria", "Carpania", "Dorvik", "Elbonia", "Florin"]
CITY_POINTS = [  # one (latitude, longitude) pair per city, spread so the 20 bubbles do not overlap
    ("Ashport", "51.50", "-0.12"), ("Brookmere", "48.85", "2.35"), ("Cliffden", "40.42", "-3.70"), ("Dunmore", "41.90", "12.50"),
    ("Elmcross", "52.52", "13.40"), ("Fairholt", "59.33", "18.07"), ("Glenrock", "55.75", "37.62"), ("Hillford", "30.04", "31.24"),
    ("Ironvale", "25.20", "55.27"), ("Juniper", "19.08", "72.88"), ("Kingsbay", "13.75", "100.50"), ("Lakeside", "1.35", "103.82"),
    ("Millbrook", "35.68", "139.69"), ("Northgate", "-33.87", "151.21"), ("Oakridge", "-1.29", "36.82"), ("Pinehurst", "-26.20", "28.05"),
    ("Quarrytown", "-34.60", "-58.38"), ("Redfield", "4.71", "-74.07"), ("Stonebay", "19.43", "-99.13"), ("Thornby", "43.65", "-79.38"),
]
CITIES = [c[0] for c in CITY_POINTS]

SALES_HEADER = ["OrderID", "Date", "Region", "Product", "Channel", "CustomerID", "City", "Lat", "Long", "Qty", "Price", "Amount", "Wait"]
CUSTOMER_HEADER = ["CustomerID", "Segment", "Country"]
SALES_1M_HEADER = ["OrderID", "Date", "Region", "Product", "Channel", "Qty", "Amount"]

_DAYS = [(date(2023, 1, 1) + timedelta(days=i)).isoformat() for i in range(731)]


def money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def wait_text(quarters: int) -> str:
    """`d.hh:mm:ss` of a whole number of quarter days."""
    return f"{quarters // 4}.{(quarters % 4) * 6:02d}:00:00"


def sales(n: int = SALES_ROWS) -> list[list[str]]:
    rng = random.Random(83)
    rows = []
    for i in range(n):
        city, lat, long = rng.choice(CITY_POINTS)
        qty, price = rng.randint(1, 9), rng.randint(100, 99_900)
        rows.append([str(100_000 + i), rng.choice(_DAYS), rng.choice(REGIONS), rng.choice(PRODUCTS), rng.choice(CHANNELS),
                     str(FIRST_CUSTOMER + rng.randrange(CUSTOMERS)), city, lat, long, str(qty), money(price), money(qty * price),
                     wait_text(rng.randint(1, 40))])
    return rows


def customers() -> list[list[str]]:
    rng = random.Random(90)
    return [[str(FIRST_CUSTOMER + i), rng.choice(SEGMENTS), rng.choice(COUNTRIES)] for i in range(CUSTOMERS)]


def sales_1m_rows(n: int = SALES_1M_ROWS) -> Iterator[list[str]]:
    """The rows of sales_1m.csv, one at a time (the file is streamed, never held in memory)."""
    rng = random.Random(92)
    for i in range(n):
        qty, price = rng.randint(1, 9), rng.randint(100, 99_900)
        yield [str(1_000_000 + i), rng.choice(_DAYS), rng.choice(REGIONS), rng.choice(PRODUCTS), rng.choice(CHANNELS),
               str(qty), money(qty * price)]


def _write(path: Path, header: list[str], rows) -> None:
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def write_sales(path: Path, n: int = SALES_ROWS) -> list[list[str]]:
    rows = sales(n)
    _write(path, SALES_HEADER, rows)
    return rows


def write_customers(path: Path) -> list[list[str]]:
    rows = customers()
    _write(path, CUSTOMER_HEADER, rows)
    return rows


def write_sales_1m(path: Path, n: int = SALES_1M_ROWS) -> Path:
    _write(path, SALES_1M_HEADER, sales_1m_rows(n))
    return Path(path)
