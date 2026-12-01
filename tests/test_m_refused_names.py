"""Refused and out-of-scope Power Query library names: an explicit ERR with the reason, never "matches no exports".

The expectations below are literal on purpose: a dropped name, a changed reason or a wrongly added name must fail here.
Names still to be implemented (IMPLEMENT in the Power BI answer check) stay unbound and must keep the unbound error.
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.date_fns import _CLOCK_NAMES, CLOCK_GLOBALS
from analytics_studio.m_engine.evaluator import root_env
from analytics_studio.m_engine.refused_fns import REFUSAL_REASONS, REFUSED_GLOBALS, REFUSED_NAMES

CLOCK_PHRASE = "depends on the clock or the machine's time zone"

EXPECTED_REASONS = {
    "identity": "identity expressions are not supported at runtime",
    "internals": "it reads engine internals and its answer is not repeatable",
    "connection": "it needs a live data source connection",
    "metric": "Power BI's similarity score is not a published formula",
    "cube": "it needs an Analysis Services cube source",
    "plumbing": "it is a hook for connector authors, not for report queries",
}

EXPECTED_COUNTS = {"identity": 4, "internals": 12, "connection": 2, "metric": 4, "cube": 16, "plumbing": 23}

CLOCK_N_NAMES = (
    "Date.IsInNextNDays", "Date.IsInNextNWeeks", "Date.IsInNextNMonths", "Date.IsInNextNQuarters",
    "Date.IsInNextNYears", "Date.IsInPreviousNDays", "Date.IsInPreviousNWeeks", "Date.IsInPreviousNMonths",
    "Date.IsInPreviousNQuarters", "Date.IsInPreviousNYears", "DateTime.IsInNextNHours", "DateTime.IsInNextNMinutes",
    "DateTime.IsInNextNSeconds", "DateTime.IsInPreviousNHours", "DateTime.IsInPreviousNMinutes",
    "DateTime.IsInPreviousNSeconds",
)

IMPLEMENT_NAMES = (
    "Diagnostics.Trace", "Function.InvokeWithErrorContext", "Geography.FromWellKnownText",
    "Geography.ToWellKnownText", "GeographyPoint.From", "Geometry.FromWellKnownText", "Geometry.ToWellKnownText",
    "GeometryPoint.From", "Table.FilterWithDataTable", "Table.WithErrorContext", "Type.ReplaceTableKeys",
    "Variable.Value", "Variable.ValueOrDefault", "Xml.Document", "Xml.Tables",
)

# The 33 clock names refused before this slice: their text must not change.
OLD_CLOCK_SAMPLES = {
    "DateTime.LocalNow": "ERR:Expression.Error: The DateTime.LocalNow (depends on the clock or the machine's time zone) is not supported by this engine yet.",
    "Date.IsInCurrentDay": "ERR:Expression.Error: The Date.IsInCurrentDay (depends on the clock or the machine's time zone) is not supported by this engine yet.",
}


def _text(name: str) -> str:
    return evaluate_to_text(f"{name}(1)")


def test_refused_name_counts_per_category() -> None:
    assert len(REFUSED_NAMES) == 61
    counts: dict[str, int] = {}
    for category in REFUSED_NAMES.values():
        counts[category] = counts.get(category, 0) + 1
    assert counts == EXPECTED_COUNTS


def test_refusal_reasons_are_exact() -> None:
    assert REFUSAL_REASONS == EXPECTED_REASONS


def test_refused_names_and_globals_have_the_same_keys() -> None:
    assert set(REFUSED_GLOBALS) == set(REFUSED_NAMES)


@pytest.mark.parametrize("name", sorted(REFUSED_NAMES))
def test_each_refused_name_raises_its_category_reason(name: str) -> None:
    text = _text(name)
    reason = EXPECTED_REASONS[REFUSED_NAMES[name]]
    assert text == f"ERR:Expression.Error: The {name} ({reason}) is not supported by this engine yet.", text


@pytest.mark.parametrize("name", CLOCK_N_NAMES)
def test_each_clock_n_name_raises_the_clock_reason(name: str) -> None:
    assert name in _CLOCK_NAMES
    text = _text(name)
    assert text == f"ERR:Expression.Error: The {name} ({CLOCK_PHRASE}) is not supported by this engine yet.", text


def test_clock_n_names_are_in_clock_globals_and_root_env() -> None:
    env = root_env().vars
    for name in CLOCK_N_NAMES:
        assert name in CLOCK_GLOBALS
        assert name in env


def test_old_clock_names_text_unchanged() -> None:
    for name, expected in OLD_CLOCK_SAMPLES.items():
        assert _text(name) == expected, name


def test_each_refused_name_is_registered_in_root_env() -> None:
    env = root_env().vars
    for name in REFUSED_NAMES:
        assert name in env, name


def test_refused_and_clock_and_implement_names_are_disjoint() -> None:
    assert not (set(REFUSED_NAMES) & set(CLOCK_N_NAMES))
    assert not (set(REFUSED_NAMES) & set(IMPLEMENT_NAMES))
    assert not (set(CLOCK_N_NAMES) & set(IMPLEMENT_NAMES))
    assert not (set(REFUSED_NAMES) & set(_CLOCK_NAMES))


@pytest.mark.parametrize("name", IMPLEMENT_NAMES)
def test_implement_names_stay_unbound(name: str) -> None:
    assert name not in REFUSED_NAMES
    assert name not in root_env().vars
    assert "matches no exports" in _text(name), name


# ---- MA3: a refused name refuses for ANY number of arguments (the refusal is variadic) ----

ARG_SHAPES = ("", "1", "1, 2", "1, 2, 3, 4, 5", "1, 2, 3, 4, 5, 6")
# One sample per category, taken from the real sets (not a literal list of names).
CATEGORY_SAMPLES = {
    category: sorted(name for name, cat in REFUSED_NAMES.items() if cat == category)[0]
    for category in EXPECTED_REASONS
}
CLOCK_SAMPLE = sorted(n for n in _CLOCK_NAMES if not n.endswith(".FromFileTime"))[0]
ALL_SAMPLES = {**CATEGORY_SAMPLES, "clock": CLOCK_SAMPLE}
# Two of the 33 old clock names (refused before MA1) with two arguments: their text must not change.
OLD_CLOCK_TWO_ARG_SAMPLES = ("Date.IsInCurrentDay", "Time.IsInNextHour")


def _refusal_text(name: str, reason: str) -> str:
    return f"ERR:Expression.Error: The {name} ({reason}) is not supported by this engine yet."


def _reason_of(category: str) -> str:
    return CLOCK_PHRASE if category == "clock" else EXPECTED_REASONS[category]


@pytest.mark.parametrize("category", sorted(ALL_SAMPLES))
@pytest.mark.parametrize("args", ARG_SHAPES)
def test_refused_sample_refuses_for_any_argument_count(category: str, args: str) -> None:
    name = ALL_SAMPLES[category]
    assert _text_with(name, args) == _refusal_text(name, _reason_of(category)), (name, args)


@pytest.mark.parametrize("category", sorted(ALL_SAMPLES))
@pytest.mark.parametrize("args", ARG_SHAPES)
def test_refused_sample_through_let_bound_alias(category: str, args: str) -> None:
    name = ALL_SAMPLES[category]
    text = evaluate_to_text(f"let f = {name} in f({args})")
    assert text == _refusal_text(name, _reason_of(category)), (name, args, text)


@pytest.mark.parametrize("category", sorted(ALL_SAMPLES))
def test_refused_sample_inside_try_is_counted_as_an_engine_gap(category: str) -> None:
    # try ... otherwise catches the refusal (Power Query semantics), so the value is the otherwise value. The engine
    # gap counter must still move, because the custom column path refuses on that count (see test_m_custom_column).
    name = ALL_SAMPLES[category]
    before = V.engine_gap_count()
    assert evaluate_to_text(f"try {name}(1, 2, 3, 4, 5) otherwise 7") == "V:number:7"
    assert V.engine_gap_count() > before


@pytest.mark.parametrize("name", OLD_CLOCK_TWO_ARG_SAMPLES)
def test_old_clock_name_two_argument_call_gives_the_clock_reason(name: str) -> None:
    assert name in _CLOCK_NAMES and name not in CLOCK_N_NAMES
    assert _text_with(name, "1, 2") == _refusal_text(name, CLOCK_PHRASE)


@pytest.mark.parametrize("args, count", (("", 0), ("1, 2", 2), ("1, 2, 3, 4, 5", 5)))
def test_from_file_time_keeps_its_fixed_arity_error(args: str, count: int) -> None:
    # FromFileTime has ONE declared parameter (not variadic). Power BI's measured answer for 0 arguments is the arity
    # error (tests/test_m_engine_binary_lines_225.py, batch36_12), so a count other than one keeps that error.
    expected = f"ERR:Expression.Error: {count} arguments were passed to a function which expects 1."
    assert _text_with("DateTime.FromFileTime", args) == expected
    assert _text_with("DateTimeZone.FromFileTime", args) == expected
    assert evaluate_to_text("DateTime.FromFileTime(null)") == "V:null"


SCRIPT_HEADERS = ["Name", "Amount"]
SCRIPT_ROWS = [{"Name": "Alpha", "Amount": 1}, {"Name": "beta", "Amount": 2}]
SCRIPT_TYPES = {"Name": "text", "Amount": "whole_number"}


def test_advanced_editor_script_with_five_argument_fuzzy_join_shows_the_refusal() -> None:
    # The user's path: parse the Advanced Editor script, then apply the m_script step to the table.
    from analytics_studio.power_query_m import parse_m_script
    from analytics_studio.transformations import TransformationError, apply_transformations

    script = "\n".join([
        "let",
        '    Source = #"Sales",',
        '    Fuzzy = Table.FuzzyJoin(Source, Source, {"Name"}, {"Name"}, JoinKind.Inner, [Threshold = 0.5], 1)',
        "in",
        "    Fuzzy",
    ])
    steps = parse_m_script(script, "Sales", initial_column_types=SCRIPT_TYPES)
    candidate = ImportCandidate("inline", list(SCRIPT_HEADERS), [dict(r) for r in SCRIPT_ROWS],
                                {"source_id": "ma3-script"}, [])
    with pytest.raises(TransformationError) as raised:
        apply_transformations(candidate, steps)
    assert str(raised.value) == (
        "The Table.FuzzyJoin (Power BI's similarity score is not a published formula) is not supported by this engine yet.")


def test_refused_functions_declare_variadic_optional_parameter() -> None:
    # The declared signature (what Function metadata reads): one optional parameter, variadic so that any count reaches
    # the refusal. A required parameter would make a zero-argument call an arity error again.
    # DateTime.FromFileTime keeps its declared required fileTime parameter (Power BI's signature); its count rule is
    # covered by test_datetime_from_file_time_refuses_for_any_count_but_null_stays_null.
    for name in list(REFUSED_NAMES) + [n for n in _CLOCK_NAMES if not n.endswith(".FromFileTime")]:
        fn = root_env().vars[name]
        assert fn.variadic is True, name
        assert len(fn.params) == 1 and fn.params[0].optional is True, name


def test_fuzzy_join_five_argument_call_gives_the_refusal_text() -> None:
    text = evaluate_to_text('Table.FuzzyJoin(1, 2, {"a"}, {"a"}, JoinKind.Inner)')
    assert text == ("ERR:Expression.Error: The Table.FuzzyJoin (Power BI's similarity score is not a published formula) "
                    "is not supported by this engine yet.")


def _text_with(name: str, args: str) -> str:
    return evaluate_to_text(f"{name}({args})")


# MA4 script path: an Advanced Editor script (m_script step) must refuse a refused name anywhere in its cells, including
# inside try ... otherwise, where the value would otherwise be stored. A genuine error (no engine gap) still stores.
SCRIPT_STEP_HEADERS = ["Region", "Day"]
SCRIPT_STEP_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_STEP_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]
SCRIPT_STEP_GAP_TEXT = "The M script uses a function that is not supported by this engine yet."
SCRIPT_STEP_FORMS = {
    "try_otherwise": "each try {n}([Day], 5) otherwise false",
    "one_argument_try_otherwise": "each try {n}([Day]) otherwise false",
    "plain_call": "each {n}([Day], 5)",
    "try_has_error": "each try {n}([Day], 5)[HasError]",
    "list_transform": "each List.Transform({{1}}, each {n}([Day], 5))",
}


def _script_step_text(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "f", {body}, type any)', "in",
                      "    Added"])


def _run_script_step(script: str):
    from analytics_studio.transformations import apply_transformations

    candidate = ImportCandidate("inline", list(SCRIPT_STEP_HEADERS), [dict(zip(SCRIPT_STEP_HEADERS, row)) for row in
                                                                   SCRIPT_STEP_RAW], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types=SCRIPT_STEP_TYPES)


@pytest.mark.parametrize("category", sorted(ALL_SAMPLES))
@pytest.mark.parametrize("form", sorted(SCRIPT_STEP_FORMS))
def test_script_step_refuses_refused_name_and_stores_nothing(category: str, form: str) -> None:
    from analytics_studio.transformations import TransformationError

    script = _script_step_text(SCRIPT_STEP_FORMS[form].format(n=ALL_SAMPLES[category]))
    with pytest.raises(TransformationError) as raised:
        _run_script_step(script)
    assert "is not supported by this engine yet." in str(raised.value), (form, category, str(raised.value))


@pytest.mark.parametrize("form", sorted(SCRIPT_STEP_FORMS))
def test_script_step_refusal_names_the_function_or_is_the_generic_gap_text(form: str) -> None:
    from analytics_studio.transformations import TransformationError

    name = ALL_SAMPLES["clock"]
    with pytest.raises(TransformationError) as raised:
        _run_script_step(_script_step_text(SCRIPT_STEP_FORMS[form].format(n=name)))
    specific = _refusal_text(name, _reason_of("clock"))[len("ERR:Expression.Error: "):]
    assert str(raised.value) in (SCRIPT_STEP_GAP_TEXT, specific), (form, str(raised.value))


def test_script_step_transform_columns_with_refused_name_is_refused() -> None:
    from analytics_studio.transformations import TransformationError

    name = ALL_SAMPLES["clock"]
    script = "\n".join(["let", "    Source = Sales,",
                        f'    Changed = Table.TransformColumns(Source, {{{{"Region", each {name}([Day], 5)}}}})',
                        "in", "    Changed"])
    with pytest.raises(TransformationError) as raised:
        _run_script_step(script)
    assert "is not supported by this engine yet." in str(raised.value)


def test_script_step_control_real_error_in_try_otherwise_still_stores() -> None:
    script = _script_step_text('each try Number.FromText("x") otherwise 0')
    result = _run_script_step(script)
    assert [row["f"] for row in result.rows] == [0, 0, 0]
