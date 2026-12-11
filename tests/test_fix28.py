"""FIX28: List.Union order, built-in comparers on mixed types, List.RemoveRange / InsertRange index errors, and lazy
List.Transform items. The rows of tests/pq_list_answers.json are Power BI's answers (`pbi`), evaluated by
evaluate_to_text. A row that is not listed in a skip set must be equal to its Power BI answer."""
import json
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = json.loads((Path(__file__).parent / "pq_list_answers.json").read_text(encoding="utf-8"))
ANSWER_ROWS = [(row["id"], row["expr"], row["pbi"]) for row in ANSWERS]

# Rows that stay unequal, with the reason (see the FIX28 brief).
SKIP_NOT_MEASURED = set()
SKIP_ITEM4_LAZY = set()
# FIX28e-2: the culture comparer is refused for differing text with a character other than an ASCII letter or digit
# (measured ordering rule, now also applied to equality). Power BI's equal/distinct answers for these rows are not
# reproduced by a rule we have measured, so the engine refuses them rather than guessing.
SKIP_CULTURE_REFUSED = {"l5_15", "l5_16", "l5_17", "l5_18"}


@pytest.mark.parametrize("row_id,expr,pbi", ANSWER_ROWS, ids=[row[0] for row in ANSWER_ROWS])
def test_pq_list_answer(row_id, expr, pbi):
    got = evaluate_to_text(expr)
    if row_id in SKIP_NOT_MEASURED:
        pytest.skip("not measured, see the FIX28 brief")
    if row_id in SKIP_CULTURE_REFUSED:
        assert got.startswith("ERR:Expression.Error: The culture comparison") or got.startswith("ERR:Expression.Error: The text inside"), got
        return
    if row_id in SKIP_ITEM4_LAZY:
        assert got.startswith("ERR:") or got.startswith('V:text:"TE:'), got
        return
    assert got == pbi, got


# FIX28d: List.Transform items are evaluated when they are read (Power BI, measured)
BAD = 'List.Transform({"1","x"},each Number.From(_))'


def test_transform_bad_item_is_not_read_by_count_or_first():
    assert evaluate_to_text(f"List.Count({BAD})") == "V:number:2"
    assert evaluate_to_text(f"List.First({BAD})") == "V:number:1"
    assert evaluate_to_text(f"let L = try {BAD} otherwise {{}} in List.Count(L)") == "V:number:2"


def test_transform_bad_item_raises_its_own_error_when_read():
    message = 'V:text:"We couldn\'t convert to Number."'
    assert evaluate_to_text(f"(try {BAD}{{1}})[Error][Message]") == message
    assert evaluate_to_text(f"(try List.Last({BAD}))[Error][Message]") == message
    assert evaluate_to_text(f"(try List.Max({BAD}))[Error][Message]") == message
    assert evaluate_to_text(f"List.Sum({BAD})").startswith("ERR:DataFormat.Error: We couldn't convert")


def test_transform_error_item_is_not_an_error_until_read():
    assert evaluate_to_text('List.Count(List.Transform({1,2},each error "x"))') == "V:number:2"
    assert evaluate_to_text('List.Sum(List.Transform({1,2},each error "x"))') == "ERR:Expression.Error: x"


def test_transform_refusal_surfaces_when_read_and_is_not_an_error_item():
    fuzzy = 'List.Transform({1,2},each Table.FuzzyGroup(Table.FromRecords({[x=1]}),{"x"},{{"c",each 1,Int64.Type}}))'
    assert evaluate_to_text(f"List.Count({fuzzy})") == "V:number:2"
    assert evaluate_to_text(f"List.Sum({fuzzy})").startswith("ERR:Expression.Error: The Table.FuzzyGroup")


def test_transform_select_reads_every_item_and_raises_the_item_error():
    assert evaluate_to_text(f"List.Count(List.Select({BAD},each _ > 0))").startswith("ERR:DataFormat.Error")


def test_transform_deep_chain_and_long_list():
    deep = "List.Transform({1,2},each _+1)"
    for _ in range(49):
        deep = f"List.Transform({deep},each _+1)"
    assert evaluate_to_text(f"List.Sum({deep})") == "V:number:103"
    assert evaluate_to_text("List.Count(List.Transform({1..100000},each _*2))") == "V:number:100000"


def test_concatenation_keeps_prefix_and_raises_the_tail_error_both_orders():
    bad = "List.RemoveRange({1,2,3},4,0)"
    assert evaluate_to_text(f"List.Count({bad} & {{1}})").startswith("ERR:Expression.Error: There weren't enough")
    assert evaluate_to_text(f"List.Count({{1}} & {bad})").startswith("ERR:Expression.Error: There weren't enough")
    assert evaluate_to_text(f"List.Count(List.RemoveRange({{1,2,3}},2,0) & {{1}})") == "V:number:4"
    assert evaluate_to_text(f"List.Count(List.RemoveRange({{1,2,3}},1,1))") == "V:number:2"


def test_combine_zip_text_and_count_on_deferred_lists():
    bad = "List.RemoveRange({1,2,3},4,0)"
    tail = "There weren't enough elements"
    assert evaluate_to_text(f"List.Count(List.Combine({{{bad},{{1}}}}))").startswith("ERR:Expression.Error: " + tail)
    assert evaluate_to_text(f"List.Count(List.Zip({{{bad},{{1}}}}))").startswith("ERR:Expression.Error: " + tail)
    assert evaluate_to_text(f"Text.Combine(List.Transform({bad},each Text.From(_)),\",\")").startswith("ERR:Expression.Error: " + tail)
    assert evaluate_to_text(f"List.Count({bad})").startswith("ERR:Expression.Error: " + tail)


def test_failed_thunk_runs_once_and_every_read_raises_the_same_error():
    from analytics_studio.m_engine import values as V

    calls = []

    def boom():
        calls.append(1)
        raise V.MError("Expression.Error", "boom")

    thunk = V.Thunk(boom)
    errors = []
    for _ in range(3):
        with pytest.raises(V.MError) as info:
            thunk.force()
        errors.append(info.value)
    assert len(calls) == 1
    assert errors[0] is errors[1] is errors[2]
    thunk.unforce()
    with pytest.raises(V.MError):
        thunk.force()
    assert len(calls) == 2


def test_transform_chain_nested_through_accumulate_2000_levels():
    expr = "List.Sum(List.Accumulate({1..2000}, {1,2}, (s, x) => List.Transform(s, each _ + 1)))"
    assert evaluate_to_text(expr) == "V:number:4003"


def test_metadata_rebuild_keeps_the_deferred_error_of_a_list():
    lost = "There weren't enough elements"
    for expr in [
        "List.Count(Value.ReplaceType(List.RemoveRange({1,2,3},2,5), type list))",
        "List.Count(Value.ReplaceMetadata(List.RemoveRange({1,2,3},2,5), [a=1]))",
        "List.Count(Value.RemoveMetadata(List.RemoveRange({1,2,3},2,5)))",
        "List.Count(Value.ReplaceType(List.InsertRange({1,2},5,{9}), type list))",
    ]:
        assert evaluate_to_text(expr).startswith("ERR:Expression.Error: " + lost), expr
