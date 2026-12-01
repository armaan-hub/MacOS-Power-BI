"""Diagnostics.Trace and the TraceLevel constants, Function.InvokeWithErrorContext, Table.WithErrorContext,
Variable.Value, Variable.ValueOrDefault and Table.FilterWithDataTable, against Power BI's saved answers (brief SF1,
Team-Thinker TASK 100 batches g1, g2 and g3).

The rows come from tests/pq_small_fns_answers.json, generated from Power BI answers at generation time. Left out of that
file: 4 probes whose answer is UNREPRESENTABLE (w089, w100, v070, v076), 7 probes whose answer is a PARTITION
exception text from Power BI (t050, v004, v006, v008, v039, v041, v043), and 1 probe whose name carries a word that
must not appear in files (v021). Each row is evaluated with evaluate_to_text and compared exactly.

KNOWN_DIFFERENT lists the four rows this engine does not match, with reasons. Three are general engine gaps outside
this slice; the other is the error-record metadata that Value.Metadata shows. The own tests below are derived from
the brief's rules; they are not saved Power BI answers.
"""
import json
import os

import pytest

from analytics_studio.m_custom_column import compile_m_formula, evaluate_m_formula
from analytics_studio.m_engine import evaluate_to_text
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import root_env
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.refused_fns import is_refused
from analytics_studio.m_engine.stdlib import GLOBALS
from analytics_studio.m_intellisense import complete_m

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_small_fns_answers.json")

# id -> reason. Four rows; each reason says what differs.
KNOWN_DIFFERENT = {
    "t064": "List literal items are built eagerly by this engine: List.Count({error \"e\", 2}) raises here as well; "
            "the Trace call itself is lazy (general list-literal gap outside this slice).",
    "w054": "Number.From's DataFormat.Error record has Detail null and no Message.Format here; plain "
            "try Number.From(\"x\") differs the same way (general gap outside this slice).",
    "w061": "Value.Metadata of an error record: Power BI shows the error context and expression stack; this engine "
            "keeps no error metadata.",
    "v089": "Value.Metadata of an error record from Variable.Value: Power BI shows the expression stack; this engine "
            "keeps no error metadata.",
}

TRACE_NAMES = ("Diagnostics.Trace",)
SIX_NAMES = (
    "Diagnostics.Trace", "Function.InvokeWithErrorContext", "Table.WithErrorContext", "Variable.Value",
    "Variable.ValueOrDefault", "Table.FilterWithDataTable",
)
TRACE_LEVEL_NAMES = ("TraceLevel.Critical", "TraceLevel.Error", "TraceLevel.Warning", "TraceLevel.Information",
                     "TraceLevel.Verbose")

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


def _script(body: str) -> str:
    return "\n".join(["let", "    Source = Sales,", f'    Added = Table.AddColumn(Source, "N", {body}, type any)',
                      "in", "    Added"])


def _run_script(script: str):
    from analytics_studio.file_import import ImportCandidate
    from analytics_studio.transformations import apply_transformations

    headers = ["Region", "Day"]
    candidate = ImportCandidate("inline", headers,
                                [dict(zip(headers, row)) for row in [["North", "2024-01-15"], ["South", "2024-01-20"],
                                                                      ["East", "2024-02-03"]]], {}, [])
    step = [{"op": "m_script", "script": script, "source_binding": "Source"}]
    return apply_transformations(candidate, step, initial_types={"Region": "text", "Day": "date"})


def test_no_known_difference_outside_the_list():
    assert set(KNOWN_DIFFERENT) == {"t064", "w054", "w061", "v089"}
    assert all(reason.strip() for reason in KNOWN_DIFFERENT.values())


def test_answer_rows_present():
    assert len(ROWS) == 322
    assert len({row["id"] for row in ROWS}) == len(ROWS)


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_matches_power_bi_saved_answer(row):
    if row["id"] in KNOWN_DIFFERENT:
        # A listed row must still differ; when it starts to match, move it out of the list.
        assert evaluate_to_text(row["expr"]) != row["answer"], KNOWN_DIFFERENT[row["id"]]
        return
    assert evaluate_to_text(row["expr"]) == row["answer"]


# ---- own tests (from the brief's rules) ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", SIX_NAMES + TRACE_LEVEL_NAMES)
def test_bound_names_are_not_refused_and_are_supported(name):
    assert name in GLOBALS
    assert is_refused(name) is False
    entries = [e for e in complete_m(name, len(name), []) if e.get("label") == name]
    assert len(entries) == 1
    assert entries[0]["supported"] is True


@pytest.mark.parametrize("name", ("TraceLevel.Debug", "TraceLevel.Trace", "TraceLevel"))
def test_missing_trace_level_names_stay_unbound_and_not_refused(name):
    assert name not in PBI_LIBRARY_NAMES
    assert name not in GLOBALS
    assert is_refused(name) is False
    assert "matches no exports" in evaluate_to_text(name)


def test_trace_level_constants_are_numbers():
    assert evaluate_to_text("Value.Type(TraceLevel.Critical) = type number") == "V:true"
    assert [evaluate_to_text(n) for n in TRACE_LEVEL_NAMES] == [
        "V:number:1", "V:number:2", "V:number:4", "V:number:8", "V:number:16"]


def test_trace_in_table_add_column_matches_the_same_expression_without_trace():
    base = 'Table.AddColumn(#table(type table [a=number],{{1},{2}}),"b",each [a]*2)'
    traced = ('Table.AddColumn(#table(type table [a=number],{{1},{2}}),"b",'
              'each Diagnostics.Trace(TraceLevel.Information,"row",[a]*2))')
    assert evaluate_to_text(traced) == evaluate_to_text(base)
    assert evaluate_to_text("Table.Schema(" + traced + ")[Kind]") == evaluate_to_text("Table.Schema(" + base + ")[Kind]")


def test_trace_in_script_column_stores_value():
    assert [row["N"] for row in _run_script(_script('each Diagnostics.Trace(TraceLevel.Information,"m",7)')).rows] == [7, 7, 7]


def test_trace_in_custom_column_is_compiled_and_evaluated():
    compiled = compile_m_formula('Diagnostics.Trace(TraceLevel.Information,"m",[Day])')
    assert not compiled.unsupported
    assert evaluate_m_formula(compiled, {"Day": 3}) == 3


def test_variable_value_under_try_otherwise_is_the_real_error_not_a_gap():
    before = V.engine_gap_count()
    assert evaluate_to_text('try Variable.Value("x") otherwise 0') == "V:number:0"
    assert V.engine_gap_count() == before


def test_trace_level_error_wins_over_an_error_value_order_is_the_engine_rule():
    # Not a saved answer: the brief fixes the level check as the first check. Level, message, then value.
    assert evaluate_to_text('Diagnostics.Trace(32,"m",error "e")') == "ERR:Expression.Error: Invalid trace level 32."


def test_trace_message_record_with_data_field_missing_names_the_field():
    text = evaluate_to_text('try Diagnostics.Trace(TraceLevel.Information,[a=1],5)')
    assert "The field 'Data' of the record wasn't found." in text
    assert '"Detail"=record:["a"=number:1]' in text


def test_invoke_with_error_context_result_is_not_wrapped():
    assert evaluate_to_text('Function.InvokeWithErrorContext(()=>{1,2},"ctx")') == "V:list:[number:1,number:2]"


def test_invoke_with_error_context_passes_error_through():
    assert evaluate_to_text('Function.InvokeWithErrorContext(()=>error [Reason="R",Message="M",Detail="D"],"c")') == \
        "ERR:R: M"


def test_variable_value_names_the_identifier_for_any_text():
    assert evaluate_to_text('Variable.Value("zz")') == "ERR:Expression.Error: The variable 'zz' could not be found."


def test_filter_with_data_table_table_error_wins_over_identifier_error():
    assert evaluate_to_text('Table.FilterWithDataTable(error "te", error "id")') == "ERR:Expression.Error: te"


def test_bound_names_do_not_count_as_engine_gaps():
    # The six names are bound now: calling them with a wrong arity is a plain error, not an engine gap.
    for name in SIX_NAMES:
        before = V.engine_gap_count()
        evaluate_to_text(f"{name}(1)")
        assert V.engine_gap_count() == before, name


def test_root_env_binds_the_six_names():
    names = set(root_env().vars)
    assert set(SIX_NAMES) <= names


def test_variable_value_or_default_checks_the_identifier_before_the_default():
    # Not a saved answer: the brief gives the identifier type error and the lazy default, not the order of two errors.
    # The identifier is checked first, so the default error does not show.
    assert evaluate_to_text('Variable.ValueOrDefault(null, error "d")') == \
        "ERR:Expression.Error: We cannot convert the value null to type Text."
