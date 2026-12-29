"""UX13.1: run every way of leaving the real app N times and write the table (quit.md).

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 tools/ux13_quit_table.py [--runs 10] [--out <folder>] [--only a_close,g_sigterm]

Each run is a subprocess started with `python3 -X faulthandler`. A run is OK when the exit code is the expected one (0; 1 for
h_qml_fails; ended by SIGTERM for g_sigterm), the output holds no "Fatal Python error" and no segmentation fault, and the app is gone
within LIMIT_S seconds of the step that ends it. The tests (tests/test_ux13_quit.py) import `run_path`.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from ux13_quit_run import PATHS as WRAPPER_PATHS  # noqa: E402

PATHS = (*WRAPPER_PATHS, "g_sigterm", "ui_charts")
LIMIT_S = 5.0
RUN_TIMEOUT_S = 240
CRASH_MARKERS = ("Fatal Python error", "Segmentation fault", "Bus error", "Abort trap", "Traceback (most recent call last)")
EXPECTED = {"h_qml_fails": 1, "g_sigterm": -signal.SIGTERM}
LABELS = {
    "a_close": "(a) close event on the main window, nothing changed",
    "b_dirty_discard": "(b) close with unsaved changes, answer Don't Save",
    "c_exit_command": "(c) Quit command (the ribbon Quit button and the quit key's Shortcut both call executeCommand('quit'))",
    "d_large_query": "(d) quit while a 100,000-row large-table query (matrix) is running",
    "e_power_query": "(e) quit with the Power Query window open",
    "e_modal_dialog": "(e) quit with a modal dialog open (the 'Save changes?' question)",
    "f_new": "(f) quit after File > New (answer Don't Save)",
    "f_open_second": "(f) quit after File > Open of a second project",
    "g_sigterm": "(g) SIGTERM",
    "h_qml_fails": "(h) early `return 1` of main(): the QML file does not load",
    "ui_charts": "tools/ui_charts.py run, types card and clustered_column (OI-212 d): exit of the tool; the seconds are the whole run",
}


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env.update({"QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"})
    return env


def _result(path: str, code: int | None, text: str, seconds: float, started_quit: float | None, finished: float) -> dict:
    expected = EXPECTED.get(path, 0)
    crash = [marker for marker in CRASH_MARKERS if marker in text]
    to_exit = round(finished - started_quit, 2) if started_quit else None
    ok = code == expected and not crash and (to_exit is None or to_exit <= LIMIT_S)
    stack = ""
    if crash:
        start = min(text.index(marker) for marker in crash)
        stack = text[start:start + 3000]
    warned = "process of being created at engine destruction" in text
    return {"path": path, "exit": code, "expected": expected, "seconds": round(seconds, 2), "quit_to_exit": to_exit,
            "crash": crash, "stack": stack, "ok": ok, "tail": text[-1500:], "engine_warning": warned}


def run_path(path: str, work: Path) -> dict:
    """One run of one way out; returns exit code, seconds from the ending step to exit, any crash text."""
    work.mkdir(parents=True, exist_ok=True)
    begun = time.time()
    if path == "g_sigterm":
        log = work / "app.log"
        command = [sys.executable, "-X", "faulthandler", "-m", "analytics_studio.main", "--drive", "--drive-socket",
                   f"ux13g{os.getpid()}x{int(begun) % 100000}",
                   "--drive-owner", str(os.getpid())]
        with log.open("w", encoding="utf-8") as handle:
            process = subprocess.Popen(command, cwd=ROOT, env=_env(), stdout=handle, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and "DRIVE READY" not in log.read_text(encoding="utf-8", errors="replace"):
                if process.poll() is not None:
                    break
                time.sleep(0.1)
            time.sleep(0.5)
            sent = time.time()
            process.send_signal(signal.SIGTERM)
            try:
                code = process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                code = None
        finished = time.time()
        return _result(path, code, log.read_text(encoding="utf-8", errors="replace"), finished - begun, sent, finished)
    if path == "ui_charts":
        command = [sys.executable, "-X", "faulthandler", str(ROOT / "tools/ui_screenshots.py"), "--charts", "--out", str(work / "out"),
                   "--only-types", "card,clustered_column"]
    else:
        command = [sys.executable, "-X", "faulthandler", str(ROOT / "tools/ux13_quit_run.py"), path, str(work)]
    try:
        done = subprocess.run(command, cwd=ROOT, env=_env(), capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
        code, text = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired as exc:
        code, text = None, f"timeout after {RUN_TIMEOUT_S} s\n" + ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
    finished = time.time()
    (work / "app.log").write_text(text, encoding="utf-8")
    found = re.search(r"QUIT-AT (\d+\.\d+)", text)
    return _result(path, code, text, finished - begun, float(found.group(1)) if found else None, finished)


def write_table(results: dict[str, list[dict]], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# UX13.1 quit paths", "",
             "Real app (`python3 -X faulthandler`, offscreen, driver on), one subprocess per run. OK = expected exit code, no crash text, "
             f"app gone within {LIMIT_S:g} s of the ending step.", "",
             "| path | runs | exit codes | seconds to exit (max / median) | OK | crash | Qt warning at exit |", "|---|---|---|---|---|---|---|"]
    for path, runs in results.items():
        codes = ", ".join(f"{code}x{count}" for code, count in sorted(
            {c: [r['exit'] for r in runs].count(c) for c in {r['exit'] for r in runs}}.items(), key=lambda item: str(item[0])))
        times = [r["quit_to_exit"] if r["quit_to_exit"] is not None else r["seconds"] for r in runs]
        crashes = sorted({marker for r in runs for marker in r["crash"]})
        lines.append(f"| {LABELS.get(path, path)} | {len(runs)} | {codes} (expected {runs[0]['expected']}) | "
                     f"{max(times):.2f} / {statistics.median(times):.2f} | {sum(r['ok'] for r in runs)}/{len(runs)} | {', '.join(crashes) or 'none'} | "
                     f"{sum(bool(r.get('engine_warning')) for r in runs)}/{len(runs)} |")
    lines += ["", "Qt warning at exit = the line `There are still \"2\" items in the process of being created at engine destruction.` on stderr: "
              "QML items still being created when the engine was torn down. It is a warning (exit code 0, no crash), not a defect found.", "",
              "## Not testable offscreen", "",
              "The quit KEY: `StandardKey.Quit` has no key binding on the offscreen platform, so no key press can reach the QML "
              "`Shortcut` (Main.qml). The Shortcut calls `studioController.executeCommand(\"quit\")`, the path (c) runs. The key itself is "
              "checked only on a real screen, by the user.", ""]
    notes = [r for runs in results.values() for r in runs if not r["ok"]]
    if notes:
        lines += ["## Failing runs", ""]
        for run in notes[:20]:
            lines += [f"### {run['path']} exit {run['exit']} (expected {run['expected']}), to exit {run['quit_to_exit']}",
                      "```", (run["stack"] or run["tail"])[:3000], "```", ""]
    else:
        lines += ["No run failed.", ""]
    target = out / "quit.md"
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--out", default=os.environ.get("UX13_DATA", str(Path(tempfile.gettempdir()) / "ux13_data")) + "/ux13_1_quit")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    chosen = [p for p in (args.only.split(",") if args.only else PATHS) if p]
    results: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory(prefix="ux13_quit_") as tmp:
        for path in chosen:
            results[path] = []
            for number in range(args.runs):
                run = run_path(path, Path(tmp) / f"{path}_{number}")
                results[path].append(run)
                logs = Path(args.out) / "logs"  # the raw output of every run stays beside quit.md
                logs.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(tmp) / f"{path}_{number}" / "app.log", logs / f"{path}_{number}.log")
                print(f"{path} run {number + 1}/{args.runs}: exit {run['exit']} to-exit {run['quit_to_exit']} ok={run['ok']}", flush=True)
    target = write_table(results, Path(args.out))
    print(f"table: {target}")
    return 0 if all(r["ok"] for runs in results.values() for r in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
