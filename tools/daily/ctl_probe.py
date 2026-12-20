"""Reads the numbers of a chart's analytics line from a StudioController built in this process (never from a running app).

    python3 tools/daily/ctl_probe.py <csv> <visual type> <x field> <y field> <line kind>

The running app draws the trend line on a canvas and exposes no slope: the journeys read it here, through the same accessor the UX7 tests use
(`StudioController.visualAnalyticsLines`), on the same synthetic file. Prints one JSON list. A separate process, because a Qt application
must live in the main thread and the journeys run in worker threads."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from analytics_studio.controller import StudioController  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402


def main(argv: list[str]) -> int:
    csv_path, v_type, x_field, y_field, kind = argv
    with tempfile.TemporaryDirectory(prefix="ctl_probe_") as tmp:
        app = QApplication.instance() or QApplication(["ctl probe"])
        controller = StudioController(app, QSettings(str(Path(tmp) / "u.ini"), QSettings.Format.IniFormat))
        source = Path(csv_path)
        if not controller._commit_import(source, parse_file(source)):
            print("import failed", file=sys.stderr)
            return 1
        controller.add_visual(v_type, "lines", 40, 40, 520, 340)
        controller.add_field_to_well("X-axis", x_field)
        controller.add_field_to_well("Y-axis", y_field)
        controller.selectVisual("lines")
        controller.addAnalyticsLine(kind)
        print(json.dumps(controller.visualAnalyticsLines("lines")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
