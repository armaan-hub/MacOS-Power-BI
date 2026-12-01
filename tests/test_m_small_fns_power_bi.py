"""Diagnostics.Trace and the TraceLevel constants, Function.InvokeWithErrorContext, Table.WithErrorContext,
Variable.Value, Variable.ValueOrDefault and Table.FilterWithDataTable, against Power BI's saved answers (brief SF1,
Team-Thinker TASK 100 batches g1, g2 and g3; brief SF1b, Team-Thinker TASK 102 batches t, u, v and w).

The rows come from tests/pq_small_fns_answers.json, generated from Power BI answers at generation time (322 rows from
TASK 100, 810 rows from TASK 102 with the id prefix r102-). Left out of the file (listed in SKIPPED_ROWS): 4 probes
whose answer is UNREPRESENTABLE (u159, u160, u224, u225), 1 probe whose answer is a PARTITION exception text (u221),
6 probes that return random values or a clock (t146, t170, u029, u030, u031, u032), 3 probes that name another
library signature or a name this engine does not have (u041, u047, u060), and the 7 TASK 100 probes and 1 probe whose
name carries a word that must not appear in files that were left out before. Each row is evaluated with
evaluate_to_text and compared exactly.

KNOWN_DIFFERENT lists the rows this engine does not match, with reasons: general engine gaps outside this slice (list
and table literal items built eagerly, the Number.FromText error code) and the error-record metadata that
Value.Metadata shows. The own tests below are derived from the brief's rules; they are not saved Power BI answers.
"""
import json
import os

import pytest

from analytics_studio.m_custom_column import MFormulaRefused, compile_m_formula, evaluate_m_formula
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
    "w054": "Number.FromText error fields: this engine does not set Detail \"x\", Message.Format "
            "\"We couldn't convert to Number.\" or ErrorCode \"10041\" (Number.FromText error path, outside this slice).",
    "w061": "Value.Metadata of an error record: Power BI shows the error context and expression stack; this engine "
            "keeps no error metadata.",
    "v089": "Value.Metadata of an error record from Variable.Value: Power BI shows the expression stack; this engine "
            "keeps no error metadata.",
    # TASK 102 rows (r102-).
    "r102-t240": "List literal items are built eagerly by this engine (same gap as t064).",
    "r102-u229": "List literal items are built eagerly by this engine (same gap as t064).",
    "r102-w007": "A list literal inside a Data field is built eagerly by this engine, so its error raises; Power BI "
                 "forces the Data field values one level only (same list literal gap as t064).",
    "r102-u189": "Table literal cells are built eagerly by this engine: an error cell raises when the table is built; "
                 "Power BI keeps the cell lazy (general gap outside this slice).",
    "r102-u190": "Table literal cells are built eagerly by this engine (same gap as u189).",
    "r102-u191": "Table literal cells are built eagerly by this engine (same gap as u189).",
    "r102-v161": "Table literal cells are built eagerly by this engine (same gap as u189).",
    "r102-v162": "Table literal cells are built eagerly by this engine (same gap as u189).",
    "r102-u132": "Number.FromText error fields: this engine does not set Detail \"x\", Message.Format "
                 "\"We couldn't convert to Number.\" or ErrorCode \"10041\" (Number.FromText error path, outside this slice).",
    "r102-u100": "Value.Metadata of an error record from Function.InvokeWithErrorContext: Power BI shows "
                 "Microsoft.Data.Mashup.Error.Context and Expression.Stack; this engine keeps no error metadata.",
    "r102-u108": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u116": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u124": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u134": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u139": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u144": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u146": "Value.Metadata of an error record from Function.InvokeWithErrorContext (same metadata gap as u100).",
    "r102-u145": "Value.Metadata of an error record from a plain function call: Power BI shows Expression.Stack; this "
                 "engine keeps no error metadata.",
    "r102-u147": "Value.Metadata of an error record from Function.InvokeWithErrorContext: Power BI returns the context "
                 "text; this engine keeps no error metadata.",
    "r102-u149": "Value.Metadata of an error record from nested Function.InvokeWithErrorContext: Power BI returns the "
                 "innermost context text; this engine keeps no error metadata.",
    "r104-a0111": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0452": "Table literal cells are built eagerly by this engine: an error cell raises when the "
            "table is built; Power BI keeps the cell lazy (general gap outside this slice, as u189).",
    "r104-a0453": "Table literal cells are built eagerly by this engine: an error cell raises when the "
            "table is built; Power BI keeps the cell lazy (general gap outside this slice, as u189).",
    "r104-a0454": "Table literal cells are built eagerly by this engine: an error cell raises when the "
            "table is built; Power BI keeps the cell lazy (general gap outside this slice, as u189).",
    "r104-a0455": "Table literal cells are built eagerly by this engine: an error cell raises when the "
            "table is built; Power BI keeps the cell lazy (general gap outside this slice, as u189).",
    "r104-a0456": "Table literal cells are built eagerly by this engine: an error cell raises when the "
            "table is built; Power BI keeps the cell lazy (general gap outside this slice, as u189).",
    "r104-a0587": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0590": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0594": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0597": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0601": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0604": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0608": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0611": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0615": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0618": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0622": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0625": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0629": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0632": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0636": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0639": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0643": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0646": "List items are built eagerly by this engine: an error item raises when the list is "
            "built; Power BI keeps the item lazy (same list literal gap as t064; List.Transform "
            "results are built the same way).",
    "r104-a0819": "Number.FromText error fields: this engine does not set Detail \"x\", Message.Format \"We "
            "couldn't convert to Number.\" or ErrorCode \"10041\" (the Number.FromText error path, as "
            "w054 and u132).",
    "r104-a0820": "Number.FromText error fields: this engine does not set Detail \"x\", Message.Format \"We "
            "couldn't convert to Number.\" or ErrorCode \"10041\" (the Number.FromText error path, as "
            "w054 and u132).",
    "r104-a0822": "Number.FromText error fields: this engine does not set Detail \"x\", Message.Format \"We "
            "couldn't convert to Number.\" or ErrorCode \"10041\" (the Number.FromText error path, as "
            "w054 and u132).",
}

# Probes left out of the answers file (see the module docstring). Each id is checked to be absent from ROWS.
SKIPPED_ROWS = {
    "u159": "UNREPRESENTABLE", "u160": "UNREPRESENTABLE", "u224": "UNREPRESENTABLE", "u225": "UNREPRESENTABLE",
    "u221": "PARTITION exception text",
    "t146": "random value (Text.NewGuid)", "t170": "random value (Number.Random)",
    "u029": "random value (Text.NewGuid)", "u030": "random value (Number.Random)",
    "u031": "clock (DateTime.LocalNow)", "u032": "clock (DateTime.FixedLocalNow)",
    "u041": "Table.Combine arity text (other library signature)",
    "u047": "Table.Join arity text (other library signature)",
    "u060": "Culture.Current is not a name in this engine (other library)",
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
    assert set(KNOWN_DIFFERENT) == {
        "t064", "w054", "w061", "v089",
        "r102-t240", "r102-u229", "r102-w007", "r102-u189", "r102-u190", "r102-u191", "r102-v161", "r102-v162",
        "r102-u132", "r102-u100", "r102-u108", "r102-u116", "r102-u124", "r102-u134", "r102-u139", "r102-u144",
        "r102-u146", "r102-u145", "r102-u147", "r102-u149",
        "r104-a0111", "r104-a0452", "r104-a0453", "r104-a0454", "r104-a0455", "r104-a0456", "r104-a0587",
        "r104-a0590", "r104-a0594", "r104-a0597", "r104-a0601", "r104-a0604", "r104-a0608", "r104-a0611",
        "r104-a0615", "r104-a0618", "r104-a0622", "r104-a0625", "r104-a0629", "r104-a0632", "r104-a0636",
        "r104-a0639", "r104-a0643", "r104-a0646", "r104-a0819", "r104-a0820", "r104-a0822",
    }
    assert all(reason.strip() for reason in KNOWN_DIFFERENT.values())


def test_answer_rows_present():
    assert len(ROWS) == 2157
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert sum(1 for row in ROWS if row["id"].startswith("r102-")) == 810


def test_skipped_probes_are_not_in_the_answers_file():
    ids = {row["id"] for row in ROWS}
    assert len(SKIPPED_ROWS) == 14
    assert not {"r102-" + name for name in SKIPPED_ROWS} & ids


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


@pytest.mark.parametrize("expr, expected", [
    # Power BI forces all arguments first, in argument order, then converts types, then checks (brief SF1b B).
    ('Diagnostics.Trace(99,5,1)', 'ERR:Expression.Error: We cannot convert the value 5 to type Text.'),
    ('Diagnostics.Trace(8,5,1,"x")', 'ERR:Expression.Error: We cannot convert the value "x" to type Logical.'),
    ('Diagnostics.Trace(99,"m",error "V")', 'ERR:Expression.Error: V'),
    ('Diagnostics.Trace(8,"m",error "V","x")', 'ERR:Expression.Error: V'),
    ('Diagnostics.Trace(99,"m",1,error "D")', 'ERR:Expression.Error: D'),
    ('Diagnostics.Trace(1.5,5,1)', 'ERR:Expression.Error: We cannot convert the value 5 to type Text.'),
    ('Diagnostics.Trace(8,5,error "v","x")', 'ERR:Expression.Error: v'),
    ('Diagnostics.Trace(32,"m",error "e")', 'ERR:Expression.Error: e'),
    ('Diagnostics.Trace(99,"m",1)', 'ERR:Expression.Error: Invalid trace level 99.'),
    ('Diagnostics.Trace(-1,5,1)', 'ERR:Expression.Error: We cannot convert the value 5 to type Text.'),
    ('Diagnostics.Trace(null,5,1)', 'ERR:Expression.Error: We cannot convert the value null to type Number.'),
    ('Diagnostics.Trace({1},error "M",1)', 'ERR:Expression.Error: M'),
    ('Diagnostics.Trace(99,"m",1,{1})', 'ERR:Expression.Error: We cannot convert a value of type List to type Logical.'),
    ('Diagnostics.Trace(8,"m",7,true)', 'ERR:Expression.Error: We cannot convert the value 7 to type Function.'),
    ('Diagnostics.Trace(8,"m",error "V",false)', 'ERR:Expression.Error: V'),
    # Measured: a null message fails before the delayed type check and before the level range check.
    ('Diagnostics.Trace(8,null,1,"y")', 'ERR:Expression.Error: We cannot convert the value null to type Any.'),
    ('Diagnostics.Trace(99,null,1,{1})', 'ERR:Expression.Error: We cannot convert the value null to type Any.'),
])
def test_trace_argument_order_follows_power_bi(expr, expected):
    assert evaluate_to_text(expr) == expected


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


@pytest.mark.parametrize("expr, expected", [
    # Power BI forces both arguments first (brief SF1b B; saved answers u341, u342, v152, v153, u345, v156, v157).
    ('Variable.ValueOrDefault(null, error "d")', 'ERR:Expression.Error: d'),
    ('Variable.ValueOrDefault(error "i", error "d")', 'ERR:Expression.Error: i'),
    ('Variable.ValueOrDefault(5, error "d")', 'ERR:Expression.Error: d'),
    ('Variable.ValueOrDefault({1}, error "d")', 'ERR:Expression.Error: d'),
    ('Table.FilterWithDataTable(5, error "i")', 'ERR:Expression.Error: i'),
    ('Table.FilterWithDataTable(null, error "i")', 'ERR:Expression.Error: i'),
    ('Table.FilterWithDataTable({1}, error "i")', 'ERR:Expression.Error: i'),
    ('Table.FilterWithDataTable(error "te", error "id")', 'ERR:Expression.Error: te'),
    # Function.InvokeWithErrorContext: the function type is checked first, then the context type (brief SF1b B).
    ('Function.InvokeWithErrorContext(5,5)', 'ERR:Expression.Error: We cannot convert the value 5 to type Function.'),
    ('Function.InvokeWithErrorContext(5,null)', 'ERR:Expression.Error: We cannot convert the value 5 to type Function.'),
    ('Function.InvokeWithErrorContext(null,null)',
     'ERR:Expression.Error: We cannot convert the value null to type Function.'),
    ('Function.InvokeWithErrorContext(5,{1})', 'ERR:Expression.Error: We cannot convert the value 5 to type Function.'),
    ('Function.InvokeWithErrorContext(type number,5)', 'ERR:Expression.Error: We cannot convert Type to Function type.'),
])
def test_argument_order_of_the_small_functions_follows_power_bi(expr, expected):
    assert evaluate_to_text(expr) == expected


def test_variable_value_or_default_returns_the_default_when_the_identifier_is_text():
    assert evaluate_to_text('Variable.ValueOrDefault("zz", 4)') == "V:number:4"


# ---- SF1b: the message record (brief A), checked in Power BI's order --------------------------------------------------

@pytest.mark.parametrize("expr, expected", [
    ('Diagnostics.Trace(8,[Data=[a=1]],7)', "V:number:7"),
    ('Diagnostics.Trace(8,[Name="n",Data=[a=1]],7)', "V:number:7"),
    ('Diagnostics.Trace(8,[Data=[]],7)', "V:number:7"),
    ('Diagnostics.Trace(8,[Data=[Data=[a=1]]],7)', "V:number:7"),
    # Check 1: Name is text (an error value raises; null and non-text are conversion errors), before the Data checks.
    ('Diagnostics.Trace(8,[Name=5],7)', "ERR:Expression.Error: We cannot convert the value 5 to type Text."),
    ('Diagnostics.Trace(8,[Name=null,Data=[a=1]],7)',
     "ERR:Expression.Error: We cannot convert the value null to type Text."),
    ('Diagnostics.Trace(8,[Name={1},Data=[a=1]],7)',
     "ERR:Expression.Error: We cannot convert a value of type List to type Text."),
    ('Diagnostics.Trace(8,[Name=error "nm",Data=[a=1]],7)', "ERR:Expression.Error: nm"),
    ('Diagnostics.Trace(8,[Zed=1,Name=5,Data=[a=1]],7)',
     "ERR:Expression.Error: We cannot convert the value 5 to type Text."),
    # Check 2: Data is present.
    ('Diagnostics.Trace(8,[Name="n"],7)', "ERR:Expression.Error: The field 'Data' of the record wasn't found."),
    # Check 2 comes before check 4: a missing Data wins over an unexpected field (brief SF1b A order).
    ('Diagnostics.Trace(8,[Zed=1],7)', "ERR:Expression.Error: The field 'Data' of the record wasn't found."),
    # Check 3: Data is a record.
    ('Diagnostics.Trace(8,[Data=1],7)', "ERR:Expression.Error: We cannot convert the value 1 to type Record."),
    ('Diagnostics.Trace(8,[Zed=1,Data=1],7)', "ERR:Expression.Error: We cannot convert the value 1 to type Record."),
    # Check 4: the first unexpected field, in record order.
    ('Diagnostics.Trace(8,[Message="m",Data=[a=1]],7)',
     "ERR:Expression.Error: The field 'Message' of the record wasn't expected."),
    ('Diagnostics.Trace(8,[Data=[a=1],Zed=1,Yak=2],7)', "ERR:Expression.Error: The field 'Zed' of the record wasn't expected."),
    ('Diagnostics.Trace(8,[Yak=1,Zed=2,Data=[a=1]],7)', "ERR:Expression.Error: The field 'Yak' of the record wasn't expected."),
    ('Diagnostics.Trace(8,[Name="n",Data=[a=1],Zed=error "z"],7)',
     "ERR:Expression.Error: The field 'Zed' of the record wasn't expected."),
    # Check 5: the Data field values are forced one level, not deeper.
    ('Diagnostics.Trace(8,[Data=[a=error "inner"]],7)', "ERR:Expression.Error: inner"),
    ('Diagnostics.Trace(8,[Data=[a=1],Zed=error "ze"],7)',
     "ERR:Expression.Error: The field 'Zed' of the record wasn't expected."),
])
def test_trace_message_record_checks_follow_power_bi_order(expr, expected):
    assert evaluate_to_text(expr) == expected


def test_trace_message_record_data_values_are_not_forced_below_one_level():
    # Measured (w004): the error sits two levels down, so the Trace call returns 7.
    assert evaluate_to_text('Diagnostics.Trace(8,[Data=[a=[b=error "deep"]]],7)') == "V:number:7"


def test_trace_message_record_unexpected_field_error_carries_detail_format_parameters_and_code():
    text = "(try Diagnostics.Trace(8,[Zed=1,Data=[a=1]],7))[Error]"
    assert evaluate_to_text(text + "[Reason]") == "V:text:\"Expression.Error\""
    assert evaluate_to_text(text + "[#\"Message.Format\"]") == \
        "V:text:\"The field '#{0}' of the record wasn't expected.\""
    assert evaluate_to_text(text + "[#\"Message.Parameters\"]") == "V:list:[text:\"Zed\"]"
    assert evaluate_to_text(text + "[ErrorCode]") == "V:text:\"10072\""
    assert evaluate_to_text(text + "[Detail]") == \
        'V:record:["Zed"=number:1,"Data"=record:["a"=number:1]]'


def test_trace_message_name_conversion_error_carries_value_type_detail_and_code():
    text = "(try Diagnostics.Trace(8,[Name=5,Data=[a=1]],7))[Error]"
    assert evaluate_to_text(text + "[ErrorCode]") == "V:text:\"10277\""
    assert evaluate_to_text(text + "[Detail]") == 'V:record:["Value"=number:5,"Type"=type]'


# ---- SF1b: error codes (brief C) ------------------------------------------------------------------------------------

def test_invalid_trace_level_error_carries_format_parameters_and_code():
    text = "(try Diagnostics.Trace(99,\"m\",1))[Error]"
    assert evaluate_to_text(text + "[#\"Message.Format\"]") == 'V:text:"Invalid trace level #{0}."'
    assert evaluate_to_text(text + "[#\"Message.Parameters\"]") == "V:list:[number:99]"
    assert evaluate_to_text(text + "[ErrorCode]") == 'V:text:"10524"'


def test_arity_error_of_a_delayed_trace_call_has_code_10065():
    assert evaluate_to_text('(try Diagnostics.Trace(8,"m",(x)=>x,true))[Error][ErrorCode]') == 'V:text:"10065"'


def test_arity_error_through_invoke_with_error_context_has_code_10065():
    assert evaluate_to_text('(try Function.InvokeWithErrorContext((x)=>x,"ctx"))[Error][ErrorCode]') == \
        'V:text:"10065"'


# ---- SF1b: the engine gap note for errors escaping Function.InvokeWithErrorContext (brief B and tests 1) -------------

def test_error_escaping_invoke_with_error_context_is_counted_as_an_engine_gap():
    before = V.engine_gap_count()
    assert evaluate_to_text('Function.InvokeWithErrorContext(() => error "x", "c")') == "ERR:Expression.Error: x"
    assert V.engine_gap_count() > before


def test_invoke_with_error_context_without_an_error_is_not_an_engine_gap():
    before = V.engine_gap_count()
    assert evaluate_to_text('try Function.InvokeWithErrorContext(() => 1, "c") otherwise 0') == "V:number:1"
    assert V.engine_gap_count() == before


def test_try_otherwise_over_invoke_with_error_context_is_refused_in_a_custom_column():
    compiled = compile_m_formula('try Function.InvokeWithErrorContext(() => error "x", "c") otherwise 0')
    assert not compiled.unsupported
    with pytest.raises(MFormulaRefused, match="not supported by this engine yet"):
        evaluate_m_formula(compiled, {"Day": 3})


def test_try_otherwise_over_invoke_with_error_context_is_refused_in_a_script_step():
    from analytics_studio.transformations import TransformationError

    with pytest.raises(TransformationError, match="not supported by this engine yet"):
        _run_script(_script('each try Function.InvokeWithErrorContext(() => error "x", "c") otherwise 0'))
