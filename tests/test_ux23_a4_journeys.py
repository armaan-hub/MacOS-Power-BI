"""UX23.A4 OI-526: the two palettes of one journey run side by side, each with its own app log and session file."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import daily_journeys  # noqa: E402
from daily import core  # noqa: E402


def test_each_palette_has_its_own_driver_folder(tmp_path):
    seen = []

    class Driver:
        def __init__(self, **kwargs):
            seen.append((kwargs["out"], kwargs["session"]))

        def start(self):
            pass

        def stop(self):
            pass

    journey = core.Journey.__new__(core.Journey)
    for name, value in (("id", "X01"), ("title", "t"), ("fn", lambda d, ctx: None), ("timeout", None)):
        object.__setattr__(journey, name, value)
    for palette in ("dark", "light"):
        try:
            daily_journeys.run_journey(journey, palette, tmp_path, None, driver_factory=Driver)
        except AttributeError:
            pass  # the bare journey has no report fields; only the folders matter here
    assert len({out for out, _ in seen}) == 2 and len({session for _, session in seen}) == 2
