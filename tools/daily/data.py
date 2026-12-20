"""Synthetic files of the daily journeys, written by code into the journey's temp folder. Fixed seeds; names are
Region A..D, P1..P6, Cust 01..20; nothing from real files. Expected values are computed here in plain Python."""

from __future__ import annotations

import csv
import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

REGIONS = ["Region A", "Region B", "Region C", "Region D"]
ORDER_HEADER = ["OrderId", "CustomerId", "Region", "Product", "Qty", "Price", "Amount", "OrderDate"]


def orders(n: int = 200, seed: int = 7, start_id: int = 1) -> list[list[str]]:
    rng = random.Random(seed)
    first = date(2024, 1, 1)
    rows = []
    for i in range(n):
        qty, price = rng.randint(1, 9), rng.randint(5, 60)
        rows.append([str(start_id + i), f"C{rng.randint(1, 20):03d}", rng.choice(REGIONS), f"P{rng.randint(1, 6)}",
                     str(qty), str(price), str(qty * price), (first + timedelta(days=rng.randrange(366))).isoformat()])
    return rows


def write_csv(path: Path, header: list[str], rows: list[list[str]], delimiter: str = ",", encoding: str = "utf-8") -> Path:
    with path.open("w", newline="", encoding=encoding) as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def write_orders_csv(path: Path, n: int = 200) -> list[list[str]]:
    rows = orders(n)
    write_csv(path, ORDER_HEADER, rows)
    return rows


def col(rows: list[list[str]], name: str, header: list[str] = ORDER_HEADER) -> list[str]:
    index = header.index(name)
    return [row[index] for row in rows]


def sum_by(rows: list[list[str]], key: str, value: str, header: list[str] = ORDER_HEADER) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        k = row[header.index(key)]
        out[k] = out.get(k, 0) + int(row[header.index(value)])
    return out


def customers() -> tuple[list[str], list[list[str]]]:
    segments = ["Retail", "Wholesale", "Online"]
    return ["CustomerId", "CustomerName", "Segment"], [[f"C{i:03d}", f"Cust {i:02d}", segments[i % 3]] for i in range(1, 21)]


def write_semicolon_bom_csv(path: Path) -> list[list[str]]:
    rows = [[f"Item {i}", str(i * 10), f"2024-03-{i:02d}"] for i in range(1, 9)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["Item", "Amount", "Day"])
        writer.writerows(rows)
    return rows


def write_title_block_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    """Two title lines above the header row."""
    header = ["Item", "Qty"]
    rows = [[f"Item {i}", str(i)] for i in range(1, 7)]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Quarterly report", ""])
        writer.writerow(["Prepared by script", ""])
        writer.writerow(header)
        writer.writerows(rows)
    return header, rows


def write_xlsx_two_sheets_and_table(path: Path) -> dict:
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table

    book = openpyxl.Workbook()
    one = book.active
    one.title = "Alpha"
    one.append(["Key", "Value"])
    for i in range(1, 8):
        one.append([f"K{i}", i * 3])
    two = book.create_sheet("Beta")
    two.append(["Code", "Score"])
    for i in range(1, 5):
        two.append([f"Z{i}", i * 11])
    third = book.create_sheet("Tabbed")
    third.append(["Pad", "Pad2"])
    third.append(["x", "y"])
    third["E3"], third["F3"] = "TName", "TQty"
    for i in range(1, 6):
        third.cell(row=3 + i, column=5, value=f"T{i}")
        third.cell(row=3 + i, column=6, value=i * 7)
    third.add_table(Table(displayName="Facts", ref="E3:F8"))
    book.defined_names["Totals"] = DefinedName("Totals", attr_text="Alpha!$A$1:$B$8")
    book.save(path)
    return {"Alpha": (2, 7), "Beta": (2, 4), "Facts": (["TName", "TQty"], 5)}


def write_folder_of_csvs(folder: Path) -> list[list[str]]:
    folder.mkdir(parents=True, exist_ok=True)
    allrows: list[list[str]] = []
    for index, count in enumerate((5, 7, 4), start=1):
        rows = [[f"F{index}-{i}", str(index * 100 + i)] for i in range(1, count + 1)]
        write_csv(folder / f"part{index}.csv", ["Ref", "Value"], rows)
        allrows += rows
    return allrows


def write_nested_json(path: Path) -> list[dict]:
    records = [{"id": i, "name": f"Rec {i}", "info": {"city": f"Town {i}", "score": i * 5}} for i in range(1, 7)]
    path.write_text(json.dumps(records), encoding="utf-8")
    return records


def write_xml_attrs(path: Path) -> list[dict]:
    items = [{"id": str(i), "kind": f"K{i % 2}", "qty": str(i * 4)} for i in range(1, 7)]
    body = "".join(f'<item id="{r["id"]}" kind="{r["kind"]}"><qty>{r["qty"]}</qty></item>' for r in items)
    path.write_text(f"<?xml version=\"1.0\"?><root>{body}</root>", encoding="utf-8")
    return items


def write_sqlite(path: Path) -> dict[str, int]:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t_orders (id INTEGER, amount INTEGER)")
    con.executemany("INSERT INTO t_orders VALUES (?,?)", [(i, i * 2) for i in range(1, 13)])
    con.execute("CREATE TABLE t_people (pid INTEGER, label TEXT)")
    con.executemany("INSERT INTO t_people VALUES (?,?)", [(i, f"Person {i}") for i in range(1, 6)])
    con.commit()
    con.close()
    return {"t_orders": 12, "t_people": 5}


def write_month_columns_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    header = ["Item", "Jan", "Feb", "Mar"]
    rows = [[f"Item {i}", str(i), str(i * 2), str(i * 3)] for i in range(1, 6)]
    write_csv(path, header, rows)
    return header, rows
