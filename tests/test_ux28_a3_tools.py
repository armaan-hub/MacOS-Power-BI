"""UX28.A3: the test and hunt tools see what they are meant to see. Synthetic snapshot text only; no app."""
from types import SimpleNamespace

from tools import pq_ribbon_hunt as pq

LIMIT = "The appended table exceeds the 500,000-cell limit."
DIALOG = "\n".join(['QDialog#appendDialog "Append"', 'QLabel#count "No append preview is available."', f'QLabel#error "{LIMIT}"',
                    'QPushButton "OK" disabled'])


def test_oi469_stay_disabled_reason_keeps_the_limit_sentence():
    assert LIMIT in pq.Hunt.disabled_reason(DIALOG)
    assert pq.Hunt.disabled_reason('QLabel "Append two queries."') == []


def test_oi469_open_dialog_text_keeps_the_limit_sentence():
    hunt = SimpleNamespace(d=None, common=SimpleNamespace(text_of=lambda _d: DIALOG))
    assert LIMIT in pq.Hunt.dialog_text(hunt)


def test_oi468_a_scatter_panel_missing_altogether_is_a_finding():
    from tools import chart_option_hunt as charts

    rows = [{"Sub": s, "Cat": c, "X": "1", "Y": "2"} for s, c in (("x", "a"), ("x", "b"), ("y", "a"), ("", "a"))]
    want = charts.scatter_panel_points(rows, "Sub", "Cat", "X", "Y")  # x: 2, y: 1, blank: 1
    assert charts.check_panel_points({"x": 2, "y": 1, "(Blank)": 1}, want) == []
    assert charts.check_panel_points({"x": 2, "y": 1}, want, 1) == []  # the third one is in "+1 more"
    assert charts.check_panel_points({"x": 2, "(Blank)": 1}, want) == ["a panel is missing: 2 drawn and +0 more, expected 3 panels"]
