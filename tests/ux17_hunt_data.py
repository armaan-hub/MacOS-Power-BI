"""UX17.5: the synthetic data of the two UX17 hunts (generator logic of the hunt data scripts), fixed seeds, fewer rows."""

from __future__ import annotations

import csv
import datetime as dt
import random
from pathlib import Path

PQ_HEADERS = ["Id", "Date", "Region", "Product", "Amount", "Amount", "Qty", "PriceText", "Flag", "Code", "Notes", "Start",
              "Elapsed", ""]
WORDS = ["alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "theta", "north", "south", "late", "early"]
# Row 1 is written by hand: every cell is filled and distinct (Use First Row as Headers takes them as names) and Region keeps a
# leading space (OI-331).
PQ_FIRST_ROW = [1001, "2026-03-07", " east", "Widget A;Blue;Large", 1234.5, 6, 11, "3.50", "TRUE", "plain-0",
                "say banana split", "08:30:00", "0.01:30:00", "x"]


def pq_rows(n: int = 40, seed: int = 1717) -> list[list[object]]:
    """The mess of the UX17.1 generator in small: blank cells, spaces, mixed case, a split-able product, text in number columns.
    The Date column is kept clean ISO here so that the date command has a value to check on every row."""
    rng = random.Random(seed)
    rows: list[list[object]] = [list(PQ_FIRST_ROW)]
    for i in range(1, n):
        rows.append([
            rng.randint(1, n),
            f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            rng.choice(["East", " east", "WEST ", "North", "south", None]),
            rng.choice([f"P-{rng.randint(1, 12):02d}", "Widget A;Blue;Large", "RedWidget42"]),
            rng.choice([round(rng.uniform(10, 5000), 2), None, "n/a", "$1,234.50"]),
            rng.randint(0, 20),
            rng.randint(-5, 50),
            f"{rng.randint(1, 99)}.{rng.randint(0, 99):02d}",
            rng.choice(["TRUE", "FALSE", "yes", "no", None]),
            f"plain-{rng.randint(1, 999)}",
            " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 8))),
            f"{rng.randint(6, 18):02d}:{rng.choice([0, 15, 30, 45]):02d}:00",
            f"0.{rng.randint(0, 9):02d}:{rng.randint(0, 59):02d}:00",
            None,
        ])
    for i in (3, 4, 9):  # blank whole numbers in the second Amount: Changed Type makes them null, so Fill Down has work to do
        rows[i][5] = None
    return rows


def write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows([["" if v is None else v for v in row] for row in rows])


CATS = ["Bikes", "Clothing", "Components", "Accessories", "Services", "Parts"]
COUNTRIES = {"France": (46.2, 2.2), "Germany": (51.1, 10.4), "India": (21.0, 78.9), "Japan": (36.2, 138.3),
             "Brazil": (-10.3, -53.1), "Canada": (56.1, -106.3), "Australia": (-25.3, 133.8), "Egypt": (26.8, 30.8)}
CHART_COLS = ["Category", "SubCategory", "Date", "Value1", "Value2", "Share", "Country", "Lat", "Lon", "Label", "Flag"]


def write_chart_data(folder: Path, n: int = 300, seed: int = 1718) -> dict[str, list[dict[str, str]]]:
    """charts.csv and many_500.csv (500 categories) as the UX17.2 generator writes them; returns the rows as the CSV text."""
    rnd = random.Random(seed)
    start = dt.date(2025, 1, 1)
    days = (dt.date(2026, 12, 31) - start).days

    def row(cat: str | None = None) -> list[str]:
        ci = rnd.randrange(len(CATS))
        category = CATS[ci] if cat is None else cat
        if cat is None and rnd.random() < 0.05:
            category = ""
        sub = f"{CATS[ci][:4]}-{rnd.randrange(4) + 1}"
        day = start + dt.timedelta(days=rnd.randint(0, days))
        v1 = "" if rnd.random() < 0.05 else f"{rnd.uniform(1, 1000):.2f}"
        u = rnd.random()
        v2 = f"{-rnd.uniform(1, 500):.2f}" if u < 0.333 else "0.00" if u < 0.38 else f"{rnd.uniform(1, 500):.2f}"
        country = rnd.choice(list(COUNTRIES))
        lat, lon = COUNTRIES[country]
        label = " ".join(rnd.choice(["alpha", "beta", "unit", "item"]) for _ in range(rnd.randint(1, 4)))
        flag = rnd.choice(["true", "true", "false", "false", ""])
        return [category, sub, day.isoformat(), v1, v2, f"{rnd.random():.4f}", country, f"{lat}", f"{lon}", label, flag]

    names = [f"Cat{i:03d}" for i in range(500)]
    files = {"charts.csv": [row() for _ in range(n)], "many_500.csv": [row(names[i % 500]) for i in range(1000)]}
    for name, rows in files.items():
        write_csv(folder / name, CHART_COLS, rows)
    return {name: [dict(zip(CHART_COLS, r)) for r in rows] for name, rows in files.items()}
