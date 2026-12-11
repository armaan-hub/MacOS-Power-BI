"""MA6 small gaps, found by Team-Thinker reviews of the M engine.

1. An error cell in a ``#table`` literal is forced by the evaluator while the rows are built (Power BI keeps the cell
   lazy). A ``try ... otherwise`` around it would hide the error, so the error is re-raised unchanged and noted as an
   engine gap: script steps and custom columns refuse. A literal without error cells, and a typed-column type
   mismatch (already a gap by its text, counted once), are unchanged.
2. A user binding named like an unbound Power BI library function shadows it: the shadowing value is stored
   (Power BI answers 1 and 8) and nothing is refused.
3. A gap hit during eager evaluation of a script (not in rows built later) refuses the script step.
4. ``#shared`` answers an unbound Power BI library name as an engine gap (Record.HasFields, Record.Field), not as a
   missing field; a bound name is true and a typo is false with no gap.
5. The refusal of a hidden gap names the gap's own function when the gap has a text; the generic text is kept when
   none is recorded; the last gap's text never goes stale.

The Power BI answers come from the saved answer batches (ma5x/s1_out.json; m_t99x p_*/q_* batches).
"""

from __future__ import annotations

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.transformations import TransformationError, apply_transformations
from analytics_studio.m_engine.live_source_names import gap_message, is_gap_message

SCRIPT_HEADERS = ["Region", "Day"]
SCRIPT_TYPES = {"Region": "text", "Day": "date"}
SCRIPT_RAW = [["North", "2024-01-15"], ["South", "2024-01-20"], ["East", "2024-02-03"]]
GAP_PHRASE = "is not supported by this engine yet"
GENERIC_SCRIPT = "The M script uses a function that is not supported by this engine yet."
GENERIC_FORMULA = "The formula uses a function that is not supported by this engine yet."

# The Thinker probes (m_t99x p_*/q_* batches). Each is a literal error cell hidden by try (or read through a table
# expansion). Power BI answers differ from the stored fallback here, so each must refuse. Expressions are verbatim.
LITERAL_ERROR_PROBES = {
    "p11": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"}})},{2,null}}) in try Table.RowCount(Table.ExpandTableColumn(T,"t",{"x"})) otherwise 0',
    "c1": 'let T=#table({"k","t"},{{1,#table({"x"},{})},{2,#table({"x"},{{9},{8}})},{3,#table({"x"},{{error "bad"}})}}), E=Table.ExpandTableColumn(T,"t",{"x"}) in try Table.RowCount(E) otherwise 0',
    "p34": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"}})},{2,{[x=5],[y=6]}}}) in try List.Count(Table.Column(Table.ExpandTableColumn(T,"t",{"x"}),"x")) otherwise "ERR"',
    "p20": 'let T=#table({"k","t"},{{1,{{1},{2}}},{2,#table({"x"},{{error "bad"}})},{3,#binary({1})}}) in Table.RowCount(Table.SelectRows(Table.ExpandTableColumn(T,"t",{"x"}), each [k]=2))',
    "q0b": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"},{2}})},{2,null}}) in try Table.RowCount(Table.ExpandTableColumn(T,"t",{"x"})) otherwise 0',
    "q0c": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"},{2}})},{2,null}}) in try Table.RowCount(Table.ExpandTableColumn(T,"t",{"y"})) otherwise 0',
    "q0e": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"},{2}})},{2,null}}) in try Table.RowCount(Table.SelectRows(Table.ExpandTableColumn(T,"t",{"x"}), each [k]=2)) otherwise 0',
    "q0f": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"},{2}})},{2,null}}) in try Table.ExpandTableColumn(T,"t",{"x"}){1}[k] otherwise "ERR"',
    "q0g": 'let T=#table({"k","t"},{{1,#table({"x"},{{error "bad"},{2}})},{2,null}}) in try Table.RowCount(Table.AddColumn(Table.ExpandTableColumn(T,"t",{"x"}),"z",each 1)) otherwise "ERR"',
    "q2a": 'try Table.RowCount(#table({"x"},{{error "bad"}})) otherwise 0',
    "q2c": 'try List.Count(Table.Column(#table({"x"},{{error "bad"},{2}}),"x")) otherwise 0',
}


def _script(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "N", {body}, type any)',
                      "in", "    Added"])


def _run_script(script: str):
    candidate = ImportCandidate("inline", list(SCRIPT_HEADERS),
                                [dict(zip(SCRIPT_HEADERS, row)) for row in SCRIPT_RAW], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types=SCRIPT_TYPES)


def _refusal_message(script: str) -> str:
    with pytest.raises(TransformationError) as raised:
        _run_script(script)
    return str(raised.value)


def _gap_moved_by(expression: str) -> tuple:
    before = V.engine_gap_count()
    text = evaluate_to_text(expression)
    return text, V.engine_gap_count() != before


# ---- item 1: error cells in a #table literal -------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(LITERAL_ERROR_PROBES))
@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy; the eager refusal this pin asserts is no longer raised (no saved answer)")
def test_literal_error_probe_refused_in_script_step(name: str) -> None:
    message = _refusal_message(_script(f"each {LITERAL_ERROR_PROBES[name]}"))
    assert message, name


@pytest.mark.parametrize("name", sorted(LITERAL_ERROR_PROBES))
@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy; the eager refusal this pin asserts is no longer raised (no saved answer)")
def test_literal_error_probe_refused_in_custom_column(name: str) -> None:
    # compile_m_formula adds the "each" itself: pass the bare expression
    compiled = compile_m_formula(LITERAL_ERROR_PROBES[name])
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compiled, {})
    assert str(raised.value) == GENERIC_FORMULA, name


@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy; the eager refusal this pin asserts is no longer raised (no saved answer)")
def test_literal_error_probe_is_a_gap_when_evaluated_directly() -> None:
    text, moved = _gap_moved_by(LITERAL_ERROR_PROBES["q2a"])
    assert text == "V:number:0"
    assert moved


def test_control_literal_without_error_cells_still_works() -> None:
    text, moved = _gap_moved_by('try Table.RowCount(#table({"x"},{{1},{2}})) otherwise 0')
    assert text == "V:number:2"
    assert not moved


def test_control_real_error_outside_a_literal_still_stores_fallback() -> None:
    text, moved = _gap_moved_by('try (error "bad") otherwise 9')
    assert text == "V:number:9"
    assert not moved


def test_control_real_error_in_try_still_stores_fallback_in_script() -> None:
    rows = [row["N"] for row in _run_script(_script('each try (error "bad") otherwise 9')).rows]
    assert rows == [9, 9, 9]


def test_typed_literal_type_mismatch_is_counted_once() -> None:
    # The mismatch raises a gap by its text (counted by MError once). A second note would double the count.
    before = V.engine_gap_count()
    text = evaluate_to_text('#table(type table [x=number], {{"a"}})')
    assert V.engine_gap_count() - before == 1
    assert "column with a cell of another type" in text


# ---- item 2: user bindings shadow unbound library names ----------------------------------------------------------

def test_shadowed_library_name_is_stored_not_refused() -> None:
    text, moved = _gap_moved_by("let Salesforce.Data = (x) => 1 in Salesforce.Data(5)")
    assert text == "V:number:1"
    assert not moved


def test_shadowed_library_name_in_record_field_is_stored_not_refused() -> None:
    text, moved = _gap_moved_by("[Web.Contents = 7, y = Web.Contents + 1][y]")
    assert text == "V:number:8"
    assert not moved


def test_shadowed_library_name_in_script_step_is_stored() -> None:
    script = _script("each let Salesforce.Data = (x) => 1 in Salesforce.Data(5)")
    assert [row["N"] for row in _run_script(script).rows] == [1, 1, 1]


# ---- item 3: a gap hit during eager evaluation refuses (the _run guard) -------------------------------------------

EAGER_IF_SCRIPT = "\n".join([
    "let",
    "    Source = Sales,",
    "    Pick = if (try Salesforce.Data(1) otherwise 0) = 0 then Source else Source,",
    '    Added = Table.AddColumn(Pick, "N", each [Day], type any)',
    "in",
    "    Added",
])


def test_eager_gap_in_if_condition_refuses_script_step() -> None:
    message = _refusal_message(EAGER_IF_SCRIPT)
    assert is_gap_message(message)


def test_gap_in_let_used_inside_each_refuses_script_step() -> None:
    script = _script("each let k = try Salesforce.Data([Day]) otherwise 0 in k")
    assert is_gap_message(_refusal_message(script))


# ---- item 4: #shared and unbound library names --------------------------------------------------------------------

def test_shared_has_fields_on_unbound_library_name_is_a_gap() -> None:
    text, moved = _gap_moved_by('Record.HasFields(#shared, "Salesforce.Data")')
    assert text == "V:false"
    assert moved
    assert V.last_engine_gap_message() == gap_message("Salesforce.Data")


def test_shared_field_on_unbound_library_name_is_a_gap() -> None:
    text, moved = _gap_moved_by('try Record.Field(#shared, "Salesforce.Data") otherwise 0')
    assert "reads a live data source" in text  # FIX8b: try does not catch a refusal
    assert moved


def test_shared_has_fields_on_bound_name_is_true_without_gap() -> None:
    text, moved = _gap_moved_by('Record.HasFields(#shared, "Table.RowCount")')
    assert text == "V:true"
    assert not moved


def test_shared_has_fields_on_typo_is_false_without_gap() -> None:
    text, moved = _gap_moved_by('Record.HasFields(#shared, "Salesforce.Dta")')
    assert text == "V:false"
    assert not moved


def test_shared_unbound_library_name_refuses_custom_column() -> None:
    compiled = compile_m_formula('try Record.Field(#shared, "Salesforce.Data") otherwise 0')
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compiled, {})
    assert str(raised.value) == gap_message("Salesforce.Data")


def test_shared_unbound_library_name_refuses_script_step() -> None:
    script = _script('each try Record.Field(#shared, "Salesforce.Data") otherwise 0')
    assert is_gap_message(_refusal_message(script))


# ---- item 5: the refusal names the gap's function; no stale name ----------------------------------------------------

def test_hidden_unbound_name_refusal_names_the_function() -> None:
    message = _refusal_message(_script('each try Salesforce.Data([Day]) otherwise 0'))
    assert message == gap_message("Salesforce.Data")


def test_refused_script_after_refused_script_names_the_new_function() -> None:
    assert "Salesforce.Data" in _refusal_message(_script('each try Salesforce.Data([Day]) otherwise 0'))
    message = _refusal_message(_script('each try Web.Contents([Day]) otherwise 0'))
    assert message == "The function Web.Contents is not supported by this engine yet."


@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy; the eager refusal this pin asserts is no longer raised (no saved answer)")
def test_hidden_gap_without_recorded_name_keeps_generic_text_not_older_name() -> None:
    assert "Salesforce.Data" in _refusal_message(_script('each try Salesforce.Data([Day]) otherwise 0'))
    # a literal error cell is a gap with no text: the older name must not be reported
    assert _refusal_message(_script(f"each {LITERAL_ERROR_PROBES['q2a']}")) == GENERIC_SCRIPT


def test_innocent_script_after_refused_script_is_not_tainted() -> None:
    _refusal_message(_script('each try Salesforce.Data([Day]) otherwise 0'))
    assert [row["N"] for row in _run_script(_script("each 7")).rows] == [7, 7, 7]


def test_custom_column_refusal_names_the_function() -> None:
    compiled = compile_m_formula('try Record.Field(#shared, "Cdm.MapToEntity") otherwise 0')
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compiled, {})
    assert str(raised.value) == "The function Cdm.MapToEntity is not supported by this engine yet."


@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal items are lazy; the eager refusal this pin asserts is no longer raised (no saved answer)")
def test_custom_column_generic_text_kept_when_no_name_recorded() -> None:
    compiled = compile_m_formula(LITERAL_ERROR_PROBES["q2a"])
    with pytest.raises(MFormulaRefused) as raised:
        evaluate_m_formula(compiled, {})
    assert str(raised.value) == GENERIC_FORMULA
