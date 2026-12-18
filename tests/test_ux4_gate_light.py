"""UX4.4: the gate runs j02, j06 and j07 in the light palette too (it ran light for j01, j04, j05 only)."""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import studio_journeys  # noqa: E402


class GateLightListTests(unittest.TestCase):
    def test_gate_plan_runs_light_for_the_six_journeys(self) -> None:
        jobs = studio_journeys.plan(argparse.Namespace(only=None, gate=True, palettes=None))
        light = sorted({journey.split("_")[0] for journey, palette in jobs if palette == "light"})
        self.assertEqual(light, ["j01", "j02", "j04", "j05", "j06", "j07"])
        dark = sorted({journey.split("_")[0] for journey, palette in jobs if palette == "dark"})
        self.assertEqual(dark, [f"j0{n}" for n in range(1, 9)])


if __name__ == "__main__":
    unittest.main()
