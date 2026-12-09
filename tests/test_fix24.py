"""FIX24: date, time, datetime, datetimezone and duration text with digits that are not 0-9 is an error.

Power BI answers (measured 2026-12-09 on the guest, all errors DataFormat.Error): every expression below with
`try ... otherwise "E"` gives "E". The engine used to accept these texts (silent wrong values). ar-* cultures and
fr-FR answers are not covered here; their behaviour is unchanged.
"""
import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

E = 'V:text:"E"'

# (expression, Power BI answer is an error)
ERROR_CASES = [
    'Date.FromText("٢٠٢٦-٠١-٠٥")',
    'Date.FromText("2026-٠١-05")',
    'Date.FromText("２０２６-０１-０５")',
    'Date.FromText("२०२६-०१-०५")',
    'DateTime.FromText("٢٠٢٦-٠١-٠٥T١٠:٣٠:٠٠")',
    'DateTime.FromText("2026-01-05T١٠:30:00")',
    'DateTime.FromText("２０２６-０１-０５T10:30:00")',
    'Time.FromText("١٢:٣٠")',
    'Time.FromText("１２:３０")',
    'Duration.FromText("١.٠٠:٠٠:٠٠")',
    'Date.From("٢٠٢٦-٠١-٠٥")',
    'DateTime.From("٢٠٢٦-٠١-٠٥")',
    'Time.From("١٢:٣٠")',
    'DateTimeZone.FromText("٢٠٢٦-٠١-٠٥T10:30:00+04:00")',
    'DateTimeZone.FromText("2026-01-05T10:30:00+٠٤:00")',
    'Date.FromText("٢٠٢٦-٠١-٠٥", [Format="yyyy-MM-dd", Culture="en-US"])',
    'Date.FromText("٠٥/٠١/٢٠٢٦", [Format="dd/MM/yyyy", Culture="en-GB"])',
    'DateTime.FromText("٢٠٢٦-٠١-٠٥ ١٠:٣٠", [Format="yyyy-MM-dd HH:mm"])',
    'Time.FromText("١٠:٣٠", [Format="HH:mm"])',
    'Date.FromText("2026-01-05٠")',
    'Date.FromText("٥ Jan 2026")',
]

# Date.FromText(text, culture): the same texts in ten cultures (30 answers, all errors)
CULTURE_CASES = [
    (text, culture)
    for culture in ("en-GB", "de-DE", "ru-RU", "ja-JP", "hi-IN", "pt-BR", "es-ES", "it-IT", "tr-TR", "zh-CN")
    for text in ("٢٠٢٦-٠١-٠٥", "２０２６-０１-０５", "२०२६-०१-०५")
]

# ASCII controls: unchanged values
CONTROL_CASES = [
    ('Date.FromText("2026-01-05")', "V:date:2026-01-05"),
    ('DateTime.FromText("2026-01-05T10:30:00")', "V:datetime:2026-01-05T10:30:00.0000000"),
    ('Time.FromText("10:30")', "V:time:10:30:00.0000000"),
    ('Duration.FromText("1.00:00:00")', "V:duration:1.00:00:00"),
    ('DateTimeZone.FromText("2026-01-05T10:30:00+04:00")', "V:datetimezone:2026-01-05T10:30:00.0000000+04:00"),
    ('Date.FromText("05/01/2026", [Format="dd/MM/yyyy", Culture="en-GB"])', "V:date:2026-01-05"),
]


@pytest.mark.parametrize("expression", ERROR_CASES)
def test_non_ascii_digit_text_is_an_error(expression):
    assert evaluate_to_text(f'try {expression} otherwise "E"') == E


@pytest.mark.parametrize("expression", ERROR_CASES)
def test_raw_non_ascii_digit_text_raises_an_error_not_a_value(expression):
    out = evaluate_to_text(expression)
    assert out.startswith("ERR:"), out


@pytest.mark.parametrize("text,culture", CULTURE_CASES)
def test_date_from_text_in_other_cultures_is_an_error(text, culture):
    assert evaluate_to_text(f'try Date.FromText("{text}", "{culture}") otherwise "E"') == E


@pytest.mark.parametrize("expression,expected", CONTROL_CASES)
def test_ascii_digits_are_unchanged(expression, expected):
    assert evaluate_to_text(expression) == expected


def test_changed_type_first_cell_is_an_error_second_is_the_date():
    for type_name, expected in (("date", "date:2026-01-06"), ("datetime", "datetime:2026-01-06T00:00:00.0000000")):
        script = (f'Table.Column(Table.TransformColumnTypes(#table({{"d"}},{{{{"٢٠٢٦-٠١-٠٥"}},{{"2026-01-06"}}}}),'
                  f'{{{{"d", type {type_name}}}}}), "d")')
        out = evaluate_to_text(f'{{try {script}{{0}} otherwise "E", {script}{{1}}}}')
        assert out == f'V:list:[text:"E",{expected}]', out
