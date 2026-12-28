"""UX27.B5 OI-710 / OI-626 / OI-513: M expressions Power BI was asked; the answer text must be the same."""
import json
import time
from pathlib import Path

import pytest

from analytics_studio.m_engine import evaluate_to_text

M = json.loads((Path(__file__).with_name("ux27_b5_pbi_fixtures.json")).read_text())["M"]


@pytest.fixture(autouse=True)
def guest_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Dubai")  # the Power BI guest's +04:00
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("key", list(M))
def test_the_answer_is_power_bis(key):
    assert evaluate_to_text(M[key]["question"]) == M[key]["answer"]
