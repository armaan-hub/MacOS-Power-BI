"""UX12.1: where the seconds of the large-table steps go.

    PYTHONPATH=. python3 tools/large_timing.py --out <dir> [--sizes 100k,1m,star] [--runs 3] [--compare <old timing.json>]

Each run is one fresh app process (tools/studio_drive.py) on synthetic rows. Per step: `app` = the sum of busy_s of the
step's commands (injected input to the app's last activity); `query` = time with at least one request running on the
worker; `build` = window-thread time inside the wrapped Python methods; `rest` = app - query - build (layout, paint,
events; a difference, not a measurement; 0 when query and build overlap by more than app). Counts are per step.
Output: <out>/timing.md and <out>/timing.json (median and worst of the runs).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

SIZES = ("100k", "1m", "star")
TIMES = ("app", "query", "build", "rest")
COUNTS = ("requests", "sql", "state_changed", "snapshots", "chart_cards_new")
STEPS = ("load", "card", "column_chart", "table_with_totals", "matrix", "row_subtotals_on", "column_subtotals_on",
         "waterfall_breakdown", "slicer_pick", "page_filter", "bar_click", "format_switch", "pick_other_table")


def split(app: float, query: float, build: float) -> dict[str, float]:
    return {"app": round(app, 3), "query": round(query, 3), "build": round(build, 3),
            "rest": round(max(0.0, app - query - build), 3)}


LOAD_STEPS = ("read_and_write", "type_detection", "statistics", "other", "add_to_project")


def load_steps(total: float, told: dict[str, float]) -> dict[str, float]:
    """OI-216: the seconds of each step of one load. What the app did not tell (the preview, the dialog, the first screen) is
    the remainder of the whole load, so no step is left out of the total."""
    steps = {name: round(told[name], 3) for name in LOAD_STEPS if name in told}
    return {**steps, "first_screen_and_rest": round(total - sum(steps.values()), 3), "total": round(total, 3)}


def app_time(busy: float, polled: float | None) -> float:
    """The app time of a step: never below the wait of a load the step polled (its busy_s sum misses that wait)."""
    return max(busy, polled or 0.0)


def summarise(runs: list[dict[str, dict]]) -> dict[str, dict]:
    """{step: {"runs", "median": {...}, "worst": {...}, "getters": {...}, "errors": [...]}} of several runs."""
    out: dict[str, dict] = {}
    for step in [s for s in STEPS if any(s in run for run in runs)]:
        rows = [run[step] for run in runs if step in run]
        good = [r for r in rows if not r.get("error")]
        entry: dict[str, Any] = {"runs": len(good), "errors": sorted({r["error"] for r in rows if r.get("error")})}
        if good:
            for name, pick in (("median", statistics.median), ("worst", max)):
                entry[name] = {k: round(pick([r[k] for r in good]), 3) for k in TIMES + COUNTS}
            keys = {k for r in good for k in r.get("getters", {})}
            entry["getters"] = {k: statistics.median([r.get("getters", {}).get(k, 0) for r in good]) for k in sorted(keys)}
            told = [r["load_steps"] for r in good if r.get("load_steps")]
            if told:
                entry["load_steps"] = {k: round(statistics.median([t[k] for t in told if k in t]), 3) for k in told[0]}
        out[step] = entry
    return out


def compare(old: dict, new: dict) -> str:
    """Median app seconds before and after, per size and step."""
    lines = ["## Before / after (median app seconds)", "", "| size | step | before | after | change |", "|---|---|---|---|---|"]
    for size, steps in new.items():
        for step, entry in steps.items():
            before = old.get(size, {}).get(step, {}).get("median", {}).get("app")
            after = entry.get("median", {}).get("app")
            change = f"{after - before:+.2f}" if before is not None and after is not None else "-"
            lines.append(f"| {size} | {step} | {'-' if before is None else before} | {'-' if after is None else after} | {change} |")
    return "\n".join(lines) + "\n"


def render(results: dict[str, dict]) -> str:
    text = []
    for size, steps in results.items():
        text += [f"## {size} (seconds: median / worst; counts: median)", "",
                 "| step | runs | app | query | build | rest | requests | SQL | stateChanged | snapshots | new chart cards | getter calls |",
                 "|" + "---|" * 12]
        for step, e in steps.items():
            if "median" not in e:
                text.append(f"| {step} | 0 | {'; '.join(e['errors'])} |" + " |" * 9)
                continue
            times = [f"{e['median'][k]:.2f} / {e['worst'][k]:.2f}" for k in TIMES]
            counts = [f"{e['median'][k]:g}" for k in COUNTS]
            getters = ", ".join(f"{k} {v:g}" for k, v in e["getters"].items())
            note = f" (errors: {'; '.join(e['errors'])})" if e["errors"] else ""
            text.append("| " + " | ".join([step, str(e["runs"]) + note, *times, *counts, getters]) + " |")
        for step, e in steps.items():
            if e.get("load_steps"):
                told = ", ".join(f"{k} {v:.2f}" for k, v in e["load_steps"].items())
                text += ["", f"{step} seconds by step (median): {told}"]
        text.append("")
    return "\n".join(text)


class Recorder:
    """Sums busy_s of the driver's replies; measure() brackets one step with the trace counters."""

    def __init__(self, d) -> None:
        self.d, self.busy, self.rows = d, 0.0, {}
        send = d.request

        def request(command: str, **args):
            result = send(command, **args)
            if isinstance(result, dict):
                self.busy += result.get("busy_s", 0.0)
            return result

        d.request = request

    def measure(self, name: str, action: Callable[[], None], polled: Callable[[], float | None] = lambda: None) -> None:
        self.d.wait("idle", timeout=120)
        self.d.request("trace")
        self.busy, started, error = 0.0, time.monotonic(), ""
        try:
            action()
            self.d.wait("idle", timeout=600)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:200].replace("|", "/").replace("\n", " ")
        app, wall = app_time(self.busy, polled()), time.monotonic() - started
        seen = self.d.request("trace")
        row = {**split(app, seen["query_s"], seen["build_s"]), **{k: seen[k] for k in COUNTS},
               "getters": seen["getters"], "wall": round(wall, 2), "error": error}
        from daily.j_large import refusal

        row["error"] = row["error"] or refusal(self.d)
        self.rows[name] = row
        print(f"  {name} app {row['app']} query {row['query']} build {row['build']} {row['error']}", flush=True)


def scenario(d, size: str, data: Path, shots: Path, rows_out: dict) -> None:
    from daily import user_data3 as u
    from daily.j_large import add_chart, drop, load_large, toggle
    from daily.j_user import click_bar, click_slicer, page_filter
    from daily.j_user2 import drag_field, load, new_visual, relate
    from daily.ui import add_visual, goto, pane_table

    class Ctx:  # what load_large and click_bar need of a journey context
        jid = f"timing-{size}"
        state: dict = {}
        out = shots

        def check(self, condition: bool, message: str) -> None:
            if not condition:
                raise AssertionError(message)

    star = size == "star"
    table = "sales_1m" if size == "1m" else "sales"
    if size == "1m":
        path, rows, legend = u.write_sales_1m(data / "sales_1m.csv"), u.SALES_1M_ROWS, "Channel"
    else:
        path, rows, legend = data / "sales.csv", len(u.write_sales(data / "sales.csv")), "Channel"
    group_table, group = ("customers", "Segment") if star else (table, "Region")
    record = Recorder(d)
    record.rows = rows_out

    def loading() -> None:
        load_large(d, Ctx(), path, 600, rows)

    if star:  # a second, unrelated table would refuse every visual, so only the star has one
        u.write_customers(data / "customers.csv")
        load(d, data / "customers.csv")
    steps_file = Path(os.environ["STUDIO_LOAD_STEPS"])
    steps_file.unlink(missing_ok=True)
    record.measure("load", loading, lambda: Ctx.state.get("seconds", {}).get("load"))
    if steps_file.is_file():  # the last load is the large file
        told = json.loads(steps_file.read_text(encoding="utf-8").splitlines()[-1])
        rows_out["load"]["load_steps"] = load_steps(rows_out["load"]["app"], told)
        print(f"  load by step {rows_out['load']['load_steps']}", flush=True)
    if star:
        relate(d, ("sales", "CustomerID"), ("customers", "CustomerID"))
    goto(d, "Report")
    if star:
        pane_table(d, table)

    def grouped_chart() -> str:
        if not star:
            return add_chart(d, "column", {"X_axis": group, "Y_axis": "Amount"}, table, new=True)
        pane_table(d, "customers")
        name = add_chart(d, "column", {"X_axis": group}, "customers", new=True)
        pane_table(d, table)
        drop(d, table, "Amount", "Y_axis")
        return name

    chart: list[str] = []
    record.measure("card", lambda: add_visual(d, "card", {"Fields": "Amount"}, table))
    record.measure("column_chart", lambda: chart.append(grouped_chart()))

    def table_with_totals() -> None:
        new_visual(d, "table")
        for owner, field in ((group_table, group), (table, "Product"), (table, "Amount")):
            drag_field(d, owner, field, "Fields")
        toggle(d, "table_totals")

    record.measure("table_with_totals", table_with_totals)

    def matrix() -> None:
        new_visual(d, "matrix")
        drag_field(d, group_table, group, "Rows")
        drag_field(d, table, legend, "Columns")
        drag_field(d, table, "Amount", "Values")

    record.measure("matrix", matrix)
    record.measure("row_subtotals_on", lambda: toggle(d, "matrix_row_subtotals"))
    record.measure("column_subtotals_on", lambda: toggle(d, "matrix_column_subtotals"))

    def waterfall() -> None:
        if star:
            pane_table(d, table)
        add_chart(d, "waterfall", {"X_axis": "Region", "Y_axis": "Amount"}, table, new=True)
        drop(d, table, legend, "Breakdown")

    record.measure("waterfall_breakdown", waterfall)
    new_visual(d, "slicer")
    drag_field(d, table, "Product", "Fields")
    d.wait("idle", timeout=600)
    record.measure("slicer_pick", lambda: click_slicer(d, u.PRODUCTS[0]))
    click_slicer(d, u.PRODUCTS[0])
    if star:
        pane_table(d, table)

    def filtered() -> None:
        page_filter(d, f"{table} · Qty", "is greater than", "5")

    from daily.ui import ensure_field

    ensure_field(d, table, "Qty")
    record.measure("page_filter", filtered)
    bar = u.SEGMENTS[0] if star else u.REGIONS[0]
    if chart:
        record.measure("bar_click", lambda: click_bar(d, Ctx(), chart[0], bar))
        click_bar(d, Ctx(), chart[0], bar)
        d.click(f"name=chartCard_{chart[0]}", offset=(4, 4))
        d.wait("idle")
        record.measure("format_switch", lambda: toggle(d, "show_data_labels"))
    if star:
        pane_table(d, table)
        record.measure("pick_other_table", lambda: pane_table(d, "customers"))
    d.shot(shots / f"timing_{size}.png")


def one_run(size: str, out: Path) -> dict[str, dict]:
    from studio_drive import StudioDriver

    data = Path(tempfile.mkdtemp(prefix=f"timing_{size}_"))
    driver = StudioDriver(out=out / "driver" / size, session=out / "driver" / size / "session.json")
    rows: dict[str, dict] = {}
    os.environ["STUDIO_LOAD_STEPS"] = str(out / f"load_steps_{size}.jsonl")  # the app process inherits it
    try:
        driver.start()
        scenario(driver, size, data, out, rows)
    except Exception as exc:
        print(f"{size} run stopped: {type(exc).__name__}: {exc}", flush=True)
    finally:
        try:
            driver.stop()
        except Exception:
            pass
        shutil.rmtree(data, ignore_errors=True)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="run folder (never inside the repository)")
    parser.add_argument("--sizes", default=",".join(SIZES))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--compare", help="an older timing.json: adds a before / after table")
    ns = parser.parse_args(argv)
    out = Path(ns.out).resolve()
    sizes = [s.strip() for s in ns.sizes.split(",") if s.strip()]
    if out.is_relative_to(ROOT) or set(sizes) - set(SIZES) or ns.runs < 1:
        parser.error(f"--out outside the repository, --sizes from {SIZES}, --runs at least 1")
    out.mkdir(parents=True, exist_ok=True)
    old = json.loads(Path(ns.compare).read_text(encoding="utf-8")) if ns.compare else None
    os.environ["STUDIO_DRIVE_TRACE"] = "1"
    results: dict[str, dict] = {}
    for size in sizes:
        runs = []
        for number in range(ns.runs):
            print(f"{size} run {number + 1}/{ns.runs}", flush=True)
            runs.append(one_run(size, out))
        results[size] = summarise(runs)
        (out / "timing.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        (out / "timing.md").write_text(render(results) + (compare(old, results) if old is not None else ""), encoding="utf-8")
    print(f"TIMING written to {out / 'timing.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
