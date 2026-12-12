"""S2.3 R9: Date.MonthName and Date.DayOfWeekName use the measured culture names in CULTURES."""

import pytest

from analytics_studio.m_engine.culture_data import CULTURES
from analytics_studio.m_engine.evaluator import evaluate_to_text

GAP = "is not supported by this engine yet"


def test_measured_es_es_names() -> None:
    assert evaluate_to_text('Date.DayOfWeekName(#date(2026,12,15),"es-ES")') == 'V:text:"martes"'  # R9, measured
    assert evaluate_to_text('Date.MonthName(#date(2026,1,5),"es-ES")') == 'V:text:"enero"'  # c3_270, measured


@pytest.mark.parametrize("key", sorted(CULTURES))
def test_all_measured_cultures_day_and_month_names(key: str) -> None:
    data = CULTURES[key]
    if data.days is not None:
        assert evaluate_to_text(f'Date.DayOfWeekName(#date(2026,12,15),"{key}")') == f'V:text:"{data.days[2]}"'
    got_month = evaluate_to_text(f'Date.MonthName(#date(2026,1,5),"{key}")')
    if data.months is None:
        assert got_month == "ERR:Expression.Error: The month name in this culture is not supported by this engine yet."
        assert GAP in got_month
    else:
        assert got_month == f'V:text:"{data.months[0]}"'


def test_unknown_culture_matches_fix37() -> None:
    expected = "ERR:DataFormat.Error: The specified culture is not supported."
    assert evaluate_to_text('Date.MonthName(#date(2026,1,5),"xx-XX")') == expected
    assert evaluate_to_text('Date.DayOfWeekName(#date(2026,12,15),"xx-XX")') == expected
