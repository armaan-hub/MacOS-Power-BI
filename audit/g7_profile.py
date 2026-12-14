"""G7/S3.6 step 1: time measure creation and visual add on a 5,000-row table, with cProfile hot spots.

Run: QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 audit/g7_profile.py
Writes audit/g7_profile_result.md. No app code is changed.
"""

from __future__ import annotations

import cProfile
import io
import os
import pstats
import random
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from analytics_studio.controller import StudioController
from analytics_studio.file_import import parse_file

RUNS = 3
ROWS = 5000
MEASURES = 50
VISUALS = 30
PROFILE_MEASURE = 50
PROFILE_VISUAL = 30
RESULT = Path(__file__).resolve().parent / "g7_profile_result.md"

TEMPLATES = [
    "SUM([Amount])",
    "AVERAGE([Amount])",
    "COUNTROWS(sales)",
    "CALCULATE(SUM([Amount]), sales[Region] = \"North\")",
    "DIVIDE(SUM([Amount]), SUM([Qty]))",
    "MAX([Qty])",
    "CALCULATE(COUNTROWS(sales), ALL(sales[Category]))",
]


def make_csv(path: Path) -> None:
    rnd = random.Random(7)
    lines = ["Category,Region,Amount,Qty"]
    for _ in range(ROWS):
        lines.append(
            f"C{rnd.randint(1, 20)},{rnd.choice(['North', 'South', 'East', 'West'])},"
            f"{rnd.randint(1, 10000) / 100},{rnd.randint(1, 50)}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def new_controller(app: QApplication, root: Path, tag: str) -> StudioController:
    settings = QSettings(str(root / f"{tag}.ini"), QSettings.Format.IniFormat)
    return StudioController(app, settings)


def run_once(app: QApplication, root: Path, run: int) -> tuple[list[float], list[float], list[str], str]:
    (root / f"run{run}").mkdir()
    csv_path = root / f"run{run}" / "sales.csv"
    make_csv(csv_path)
    controller = new_controller(app, root, f"run{run}")
    assert controller._commit_import(csv_path, parse_file(csv_path)), controller.statusMessage
    measure_times: list[float] = []
    failures: list[str] = []
    profile_text = ""
    for i in range(1, MEASURES + 1):
        expression = TEMPLATES[(i - 1) % len(TEMPLATES)]
        profiler = cProfile.Profile() if (run == 1 and i == PROFILE_MEASURE) else None
        start = time.perf_counter()
        if profiler:
            profiler.enable()
        ok = controller.create_measure(f"M{i}", expression)
        if profiler:
            profiler.disable()
        measure_times.append(time.perf_counter() - start)
        if not ok:
            failures.append(f"measure M{i}: {controller.statusMessage}")
        if profiler:
            out = io.StringIO()
            pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(25)
            profile_text += f"measure #{i} ({expression})\n" + out.getvalue()
    visual_times: list[float] = []
    kinds = ["card", "bar", "table"]
    for j in range(1, VISUALS + 1):
        kind = kinds[(j - 1) % 3]
        profiler = cProfile.Profile() if (run == 1 and j == PROFILE_VISUAL) else None
        start = time.perf_counter()
        if profiler:
            profiler.enable()
        controller.add_blank_visual(kind)
        if kind == "card":
            controller.add_field_to_well("Fields", f"__dax_measure__:M{j}")
        elif kind == "bar":
            controller.add_field_to_well("X-axis", "Category")
            controller.add_field_to_well("Y-axis", "Amount")
        else:
            controller.add_field_to_well("Fields", "Category")
        if profiler:
            profiler.disable()
        visual_times.append(time.perf_counter() - start)
        if profiler:
            out = io.StringIO()
            pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(25)
            profile_text += f"visual #{j} ({kind})\n" + out.getvalue()
    return measure_times, visual_times, failures, profile_text


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    results = []
    profile_text = ""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for run in range(1, RUNS + 1):
            measure_times, visual_times, failures, text = run_once(app, root, run)
            results.append((measure_times, visual_times, failures))
            if run == 1:
                profile_text = text

    lines = ["# G7 / S3.6 step 1: profile of measure and visual add cost", "",
             f"Table: {ROWS} rows, 4 columns (Category, Region, Amount, Qty). Offscreen, real StudioController.",
             "Times in seconds. Each run is a fresh controller and a fresh import.", "",
             "| Run | measure #1 | measure #20 | measure #50 | visual #1 | visual #26 | visual #30 |",
             "|---|---|---|---|---|---|---|"]
    for n, (m, v, _) in enumerate(results, 1):
        lines.append(f"| {n} | {m[0]:.3f} | {m[19]:.3f} | {m[49]:.3f} | {v[0]:.3f} | {v[25]:.3f} | {v[29]:.3f} |")
    lines += ["", "Failed adds (status text):"]
    for n, (_, _, failures) in enumerate(results, 1):
        for failure in failures:
            lines.append(f"- run {n}: {failure}")
    if not any(f for _, _, f in results):
        lines.append("- none")
    lines += ["", "## cProfile, run 1 (top 25 cumulative)", "", "```", profile_text.rstrip(), "```", ""]
    RESULT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"wrote {RESULT}")


if __name__ == "__main__":
    main()
