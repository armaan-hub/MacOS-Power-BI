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
