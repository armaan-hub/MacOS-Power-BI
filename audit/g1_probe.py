"""Kept S3.2 G1 probe: 14 DAX measures on a synthetic 150,000-row table through route_measure.

Not a pytest; run with:
    QT_QPA_PLATFORM=offscreen PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python3 audit/g1_probe.py
"""

from __future__ import annotations

import csv
import random
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from analytics_studio import file_import, transformations
from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file
from analytics_studio.measures import evaluate_measures, normalize_measure
from analytics_studio.store import ProjectStore, import_csv_to_store
from analytics_studio.store.dax_route import (
    BACKGROUND_BUDGET_S,
    RouteRefusal,
    StoreAnswer,
    route_measure,
)

ROWS = 150_000
EXPECTED_REFUSED = frozenset({"TOTALYTD"})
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


def _values_match(store_val: Any, engine_val: Any) -> bool:
    """Compare store and engine values by both exact value and Python type."""
    if type(store_val) is not type(engine_val):
        return False
    if isinstance(store_val, Decimal):
        if store_val.is_nan() or engine_val.is_nan():
            return store_val.is_nan() and engine_val.is_nan() and store_val.is_signed() == engine_val.is_signed()
        return store_val == engine_val and (
            not store_val.is_zero() or store_val.is_signed() == engine_val.is_signed()
        )
    return store_val == engine_val


def _evaluate_in_memory(
    csv_path: Path, appdata_dir: Path, measures_to_eval: list[tuple[str, str]]
) -> dict[str, Any]:
    """Load the synthetic CSV through the controller's in-memory twin path and evaluate measures."""
    if not measures_to_eval:
        return {}
    QApplication.instance() or QApplication(["g1_probe"])
    twin = StudioController()
    twin._effective_app_data_dir = lambda: str(appdata_dir)  # type: ignore[method-assign]
    errors: list[str] = []
    with patch.object(file_import, "MAX_DATA_ROWS", 1_000_000), \
            patch.object(file_import, "MAX_SOURCE_BYTES", 1024 * 1024 * 1024), \
            patch.object(file_import, "MAX_CELLS", 100_000_000), \
            patch.object(transformations, "MAX_DATA_ROWS", 1_000_000), \
            patch.object(transformations, "MAX_CELLS", 100_000_000), \
            patch.object(QMessageBox, "critical", lambda *args: errors.append(str(args[2]))):
        candidate = parse_file(csv_path)
        imported = twin._commit_import(csv_path, candidate)
    if not imported:
        raise RuntimeError(f"In-memory twin import failed: {errors}")
    aid = twin._active_model_table_id()
    loaded = twin._loaded_candidates[twin._active_source_id]
    mlist = [normalize_measure(label, expr, home_table_id=aid) for label, expr in measures_to_eval]
    return evaluate_measures(
        mlist,
        loaded.rows,
        loaded.headers,
        twin._active_model_table_name(),
        measure_names=[label for label, _ in measures_to_eval],
        table_context=twin._measure_table_context(),
        relationships=[],
        filter_table_ids=set(),
        active_table_id=aid,
    )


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
            results: list[tuple[str, str, float, Any]] = []
            for label, expr in MEASURES:
                t0 = time.perf_counter()
                out = route_measure(project, expr, project_store=ps, budget_s=BACKGROUND_BUDGET_S)
                dt = time.perf_counter() - t0
                results.append((label, expr, dt, out))

            answered_items = [
                (label, expr) for label, expr, _dt, out in results if isinstance(out, StoreAnswer)
            ]
            engine_values = _evaluate_in_memory(csv_path, base / "appdata_twin", answered_items)

            answered = 0
            refused = 0
            failed = False
            for label, _expr, dt, out in results:
                if dt > BACKGROUND_BUDGET_S:
                    failed = True
                if isinstance(out, StoreAnswer):
                    answered += 1
                    eng_val = engine_values[label]
                    matched = _values_match(out.value, eng_val)
                    if not matched:
                        failed = True
                    tag = "same" if matched else "DIFFERS"
                    print(
                        f"answered | {label:24s} | {dt:.4f}s | {tag:7s} | "
                        f"store={out.value!r} ({type(out.value).__name__}) | "
                        f"engine={eng_val!r} ({type(eng_val).__name__})"
                    )
                elif isinstance(out, RouteRefusal):
                    refused += 1
                    if label not in EXPECTED_REFUSED:
                        failed = True
                    print(f"refused  | {label:24s} | {dt:.4f}s | {out.reason}")
                else:
                    failed = True
                    print(f"unknown  | {label:24s} | {dt:.4f}s | {out!r}")
            print(f"total: {answered} answered, {refused} refused ({ROWS} rows)")
            return 1 if failed else 0
        finally:
            ps.close()


if __name__ == "__main__":
    raise SystemExit(main())
