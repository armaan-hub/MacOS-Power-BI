"""Daily-use journeys: 93 core user goals (D01-D43 = core-43, D01-D58 = core-58, D59-D70 = user-12, D71-D82 = new-12, D83-D93 = large-11) driven through the real app, one fresh app per journey (UX7.1).

    PYTHONPATH=. python3 tools/daily_journeys.py --out <dir> [--only D01,D07] [--palettes light] [--app <.app>] [--jobs 3]

Checks read the driver text and compare it with values computed in plain Python from the synthetic rows the journey wrote.
There are no pixel baselines and no --accept. The last line is `DAILY JOURNEYS: core-43 a/43 (x %); core-58 b/58 (y %); user-12 c/12; new-12 e/12; large-11 g/11; core-N d/93 (z %) PASS, f FAIL, out <dir>`
(core-43 = D01-D43, core-58 = D01-D58, user-12 = D59-D70, core-N = every D id; on a --only run the denominators are the ids that ran);
the percent is the result, not a gate: the exit code is 0 (2 for a usage error). <out>/report.json lists every journey.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from daily import core  # noqa: E402

MAX_JOBS = 4


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="run folder (PNGs, report.json; never inside the repository)")
    parser.add_argument("--only", help="comma separated journey ids, e.g. D01,D07")
    parser.add_argument("--palettes", default="light", help="comma separated: light, dark (default light)")
    parser.add_argument("--app", help="path to a .app bundle or a python interpreter (the frozen app)")
    parser.add_argument("--jobs", type=int, default=3, help=f"parallel app processes (default 3, max {MAX_JOBS})")
    return parser.parse_args(argv)


def usage_error(ns: argparse.Namespace) -> str | None:
    if not 1 <= ns.jobs <= MAX_JOBS:
        return f"--jobs must be 1..{MAX_JOBS} (memory), not {ns.jobs}"
    bad = [p for p in ns.palettes.split(",") if p.strip() not in ("light", "dark")]
    if bad:
        return f"unknown palette {bad}; use light or dark"
    if Path(ns.out).resolve().is_relative_to(ROOT):
        return "the run folder may not be inside the repository"
    return None


def select(only: str | None, registry: dict[str, core.Journey]) -> list[core.Journey]:
    if not only:
        return [registry[key] for key in sorted(registry)]
    wanted = [part.strip().upper() for part in only.split(",") if part.strip()]
    unknown = [w for w in wanted if w not in registry]
    if unknown:
        raise KeyError(f"unknown journey id {unknown}")
    return [registry[w] for w in wanted]


def run_journey(j: core.Journey, palette: str, out: Path, app: str | None, timeout: float = core.WATCHDOG_S,
                driver_factory: Callable[..., Any] | None = None) -> dict[str, Any]:
    """One journey in one fresh app process; the row is PASS/FAIL, never an exception."""
    from studio_drive import StudioDriver

    data = Path(tempfile.mkdtemp(prefix=f"daily_{j.id}_"))
    ctx = core.Ctx(jid=j.id, palette=palette, data=data, out=out)
    factory = driver_factory or StudioDriver
    # OI-526: one folder per journey and palette; both palettes run side by side and the app's socket name is read from app.log
    folder = out / "driver" / f"{j.id}_{palette}"
    driver = factory(palette=palette, app=app, out=folder, session=folder / "session.json")
    ctx.driver = driver
    state = {"timed_out": False}

    def kill() -> None:
        state["timed_out"] = True
        session = getattr(driver, "session", None)
        if session:
            try:
                os.kill(session["pid"], signal.SIGKILL)
            except OSError:
                pass

    timeout = j.timeout or timeout
    watchdog = threading.Timer(timeout, kill)
    started = time.monotonic()
    row: dict[str, Any]
    try:
        driver.start()
        watchdog.start()
        j.fn(driver, ctx)
        row = core.report_row(j, "PASS", ctx)
    except Exception as exc:
        reason = ctx.reason or (str(exc) if isinstance(exc, (core.DriverGap, AssertionError))
                                else f"{type(exc).__name__}: {exc}")
        if state["timed_out"]:
            reason = f"watchdog: journey ran longer than {timeout:g} s ({reason})"
        row = core.report_row(j, "FAIL", ctx, reason)
        if ctx.failing_step is None:
            row["failing_step"] = ctx.steps[-1]["step"] if ctx.steps else "start"
    finally:
        watchdog.cancel()
        try:
            driver.stop()
        except Exception:
            pass
        shutil.rmtree(data, ignore_errors=True)
    if row["status"] == "FAIL":
        row["not_reached"] = core.not_reached(j.fn, row["failing_step"])
    row["seconds"] = round(time.monotonic() - started, 1)
    return row


def run_all(jobs: list[core.Journey], palettes: list[str], out: Path, app: str | None, workers: int,
            runner: Callable[..., dict[str, Any]] = run_journey) -> list[dict[str, Any]]:
    tasks = sorted(((j, p) for j in jobs for p in palettes), key=lambda task: task[0].heavy)  # stable: heavy ones last
    rows: list[dict[str, Any]] = []

    def done(j: core.Journey, palette: str, row: dict[str, Any]) -> None:
        row["palette"] = palette
        print(f"{j.id} {row['status']} {j.title}" + (f" [{row['reason']}]" if row["reason"] else ""), flush=True)
        rows.append(row)

    light = [(j, p) for j, p in tasks if not j.heavy]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(runner, j, p, out, app) for j, p in light]
        for (j, p), future in zip(light, futures):
            done(j, p, future.result())
    for j, p in tasks[len(light):]:  # UX11.1: one at a time, after the pool is empty, whatever --jobs says
        done(j, p, runner(j, p, out, app))
    return rows


def targets_summary(large_rows: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """"; targets T/n (changes within target a of b)" and the misses. A journey counts only when it also PASSes: one
    that stopped early made fewer changes."""
    if not large_rows:
        return "", []
    found = [r.get("targets") or {} for r in large_rows]
    met = sum(1 for r, t in zip(large_rows, found) if r["status"] == "PASS" and t.get("met"))
    within, changes = (sum(t.get(key, 0) for t in found) for key in ("within", "changes"))
    steps_within, steps = (sum(t.get(key, 0) for t in found) for key in ("steps_within", "steps"))
    by_step = f", steps within target {steps_within} of {steps}" if steps else ""
    return (f"; targets {met}/{len(large_rows)} (changes within target {within} of {changes}{by_step})",
            [item for t in found for item in t.get("over", [])])


def write_report(out: Path, rows: list[dict[str, Any]]) -> str:
    out.mkdir(parents=True, exist_ok=True)
    core_rows = [r for r in rows if core.is_core(r["id"])]  # feature journeys (F01...) are counted apart from the core ones
    c43_rows = [r for r in core_rows if core.is_core_43(r["id"])]
    c58_rows = [r for r in core_rows if core.is_core_58(r["id"])]
    user_rows = [r for r in core_rows if core.is_user_12(r["id"])]
    new_rows = [r for r in core_rows if core.is_new_12(r["id"])]
    large_rows = [r for r in core_rows if core.is_large_11(r["id"])]
    feature_rows = [r for r in rows if not core.is_core(r["id"])]

    def passed(group: list[dict[str, Any]]) -> int:
        return sum(1 for r in group if r["status"] == "PASS")

    p43, p58, pu, pall = passed(c43_rows), passed(c58_rows), passed(user_rows), passed(core_rows)
    pn, pl = passed(new_rows), passed(large_rows)
    targets, over = targets_summary(large_rows)
    line = core.summary_line(p43, len(c43_rows), p58, len(c58_rows), pu, len(user_rows), pn, len(new_rows), pl, len(large_rows),
                             pall, len(core_rows), out, targets)
    summary = {"core_43": {"pass": p43, "total": len(c43_rows), "percent": core.percent(p43, len(c43_rows))},
               "core_58": {"pass": p58, "total": len(c58_rows), "percent": core.percent(p58, len(c58_rows))},
               "user_12": {"pass": pu, "total": len(user_rows), "percent": core.percent(pu, len(user_rows))},
               "new_12": {"pass": pn, "total": len(new_rows), "percent": core.percent(pn, len(new_rows))},
               "large_11": {"pass": pl, "total": len(large_rows), "percent": core.percent(pl, len(large_rows))},
               "core_n": {"pass": pall, "total": len(core_rows), "percent": core.percent(pall, len(core_rows))}}
    if over:
        line = "\n".join(f"OVER TARGET {item}" for item in over) + "\n" + line
    (out / "report.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    if feature_rows:
        ok = sum(1 for r in feature_rows if r["status"] == "PASS")
        line = f"FEATURE JOURNEYS: {ok}/{len(feature_rows)} PASS, {len(feature_rows) - ok} FAIL\n" + line
    return line


def main(argv: list[str] | None = None) -> int:
    try:
        ns = parse_args(argv)
    except SystemExit:
        return 2
    error = usage_error(ns)
    if error:
        print(error, file=sys.stderr)
        return 2
    import daily.journeys  # noqa: F401  (registers D01..D93 and F01...)

    try:
        jobs = select(ns.only, core.REGISTRY)
    except KeyError as exc:
        print(exc, file=sys.stderr)
        return 2
    out = Path(ns.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    palettes = [p.strip() for p in ns.palettes.split(",") if p.strip()]
    rows = run_all(jobs, palettes, out, ns.app, ns.jobs)
    print(write_report(out, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
