"""FIX13 (corpus8): culture text for Text.From, Date.ToText and Number.ToText, and the Date.FromText month-name shapes.

Every expected value is a Power BI answer (corpus8 saved answers). A combination the engine has no measured data for
keeps its explicit refusal.
"""
import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def _text(expr: str, want: str) -> None:
    assert _run(expr) == f'V:text:"{want}"', (expr, _run(expr))


def _date(expr: str, want: str) -> None:
    assert _run(expr) == f"V:date:{want}", (expr, _run(expr))


def _number(expr: str, want: str) -> None:
    assert _run(expr) == f"V:number:{want}", (expr, _run(expr))


def _refused(expr: str) -> None:
    assert _run(expr).startswith("ERR:"), (expr, _run(expr))


# ---- Number.ToText and Number.FromText for ar-AE and en-AE ----------------------------------------------------------

@pytest.mark.parametrize("expr, want", [
    ('Number.ToText(1234567.891, "N2", "ar-AE")', "1,234,567.89"),
    ('Number.ToText(1234567.891, "N2", "en-AE")', "1,234,567.89"),
    ('Number.ToText(1234567, "N0", "ar-SA")', "1,234,567"),
    ('Number.ToText(1234.5, "F2", "ar-AE")', "1234.50"),
    ('Number.ToText(0.256, "P1", "ar-AE")', "25.6%"),
    ('Number.ToText(1234.5, null, "ar-AE")', "1234.5"),
    ('Number.ToText(1234.5, "N2", "en-GB")', "1,234.50"),
    ('Text.From(1234.5, "ar-AE")', "1234.5"),
])
def test_number_text_measured_cases(expr, want):
    _text(expr, want)


def test_number_from_text_en_ae():
    _number('Number.FromText("1,234.50", "en-AE")', "1234.5")


def test_number_text_ar_ae_other_formats_refuse():
    for expr in ('Number.ToText(1234.5, "N3", "ar-AE")', 'Number.ToText(1234.5, "C2", "ar-AE")',
                 'Number.ToText(1234.5, "E2", "ar-AE")'):
        _refused(expr)


# ---- Text.From with a culture ----------------------------------------------------------------------------------

@pytest.mark.parametrize("expr, want", [
    ('Text.From(1234.5)', "1234.5"),
    ('Text.From(1234.5, "en-GB")', "1234.5"),
    ('Text.From(1234.5, "de-DE")', "1234,5"),
    ('Text.From(1234.5, "ar-AE")', "1234.5"),
    ('Text.From(#date(2026, 3, 5), "en-GB")', "05/03/2026"),
    ('Text.From(#date(2026, 3, 5), "en-US")', "3/5/2026"),
    ('Text.From(#date(2026, 3, 5), "de-DE")', "05.03.2026"),
    ('Text.From(#date(2026, 3, 5))', "3/5/2026"),
    ('Text.From(#datetime(2026, 3, 5, 14, 30, 0))', "3/5/2026 2:30:00 PM"),
    ('Text.From(#duration(1, 2, 3, 4))', "1.02:03:04"),
    ('Text.From(12.50)', "12.5"),
    ('Text.From(0.1 + 0.2)', "0.30000000000000004"),
    ('Text.From(1000000000000000)', "1000000000000000"),
    ('Text.From(true)', "true"),
])
def test_text_from_measured_cases(expr, want):
    _text(expr, want)


def test_text_from_null_is_null():
    assert _run('Text.From(null)') == "V:null", _run('Text.From(null)')


def test_text_from_unmeasured_culture_refuses():
    _refused('Text.From(1234.5, "fr-FR")')
    _refused('Text.From(#date(2026, 3, 5), "ja-JP")')


# ---- Date.ToText with a culture --------------------------------------------------------------------------------

@pytest.mark.parametrize("expr, want", [
    ('Date.ToText(#date(2026, 3, 5), "dd-MMM-yyyy", "en-GB")', "05-Mar-2026"),
    ('Date.ToText(#date(2026, 3, 5), "MMMM yyyy", "en-GB")', "March 2026"),
    ('Date.ToText(#date(2026, 3, 5), "dddd", "en-GB")', "Thursday"),
    ('Date.ToText(#date(2026, 3, 5), "d MMM yyyy", "en-GB")', "5 Mar 2026"),
    ('Date.ToText(#date(2026, 3, 5), "dd-MMM-yyyy", "de-DE")', "05-Mrz-2026"),
    ('Date.ToText(#date(2026, 3, 5), "MMMM yyyy", "de-DE")', "März 2026"),
    ('Date.ToText(#date(2026, 3, 5), "dddd", "de-DE")', "Donnerstag"),
    ('Date.ToText(#date(2026, 3, 5), "dd-MMM-yyyy", "fr-FR")', "05-mars-2026"),
    ('Date.ToText(#date(2026, 3, 5), "MMMM yyyy", "fr-FR")', "mars 2026"),
    ('Date.ToText(#date(2026, 3, 5), "dddd", "fr-FR")', "jeudi"),
    ('Date.ToText(#date(2026, 3, 5), "dd-MMM-yyyy", "en-AE")', "05-Mar-2026"),
    ('Date.ToText(#date(2026, 3, 5), "MMMM yyyy", "en-AE")', "March 2026"),
    ('Date.ToText(#date(2026, 3, 5), "dddd", "en-AE")', "Thursday"),
    ('Date.ToText(#date(2026, 3, 5), [Format = "dd-MMM-yyyy", Culture = "en-GB"])', "05-Mar-2026"),
    ('DateTime.ToText(#datetime(2026, 3, 5, 14, 5, 9), "yyyy-MM-dd HH:mm:ss")', "2026-03-05 14:05:09"),
])
def test_date_text_measured_cases(expr, want):
    _text(expr, want)


def test_date_text_en_ae_default_short_date_refuses():
    _refused('Date.ToText(#date(2026, 3, 5), "d MMM yyyy", "en-AE")')


# ---- Date.FromText month-name shapes ---------------------------------------------------------------------------

@pytest.mark.parametrize("expr", [
    'Date.FromText("5 Mar 2026")',
    'Date.FromText("05 Mar 2026")',
    'Date.FromText("5 Mar 2026", [Format = "d MMM yyyy", Culture = "en-US"])',
    'Date.FromText("2026-03-05", [Format = "yyyy-MM-dd"])',
    'Date.FromText("05/03/2026", [Format = "dd/MM/yyyy", Culture = "en-US"])',
    'Date.FromText("5-Mar-26", [Format = "d-MMM-yy", Culture = "en-US"])',
    'Date.FromText("05/03/2026", "en-GB")',
    'Date.FromText("05.03.2026", "de-DE")',
    'Date.FromText("12/31/2025", "en-US")',
    'Date.FromText("20260305")',
    'Date.From("5-Mar-26")',
    'Date.From("March 5, 2026")',
])
def test_date_from_text_measured_shapes(expr):
    _date(expr, "2026-03-05" if "12/31" not in expr else "2025-12-31")


def test_date_from_text_slash_day_first_on_iso_text_is_error():
    _refused('Date.FromText("2026-03-05", [Format = "dd/MM/yyyy", Culture = "en-US"])')


def test_date_from_text_invalid_dates_are_errors():
    for expr in ('Date.FromText("2026-02-30")', 'Date.FromText("2025-02-29")',
                 'Date.FromText("31/12/2025", "en-US")'):
        _refused(expr)


# ---- FIX13 review corrections: ar-AE NaN text and en-AE currency text ------------------------------------------

AR_AE_NAN = "ليس رقمًا"  # Power BI answer (measured): U+0644 U+064A U+0633 U+00A0 U+0631 U+0642 U+0645 U+064B U+0627


def test_number_text_nan_ar_ae_is_arabic_text():
    _text('Number.ToText(Number.NaN, "N2", "ar-AE")', AR_AE_NAN)
    _text('Number.ToText(Number.NaN, "F2", "ar-AE")', AR_AE_NAN)
    _text('Number.ToText(Number.NaN, null, "ar-AE")', AR_AE_NAN)


def test_number_text_nan_en_ae_and_infinity_unchanged():
    _text('Number.ToText(Number.NaN, "N2", "en-AE")', "NaN")
    _text('Number.ToText(Number.PositiveInfinity, "N2", "ar-AE")', "∞")
    _text('Number.ToText(Number.PositiveInfinity, "N2", "en-AE")', "∞")


def test_number_from_text_en_ae_dollar_is_data_format_error():
    for expr in ('Number.FromText("$1,234.5", "en-AE")', 'Number.FromText("$5", "en-AE")'):
        assert _run(expr) == "ERR:DataFormat.Error: We couldn't convert to Number.", (expr, _run(expr))


def test_number_from_text_en_ae_dirham_text_is_data_format_error():
    # FIX18 (CULT2, measured): the dirham text is an error in en-AE (was the refusal before FIX18)
    for expr in ('Number.FromText("د.إ 1,234.5", "en-AE")', 'Number.FromText("د.إ.\u200f5", "en-AE")'):
        assert _run(expr) == "ERR:DataFormat.Error: We couldn't convert to Number.", (expr, _run(expr))


def test_number_from_text_en_ae_other_texts_keep_en_us_rules():
    _number('Number.FromText("12.5%", "en-AE")', "0.125")
    _number('Number.FromText("(1,234.5)", "en-AE")', "-1234.5")
    _number('Number.FromText("1,2", "en-AE")', "12")
