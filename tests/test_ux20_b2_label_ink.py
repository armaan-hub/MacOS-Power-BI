"""UX20.B2 OI-412: a value label inside a coloured mark of a stacked chart takes white or the dark label colour,
whichever reads better on that mark. Real app (offscreen), light and dark; the colours are the series colours of every
built-in theme (theme primary plus the seven fixed series colours), and the contrast is plain Python (WCAG)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "tools", ROOT / "tests"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import chart_option_hunt as hunt  # noqa: E402
from analytics_studio.project import REPORT_THEMES  # noqa: E402
from test_ux20_b2_side_blank import _readout, _visual, app  # noqa: E402,F401

SERIES = ["#70AD47", "#ED7D31", "#8064A2", "#5B9BD5", "#FFC000", "#4472C4", "#A5A5A5"]
DARK_INK, APP_LABEL = "#1b1a19", "#425466"


def _ratio(a: str, b: str) -> float:
    def lum(colour: str) -> float:
        c = [int(colour.lstrip("#")[-6:][i:i + 2], 16) / 255 for i in (0, 2, 4)]
        r, g, b_ = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    high, low = sorted((lum(a), lum(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_every_theme_colour_has_an_ink_of_4_5() -> None:
    for theme in REPORT_THEMES.values():
        for mark in [theme["primary"], *SERIES]:
            assert max(_ratio("#ffffff", mark), _ratio(DARK_INK, mark), _ratio(APP_LABEL, mark)) >= 4.5, mark


@pytest.mark.parametrize("type_id", ["stackedColumn", "stackedBar", "column100"])
def test_stacked_label_ink_reads_on_its_mark(app, type_id: str) -> None:
    session, out = app
    _visual(session, type_id, ("Category", "X_axis"), ("Value1", "Y_axis"), ("Region", "Legend"))
    d = session.driver
    d.click("name=visualTab_format")
    d.wait("idle")
    if "visualPropertyToggle_show_data_labels" not in d.snapshot()["text"]:
        d.click("name=formatSubTab_Visual")
        d.wait("idle")
    if "visualPropertyToggle_show_data_labels checked" not in d.snapshot()["text"]:
        d.click("name=visualPropertyToggle_show_data_labels")
        d.wait("idle")
    d.shot(out / f"ux20_b2_oi412_{type_id}.png")
    inks = _readout(session).get("stack_inks") or []
    assert inks, "no label inside a mark"
    low = [(i["mark"], i["ink"], round(_ratio(i["ink"], i["mark"]), 3)) for i in inks if _ratio(i["ink"], i["mark"]) < 4.5]
    assert not low, low
