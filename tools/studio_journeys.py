"""User journeys through the Studio Driver, with PNG baselines and a pixel diff (UX1.5).

    PYTHONPATH=. python3 tools/studio_journeys.py --out <dir> [--only j01,j03] [--palettes dark,light] [--app <.app>]
    PYTHONPATH=. python3 tools/studio_journeys.py --accept --out <dir> [--only ...]       (writes the baselines)
    PYTHONPATH=. python3 tools/studio_journeys.py --gate --out <dir>                      (dark; j01,j02,j04,j05,j06,j07 also light)

Each journey (tools/journeys/jNN_*.py, function run(d, ctx)) runs in a fresh app process per palette. Steps are named
with ctx.step(name). A step passes when its checks pass and its screenshot matches the baseline (max channel difference
24 per pixel; more than 0.5 % of pixels differing, or a size change, fails). ctx.expect_fail(step, reason, fixed_by)
marks a step that fails on a known defect: it is XFAIL when it fails, and XPASS (a gate failure) when it passes, so the
task that fixes the defect must remove the mark.

Exit 0 when there are no FAIL and no XPASS steps, 1 otherwise, 2 for a usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib
import os
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from studio_drive import DriveError, StudioDriver  # noqa: E402

BASELINE_DIR = ROOT / "tests" / "journey_baselines"
JOURNEY_TIMEOUT_S = 300.0  # UX7.6: j06 takes 177 s for 28 types; every new gallery type adds about 10 s, so 180 s killed the app at the matrix step
GATE_JOURNEY_TIMEOUT_S = 900.0  # under --gate a wait may last up to GATE_WAIT_CAP_S (journeys/common.py), so the watchdog is longer
GATE_ENV = "STUDIO_JOURNEY_GATE"
DATA_DIR = Path("/tmp/studio_journey_data")
DATA_LOCK = Path("/tmp/studio_journey_data.lock")
DATA_LOCK_WAIT_S = 20 * 60.0
GATE_LIGHT = ("j01", "j02", "j04", "j05", "j06", "j07")  # UX4.4: j02, j06, j07 added (their light baselines)
JOURNEYS = [
    "j01_excel_multi_sheet", "j02_import_applied_steps", "j03_transform_tab", "j04_custom_column",
    "j05_conditional_column", "j06_chart_types_legend", "j07_save_reopen", "j08_views_theme",
]
XPASS_TEXT = "remove the expect_fail mark of {step} (fixed by {fixed_by})"
MAX_PIXEL_SHARE = 0.005


def step_status(marked: bool, passed: bool) -> str:
    """PASS or FAIL without a mark; XFAIL or XPASS with one (the expected-fail rule)."""
    if not marked:
        return "PASS" if passed else "FAIL"
    return "XPASS" if passed else "XFAIL"


def pixel_verdict(share: float, size_same: bool) -> bool:
    return size_same and share <= MAX_PIXEL_SHARE


class Skipped(Exception):
    """Raised by ctx.skip: the step needs input this journey does not give, so it is reported as NOTE, not PASS."""


class Ctx:
    """What a journey gets: the synthetic data folder, named steps, screenshots, and the expect-fail marks."""

    def __init__(self, runner: "Runner", journey: str, palette: str, driver: StudioDriver, data: Path) -> None:
        self.runner = runner
        self.journey = journey
        self.palette = palette
        self.driver = driver
        self.data = data
        self.marks: dict[str, tuple[str, str]] = {}
        self.results: list[dict[str, Any]] = []
        self.current: str | None = None
        self.seen: set[str] = set()
        self.last_shot: Path | None = None

    def expect_fail(self, step: str, reason: str, fixed_by: str, palettes: tuple[str, ...] = ("dark", "light")) -> None:
        if self.palette in palettes:
            self.marks[step] = (reason, fixed_by)

    def record(self, step: str, status: str, detail: str, seconds: float) -> None:
        self.results.append({"step": step, "status": status, "detail": detail, "seconds": round(seconds, 2)})

    @contextlib.contextmanager
    def step(self, name: str) -> Iterator[None]:
        if name in self.seen:
            raise ValueError(f"step {name} is used twice in {self.journey}")
        self.seen.add(name)
        self.current = name
        started = time.monotonic()
        error: str | None = None
        try:
            yield
        except Skipped as exc:
            self.current = None
            self.record(name, "NOTE", f"not exercised: {exc}", time.monotonic() - started)
            self.runner.log(f"  {self.journey} {self.palette} {name}: NOTE {exc}")
            return
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            self.current = None
        seconds = time.monotonic() - started
        marked = name in self.marks
        status = step_status(marked, error is None)
        if status == "XPASS":
            reason, fixed_by = self.marks[name]
            self.record(name, status, XPASS_TEXT.format(step=name, fixed_by=fixed_by), seconds)
        elif status == "XFAIL":
            reason, fixed_by = self.marks[name]
            self.record(name, status, f"{reason} [fixed_by {fixed_by}] {error}", seconds)
        else:
            self.record(name, status, error or "", seconds)
        self.runner.log(f"  {self.journey} {self.palette} {name}: {status}" + (f" {error}" if error else ""))

    def skip(self, reason: str) -> None:
        raise Skipped(reason)

    def note(self, text: str) -> None:
        self.record("note", "NOTE", text, 0.0)

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    def capture(self, target: str | None = None) -> Path:
        """Full-size screenshot of the target for the current step (no comparison); kept in the run folder."""
        if self.current is None:
            raise RuntimeError("capture() must be called inside ctx.step()")
        folder = self.runner.out / self.journey
        folder.mkdir(parents=True, exist_ok=True)
        full = folder / f"{self.current}__{self.palette}.png"
        self.driver.shot(full, target=target)
        self.last_shot = full
        return full

    def shot(self, target: str | None = None) -> None:
        """Screenshot of the target for the current step, then the baseline compare (or the baseline write)."""
        from analytics_studio.drive import pixels
        from PySide6.QtGui import QImage

        full = self.capture(target)
        name = full.stem
        folder = full.parent
        image = QImage(str(full))
        small = pixels.downscale(image)
        baseline = BASELINE_DIR / self.journey / f"{name}.png"
        if self.runner.accept:
            baseline.parent.mkdir(parents=True, exist_ok=True)
            changed = _baseline_changed(baseline, small, pixels)
            small.save(str(baseline), "PNG")
            self.runner.log(f"  baseline {baseline.relative_to(ROOT)} {'changed' if changed else 'same'}")
            self.runner.baselines_written.append((str(baseline.relative_to(ROOT)), changed))
            return
        if not baseline.exists():
            raise AssertionError(f"no baseline {baseline.relative_to(ROOT)}; run --accept after reviewing the shot")
        old = QImage(str(baseline))
        new_rgb = pixels.to_rgb(small)
        old_rgb = pixels.to_rgb(old)
        share = pixels.diff_fraction(old_rgb, new_rgb)
        mask = pixels.diff_mask(old_rgb, new_rgb)
        size_same = old_rgb.shape == new_rgb.shape
        if not pixel_verdict(share, size_same):
            diff_path = folder / f"{name}__diff.png"
            _save_rgb(diff_path, pixels.diff_overlay(new_rgb, mask))
            raise AssertionError(f"screen differs from baseline: {share * 100:.2f} % of pixels, "
                                 f"size {'same' if size_same else 'changed'}; diff {diff_path}")

    def via_call(self, name: str, args: Any = None) -> dict[str, Any]:
        """Controller call (not UI). Printed and listed in the report; journeys should not need it."""
        self.runner.log(f"  via=controller (not UI): call {name} in {self.journey} {self.palette}")
        self.runner.controller_calls.append(f"{self.journey}/{self.palette}: call {name}")
        return self.driver.call(name, args)


def _baseline_changed(path: Path, new_image, pixels) -> bool:
    from PySide6.QtGui import QImage

    if not path.exists():
        return True
    old = pixels.to_rgb(QImage(str(path)))
    return pixels.diff_fraction(old, pixels.to_rgb(new_image)) > 0.0


def _save_rgb(path: Path, rgb) -> None:
    from PySide6.QtGui import QImage

    height, width, _ = rgb.shape
    image = QImage(rgb.tobytes(), width, height, width * 3, QImage.Format.Format_RGB888).copy()
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path), "PNG")


class Runner:
    def __init__(self, out: Path, app: str | None, accept: bool) -> None:
        self.out = out
        self.app = app
        self.accept = accept
        self.rows: list[dict[str, Any]] = []
        self.baselines_written: list[tuple[str, bool]] = []
        self.controller_calls: list[str] = []
        self.timings: list[dict[str, Any]] = []
        self.started = time.monotonic()

    def log(self, text: str) -> None:
        print(text, flush=True)

    def run_one(self, journey: str, palette: str) -> None:
        module = importlib.import_module(f"journeys.{journey}")
        root = self.out / journey / palette
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        # UX2.3: a fixed folder name, so a path an import shows in a picture (the Advanced Editor's Source line)
        # is the same on every machine. UX3.7: the folder is exclusive (flock) for the whole run of one journey, so a
        # second run (a Thinker's, beside the gate) waits instead of emptying the folder under the first one.
        # The driver's session file and out folder are per run folder (root / "driver"), so they never collide.
        started = time.monotonic()
        ctx = Ctx(self, journey, palette, None, DATA_DIR)  # type: ignore[arg-type]
        try:
            with data_lock(DATA_LOCK, DATA_LOCK_WAIT_S, self.log):
                self._run_locked(module, journey, palette, root, ctx, started)
        except DataLockTimeout as exc:
            ctx.record(f"{journey}.run", "FAIL", f"DataLockTimeout: {exc}", time.monotonic() - started)
            self.log(f"  {journey} {palette} stopped: DataLockTimeout: {exc}")
        seconds = time.monotonic() - started
        self.timings.append({"journey": journey, "palette": palette, "seconds": round(seconds, 1)})
        self.rows.extend({"journey": journey, "palette": palette, **row} for row in ctx.results)
        counts = _count(ctx.results)
        self.log(f"{journey} {palette}: {counts} ({seconds:.1f} s)")

    def _run_locked(self, module, journey: str, palette: str, root: Path, ctx: Ctx, started: float) -> None:
        data = DATA_DIR
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir(parents=True)
        driver = StudioDriver(palette=palette, app=self.app, out=root / "driver", session=root / "driver" / "session.json")
        ctx.driver = driver
        watchdog = None
        try:
            driver.start()
            limit = GATE_JOURNEY_TIMEOUT_S if os.environ.get(GATE_ENV) else JOURNEY_TIMEOUT_S
            watchdog = threading.Timer(limit, _kill_app, args=(driver,))
            watchdog.start()
            module.run(driver, ctx)
        except Exception as exc:
            ctx.record(f"{journey}.run", "FAIL", f"{type(exc).__name__}: {exc}", time.monotonic() - started)
            self.log(f"  {journey} {palette} stopped: {type(exc).__name__}: {exc}")
        finally:
            if watchdog is not None:
                watchdog.cancel()
            try:
                driver.stop()
            except (DriveError, FileNotFoundError):
                pass
            shutil.rmtree(data, ignore_errors=True)


class DataLockTimeout(Exception):
    """The journey data folder stayed locked by another run for the whole wait."""


@contextlib.contextmanager
def data_lock(lock_path: Path, wait_s: float, log, poll_s: float = 0.5) -> Iterator[None]:
    """Exclusive flock on lock_path for the whole run of one journey; a second run waits (and says so), then gives up."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        deadline = time.monotonic() + wait_s
        announced = False
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not announced:
                    log("  waiting for the journey data lock")
                    announced = True
                if time.monotonic() >= deadline:
                    raise DataLockTimeout(f"the journey data lock {lock_path} was held by another run for {wait_s:g} s")
                time.sleep(poll_s)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


def _kill_app(driver: StudioDriver) -> None:
    import os
    import signal

    if driver.session is None and driver.session_file.exists():
        driver._load()
    if driver.session is not None:
        try:
            os.kill(driver.session["pid"], signal.SIGKILL)
        except OSError:
            pass


def _count(rows: list[dict[str, Any]]) -> str:
    kinds = ["PASS", "XFAIL", "FAIL", "XPASS"]
    return ", ".join(f"{sum(1 for r in rows if r['status'] == k)} {k}" for k in kinds)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="run folder (screens and diffs; never inside the repo)")
    parser.add_argument("--only", help="comma separated journey prefixes, e.g. j01,j03")
    parser.add_argument("--palettes", help="comma separated; default: the gate set (dark for all, light for j01,j02,j04,j05,j06,j07)")
    parser.add_argument("--app", help="path to a .app bundle or a python interpreter")
    parser.add_argument("--accept", action="store_true", help="write the baselines from this run")
    parser.add_argument("--gate", action="store_true", help="the gate set: dark for all, light for j01,j02,j04,j05,j06,j07")
    return parser.parse_args(argv)


def plan(ns: argparse.Namespace) -> list[tuple[str, str]]:
    prefixes = [p.strip() for p in ns.only.split(",")] if ns.only else None
    jobs: list[tuple[str, str]] = []
    for journey in JOURNEYS:
        short = journey.split("_")[0]
        if prefixes and short not in prefixes:
            continue
        if ns.gate or not ns.palettes:
            palettes = ["dark"] + (["light"] if short in GATE_LIGHT else [])
        else:
            palettes = [p.strip() for p in ns.palettes.split(",") if p.strip()]
        jobs += [(journey, palette) for palette in palettes]
    return jobs


def main(argv: list[str] | None = None) -> int:
    ns = parse_args(argv)
    if ns.accept and ns.gate:
        print("--accept refuses to run with --gate: baselines are written only by a plain --accept run", file=sys.stderr)
        return 2
    out = Path(ns.out).resolve()
    if out.is_relative_to(ROOT):
        print("the run folder may not be inside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    if ns.gate:
        os.environ[GATE_ENV] = "1"  # journeys/common.py wait_cap: the longer waits under load
    runner = Runner(out, ns.app, ns.accept)
    started = time.monotonic()
    for journey, palette in plan(ns):
        runner.run_one(journey, palette)
    seconds = time.monotonic() - started
    steps = runner.rows
    summary = {"seconds": round(seconds, 1), "steps": steps, "timings": runner.timings,
               "controller_calls": runner.controller_calls, "baselines": runner.baselines_written}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    fails = [r for r in steps if r["status"] in ("FAIL", "XPASS")]
    for row in fails:
        print(f"{row['status']} {row['journey']} {row['palette']} {row['step']}: {row['detail']}")
    xfails = [r for r in steps if r["status"] == "XFAIL"]
    for row in xfails:
        print(f"XFAIL {row['journey']} {row['palette']} {row['step']}: {row['detail']}")
    counts = {k: sum(1 for r in steps if r["status"] == k) for k in ("PASS", "XFAIL", "FAIL", "XPASS")}
    print(f"journeys: {counts['PASS']} steps PASS, {counts['XFAIL']} XFAIL, {counts['FAIL']} FAIL, "
          f"{counts['XPASS']} XPASS ({seconds:.0f} s)")
    if ns.accept:
        changed = [path for path, was in runner.baselines_written if was]
        print(f"baselines written: {len(runner.baselines_written)}, changed: {len(changed)}")
        for path in changed:
            print(f"  changed {path}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
