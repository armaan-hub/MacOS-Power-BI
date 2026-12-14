"""Synthetic data for the journeys, written into a temp folder. Fixed seeds; names are Region A..D, Product P1..P6,
Channel C1..C3 and nothing from real files."""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

SALES_HEADER = ["Region", "Product", "Channel", "OrderDate", "Units", "Sales", "Cost"]


def sales_rows(seed: int = 20260) -> list[dict[str, str]]:
    rng = random.Random(seed)
    start = date(2024, 1, 1)
    rows = []
    for _ in range(240):
        rows.append({
            "Region": f"Region {rng.choice('ABCD')}",
            "Product": f"P{rng.randint(1, 6)}",
            "Channel": f"C{rng.randint(1, 3)}",
            "OrderDate": (start + timedelta(days=rng.randrange(730))).isoformat(),
            "Units": str(rng.randint(1, 60)),
            "Sales": f"{rng.uniform(-150, 1500):.2f}",
            "Cost": f"{rng.uniform(40, 900):.2f}",
        })
    return rows


def write_sales_csv(path: Path) -> list[dict[str, str]]:
    rows = sales_rows()
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SALES_HEADER)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def write_multi_sheet_xlsx(path: Path) -> dict[str, list[list]]:
    """Sheet Sales (header row 1), Costs (a title row above the header), Targets (header row 1)."""
    import openpyxl

    sales = [["Region", "Product", "Units", "Sales"]]
    sales += [[f"Region {'ABCD'[i % 4]}", f"P{i % 6 + 1}", i % 9 + 1, round(i * 3.5, 2)] for i in range(20)]
    costs = [["Costs by region"], [], ["Region", "Cost"]]
    costs += [[f"Region {letter}", 10 + i] for i, letter in enumerate("ABCD")]
    targets = [["Region", "Target"]]
    targets += [[f"Region {letter}", 100 * (i + 1)] for i, letter in enumerate("ABCD")]
    book = openpyxl.Workbook()
    book.active.title = "Sales"
    for row in sales:
        book.active.append(row)
    for name, data in (("Costs", costs), ("Targets", targets)):
        sheet = book.create_sheet(name)
        for row in data:
            sheet.append(row)
    book.save(path)
    return {"Sales": sales, "Costs": costs, "Targets": targets}


ORDERS_HEADER = ["Name", "Amount", "Day", "Region", "Pair"]
ORDERS_ROWS = [
    [" alpha ", "10", "2024-01-03", "Region A", "one|1"],
    ["Beta", "20", "2024-01-04", "Region B", "two|2"],
    ["gamma ", "", "2024-01-05", "Region A", "three|3"],
    ["Beta", "20", "2024-01-04", "Region B", "two|2"],
    ["delta", "40", "2024-02-01", "Region C", "four|4"],
    ["epsilon", "50", "", "Region C", "five|5"],
    ["zeta", "60", "2024-03-09", "Region A", "six|6"],
    ["eta", "70", "2024-03-10", "Region B", "seven|7"],
]


def write_orders_csv(path: Path) -> list[list[str]]:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(ORDERS_HEADER)
        writer.writerows(ORDERS_ROWS)
    return ORDERS_ROWS
