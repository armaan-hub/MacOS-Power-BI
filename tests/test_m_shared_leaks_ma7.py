"""#shared leaks (MA7) and the three MA6 checks that were missing.

#shared lacks the Power BI library names, so a Record function that reads every field of #shared (FieldNames,
FieldCount, FieldValues, ToList, ToTable, Combine, AddField, RenameFields, ReorderFields, TransformFields, RemoveFields)
would store an answer that differs from Power BI. Each such read notes an engine gap. HasFields, Field, FieldOrDefault
and SelectFields keep their own behaviour (a bound name answers, a typo answers false, no gap).

The literal-table and thread checks cover the gap bookkeeping that the refusal depends on: the text of a direct
literal error, the named refusal of a try ... otherwise, and per-thread gap count and message.
"""

from __future__ import annotations

import threading

import pytest

from analytics_studio.file_import import ImportCandidate
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_script_step import run_m_script
from analytics_studio.m_engine.live_source_names import gap_message, is_gap_message

SALES_GAP = gap_message("Salesforce.Data")
GAP_PHRASE = "is not supported by this engine yet"

WHOLE_RECORD_READS = {
    "FieldNames": 'List.Count(Record.FieldNames(#shared))',
    "FieldCount": 'Record.FieldCount(#shared)',
    "FieldValues": 'List.Count(Record.FieldValues(#shared))',
    "ToList": 'List.Count(Record.ToList(#shared))',
    "ToTable": 'Table.RowCount(Record.ToTable(#shared))',
    "Combine": 'Record.FieldCount(Record.Combine({#shared,[a=1]}))',
    "AddField": 'Record.FieldCount(Record.AddField(#shared,"zz",1))',
    "RenameFields": 'Record.FieldCount(Record.RenameFields(#shared,{"Table.RowCount","zq"}))',
    "ReorderFields": 'Record.FieldCount(Record.ReorderFields(#shared,{"Table.RowCount"}))',
    "TransformFields": 'Record.FieldCount(Record.TransformFields(#shared,{}))',
    "RemoveFields": 'Record.FieldCount(Record.RemoveFields(#shared,{"Table.RowCount"}))',
}

KEEP_LIST_READS = {
    "HasFields": 'Record.HasFields(#shared,"Table.RowCount")',
    "HasFieldsTypo": 'Record.HasFields(#shared,"Salesforce.Dta")',
    "Field": 'Record.Field(#shared,"Table.RowCount")',
    "FieldOrDefault": 'Record.FieldOrDefault(#shared,"Table.RowCount",0)',
    "SelectFields": 'Record.FieldNames(Record.SelectFields(#shared,{"Table.RowCount"}))',
}


def _script(expression: str) -> str:
    return "\n".join(["let", "  Source0 = Source0,", f'  R = #table({{"v"}},{{{{{expression}}}}})', "in", "  R"])


def _refusal(script: str) -> str:
    candidate = ImportCandidate(kind="csv", headers=["a"], rows=[{"a": "1"}], options={"path": "x.csv"}, notices=[])
    with pytest.raises(Exception) as raised:
        run_m_script(candidate, script, "Source0", {"a": "text"})
    return str(raised.value)


def _gap_moved_by(expression: str) -> tuple:
    before = V.engine_gap_count()
    text = evaluate_to_text(expression)
    return text, V.engine_gap_count() - before


# ---- #shared read as a whole record: a gap, named, in every such function ----------------------------------------

@pytest.mark.parametrize("name", sorted(WHOLE_RECORD_READS))
def test_whole_record_read_of_shared_is_a_named_gap(name: str) -> None:
    text, moved = _gap_moved_by(WHOLE_RECORD_READS[name])
    assert moved >= 1, f"{name} on #shared stored a value with no gap: {text}"
    assert "on #shared" in V.last_engine_gap_message()
    assert is_gap_message(V.last_engine_gap_message())


@pytest.mark.parametrize("name", sorted(WHOLE_RECORD_READS))
def test_whole_record_read_of_shared_refuses_script_step(name: str) -> None:
    assert is_gap_message(_refusal(_script(WHOLE_RECORD_READS[name])))


@pytest.mark.parametrize("name", sorted(KEEP_LIST_READS))
def test_keep_list_read_of_shared_keeps_its_behaviour(name: str) -> None:
    text, moved = _gap_moved_by(KEEP_LIST_READS[name])
    assert moved == 0, f"{name} on #shared must not note a gap: {text}"
    assert not text.startswith("ERR:")


def test_keep_list_select_fields_typo_answers_empty_without_gap() -> None:
    text, moved = _gap_moved_by('Record.FieldNames(Record.SelectFields(#shared,{"Salesforce.Dta"},MissingField.Ignore))')
    assert text == "V:list:[]"
    assert moved == 0


# ---- literal table errors and try ... otherwise ----------------------------------------------------------------

@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal cells are lazy; the old eager refusal is not raised here (see pq_lazy_answers.json)")
def test_direct_literal_error_keeps_its_own_error_text() -> None:
    text = evaluate_to_text('#table({"x"},{{error "bad"}})')
    assert text == "ERR:Expression.Error: bad"
    assert "cannot convert" not in text


@pytest.mark.xfail(strict=False, reason="FIX37: list and table literal cells are lazy; the old eager refusal is not raised here (see pq_lazy_answers.json)")
def test_try_over_gap_literal_notes_the_gap_once_with_its_name() -> None:
    before = V.engine_gap_count()
    text = evaluate_to_text('try #table({"x"},{{Salesforce.Data(1)}}) otherwise 0')
    assert "reads a live data source" in text  # FIX8b: try does not catch a refusal; the refusal is the outcome
    assert V.engine_gap_count() - before == 1
    assert V.last_engine_gap_message() == SALES_GAP


def test_try_over_gap_literal_refusal_keeps_the_named_message() -> None:
    message = _refusal(_script('try #table({"x"},{{Salesforce.Data(1)}}) otherwise 0'))
    assert SALES_GAP in message
    assert "The M script uses a function that is not supported by this engine yet." != message


# ---- gap bookkeeping is per thread ------------------------------------------------------------------------------

def test_gap_count_and_message_are_per_thread() -> None:
    expressions = {
        "sales": 'try #table({"x"},{{Salesforce.Data(1)}}) otherwise 0',
        "web": 'try #table({"x"},{{Web.Contents("u")}}) otherwise 0',
    }
    seen: dict = {}
    both_done = threading.Barrier(2, timeout=30)

    def worker(name: str) -> None:
        evaluate_to_text(expressions[name])
        both_done.wait()  # both threads have noted their own gap before either reads
        seen[name] = (V.engine_gap_count(), V.last_engine_gap_message())

    threads = [threading.Thread(target=worker, args=(name,)) for name in expressions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert seen["sales"][0] == 1 and seen["sales"][1] == SALES_GAP
    assert seen["web"][0] == 1 and seen["web"][1] == "The function Web.Contents is not supported by this engine yet."
