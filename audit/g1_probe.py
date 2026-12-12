"""Kept S3.2 G1 probe: 14 DAX measures on a synthetic 150,000-row table through route_measure.

Not a pytest; run with:
    QT_QPA_PLATFORM=offscreen PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python3 audit/g1_probe.py
"""

from __future__ import annotations

import csv
import random
import tempfile
import time
from pathlib import Path
from typing import Any

from analytics_studio.store import ProjectStore, import_csv_to_store
from analytics_studio.store.dax_route import RouteRefusal, StoreAnswer, route_measure

ROWS = 150_000
TYPES = {
    "id": "text",
    "region": "text",
    "qty": "whole_number",
    "amt": "decimal_number",
    "order_date": "date",
}

MEASURES: list[tuple[str, str]] = [
    ("SUM", "SUM(Sales[amt])"),
    ("COUNTROWS", "COUNTROWS(Sales)"),
    ("AVERAGE", "AVERAGE(Sales[amt])"),
    ("DISTINCTCOUNT", "DISTINCTCOUNT(Sales[region])"),
    ("DIVIDE", "DIVIDE(SUM(Sales[amt]), SUM(Sales[qty]))"),
    ("MAX", "MAX(Sales[qty])"),
    ("CALCULATE simple filter", 'CALCULATE(SUM(Sales[amt]), Sales[region] = "East")'),
    ("SUMX", "SUMX(Sales, Sales[qty] * Sales[amt])"),
    ("IF", "IF(SUM(Sales[qty]) > 0, DIVIDE(SUM(Sales[amt]), SUM(Sales[qty])), 0)"),
    ("ALL", "CALCULATE(SUM(Sales[amt]), ALL(Sales))"),
    ("VAR/RETURN", "VAR total = SUM(Sales[amt]) VAR cnt = COUNTROWS(Sales) RETURN DIVIDE(total, cnt)"),
    ("MEDIAN", "MEDIAN(Sales[amt])"),
    ("TOTALYTD", "TOTALYTD(SUM(Sales[amt]), Sales[order_date])"),
    ("COUNTROWS(FILTER)", "COUNTROWS(FILTER(Sales, Sales[qty] > 5))"),
]


def _write_synthetic_csv(csv_path: Path, rows: int = ROWS, seed: int = 17) -> None:
    rnd = random.Random(seed)
    regions = ("East", "West", "North", "South")
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(TYPES))
        for i in range(1, rows + 1):
            region = "" if i % 50 == 0 else regions[rnd.randrange(len(regions))]
            qty = "" if i % 25 == 0 else str(rnd.randrange(1, 20))
            amt = "" if i % 20 == 0 else f"{rnd.randrange(100, 50000) / 100:.2f}"
            day = f"{2024 + (i % 3)}-{1 + (i % 12):02d}-{1 + (i % 28):02d}"
            writer.writerow([f"R{i}", region, qty, amt, day])


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g1_probe_") as tmp:
        base = Path(tmp)
        csv_path = base / "sales.csv"
        _write_synthetic_csv(csv_path)
        ps = ProjectStore.open(str(base / "sales.npa.data"))
        try:
            import_csv_to_store(ps.store, "sales_csv", csv_path, {})
            project: dict[str, Any] = {
                "model": {
                    "tables": [{"id": "s1", "source_id": "s1", "name": "Sales", "column_types": dict(TYPES)}],
                    "measures": [{"name": label, "expression": expr} for label, expr in MEASURES],
                    "relationships": [],
                },
                "data_sources": [{"id": "s1", "kind": "csv", "store": {"table": "sales_csv"}}],
            }
            answered = 0
            refused = 0
            for label, expr in MEASURES:
                t0 = time.perf_counter()
                out = route_measure(project, expr, project_store=ps)
                dt = time.perf_counter() - t0
                if isinstance(out, StoreAnswer):
                    answered += 1
                    print(f"answered | {label:24s} | {dt:.4f}s | {out.value}")
                elif isinstance(out, RouteRefusal):
                    refused += 1
                    print(f"refused  | {label:24s} | {dt:.4f}s | {out.reason}")
            print(f"total: {answered} answered, {refused} refused ({ROWS} rows)")
            return 0
        finally:
            ps.close()


if __name__ == "__main__":
    raise SystemExit(main())
