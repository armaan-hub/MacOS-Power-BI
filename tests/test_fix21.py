"""FIX21 (CORP11 c11_332): Table.Group with Comparer.OrdinalIgnoreCase and Comparer.FromCulture("en-US", true/false).
Power BI answers (measured 2026-12-09) are the expected values. Other comparers and cultures stay refused.
"""
from __future__ import annotations

import pytest

from analytics_studio.m_engine import values as V  # noqa: F401  (keeps the engine import order used by other tests)
from analytics_studio.m_engine.evaluator import evaluate_to_text

T = '#table(type table [k = text, v = number], {{"a",1},{"A",2},{"b",3},{"B",4},{"a",5},{"c",6},{"C",7}})'
G = '{{"S", each List.Sum([v]), type number}, {"C", each Table.RowCount(_), Int64.Type}}'
HEAD = "V:table:cols=[\"k\":\"text\",\"S\":\"number\",\"C\":\"number\"];rows="

ORDINAL_OUT = (HEAD + '[list:[text:"a",number:6,number:2],list:[text:"A",number:2,number:1],'
               'list:[text:"b",number:3,number:1],list:[text:"B",number:4,number:1],'
               'list:[text:"c",number:6,number:1],list:[text:"C",number:7,number:1]]')
FOLD_OUT = (HEAD + '[list:[text:"a",number:8,number:3],list:[text:"b",number:7,number:2],'
            'list:[text:"c",number:13,number:2]]')
LOCAL_OUT = (HEAD + '[list:[text:"a",number:3,number:2],list:[text:"b",number:7,number:2],'
             'list:[text:"a",number:5,number:1],list:[text:"c",number:13,number:2]]')


def _group(table: str, keys: str, kind: str, comparer: str, aggs: str = G) -> str:
    return evaluate_to_text(f"Table.Group({table}, {keys}, {aggs}, {kind}, {comparer})")


def test_ordinal_ignore_case_global_first_seen_casing():
    assert _group(T, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == FOLD_OUT


def test_ordinal_ignore_case_plain_text_key_same_as_list():
    assert _group(T, '"k"', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == FOLD_OUT


def test_ordinal_ignore_case_first_seen_casing_is_the_first_row():
    t2 = '#table(type table [k = text, v = number], {{"B",1},{"a",2},{"b",3},{"A",4}})'
    assert _group(t2, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == (
        HEAD + '[list:[text:"B",number:4,number:2],list:[text:"a",number:6,number:2]]')


def test_ordinal_ignore_case_local_adjacent_runs_only():
    assert _group(T, '{"k"}', "GroupKind.Local", "Comparer.OrdinalIgnoreCase") == LOCAL_OUT


def test_from_culture_true_equals_ordinal_ignore_case():
    assert _group(T, '{"k"}', "GroupKind.Global", 'Comparer.FromCulture("en-US", true)') == FOLD_OUT


def test_from_culture_false_is_case_sensitive():
    assert _group(T, '{"k"}', "GroupKind.Global", 'Comparer.FromCulture("en-US", false)') == ORDINAL_OUT


def test_ordinal_comparer_unchanged():
    assert _group(T, '{"k"}', "GroupKind.Global", "Comparer.Ordinal") == ORDINAL_OUT
    assert _group(T, '{"k"}', "GroupKind.Global", "null") == ORDINAL_OUT


def test_null_keys_are_their_own_group_and_never_merge_with_text():
    n = '#table(type table [k = nullable text, v = number], {{null,1},{"a",2},{null,3},{"A",4}})'
    assert _group(n, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == (
        HEAD + '[list:[null,number:4,number:2],list:[text:"a",number:6,number:2]]')


def test_null_keys_local_runs():
    n = '#table(type table [k = nullable text, v = number], {{null,1},{"a",2},{null,3},{"A",4}})'
    assert _group(n, '{"k"}', "GroupKind.Local", "Comparer.OrdinalIgnoreCase") == (
        HEAD + '[list:[null,number:1,number:1],list:[text:"a",number:2,number:1],'
               'list:[null,number:3,number:1],list:[text:"A",number:4,number:1]]')


def test_trailing_space_stays_a_separate_key():
    s = '#table(type table [k = text, v = number], {{"a",1},{"a ",2},{"A",4}})'
    assert _group(s, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == (
        HEAD + '[list:[text:"a",number:5,number:2],list:[text:"a ",number:2,number:1]]')


def test_german_umlaut_fold_as_the_engine_folds_it():
    u = '#table(type table [k = text, v = number], {{"ä",1},{"Ä",2},{"ö",4}})'
    assert _group(u, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == (
        HEAD + '[list:[text:"ä",number:3,number:2],list:[text:"ö",number:4,number:1]]')


def test_multi_key_comparer_applies_to_both_columns():
    m = '#table(type table [k = text, l = text, v = number], {{"a","x",1},{"A","X",2},{"a","y",3},{"A","x",4}})'
    assert _group(m, '{"k","l"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase") == (
        "V:table:cols=[\"k\":\"text\",\"l\":\"text\",\"S\":\"number\",\"C\":\"number\"];rows="
        '[list:[text:"a",text:"x",number:7,number:3],list:[text:"a",text:"y",number:3,number:1]]')


def test_aggregation_error_is_raised():
    # the aggregation is lazy: the error shows when the cell is read, the same as under Comparer.Ordinal
    err_aggs = '{{"S", each error "boom", type number}}'
    out = _group(T, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase", err_aggs)
    assert out == _group(T, '{"k"}', "GroupKind.Global", "Comparer.Ordinal", err_aggs)
    assert evaluate_to_text(f'Table.RowCount(Table.Group({T}, {{"k"}}, {err_aggs}, GroupKind.Global, Comparer.OrdinalIgnoreCase))') == 'V:number:3'


def test_hundred_row_table_matches_python_dict_ascii_casefold():
    letters = "abcdefghij"
    rows = []
    for n in range(100):
        k = letters[n % 10] * (1 + n % 3)
        if n % 2:
            k = k.upper()
        rows.append(f'{{"{k}",{n + 1}}}')
    t = "#table(type table [k = text, v = number], {" + ",".join(rows) + "})"
    expected = {}
    for n in range(100):
        k = letters[n % 10] * (1 + n % 3)
        expected.setdefault(k.upper(), [0, 0])
        expected[k.upper()][0] += n + 1
        expected[k.upper()][1] += 1
    out = _group(t, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase")
    assert out.count("list:[") == len(expected)
    assert evaluate_to_text(f'List.Sum(Table.Column(Table.Group({t}, {{"k"}}, {G}, GroupKind.Global, '
                           f'Comparer.OrdinalIgnoreCase), "S"))') == f"V:number:{sum(v[0] for v in expected.values())}"
    assert evaluate_to_text(f'Table.RowCount(Table.Group({t}, {{"k"}}, {G}, GroupKind.Global, '
                            f'Comparer.OrdinalIgnoreCase))') == f"V:number:{len(expected)}"


def test_titlecase_letter_groups_as_measured():
    t = '#table(type table [k = text, v = number], {{"ǅ",1},{"ǆ",2}})'
    out = _group(t, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase")
    # FIX22: measured, ǅ and ǆ are two groups (no refusal)
    assert out == ('V:table:cols=["k":"text","S":"number","C":"number"];rows=[list:[text:"ǅ",number:1,number:1],'
                   'list:[text:"ǆ",number:2,number:1]]')


@pytest.mark.parametrize("comparer", ['Comparer.FromCulture("tr-TR", true)', 'Comparer.FromCulture("en-US", "x")'])
def test_other_cultures_still_refuse(comparer):
    assert _group(T, '{"k"}', "GroupKind.Global", comparer).startswith("ERR:")


def test_mixed_kinds_under_ignore_case_refuse():
    m = '#table(type table [k = any, v = number], {{"a",1},{2,2}})'
    out = _group(m, '{"k"}', "GroupKind.Global", "Comparer.OrdinalIgnoreCase")
    assert out.startswith("ERR:") and "differs from ordinal equality" in out
