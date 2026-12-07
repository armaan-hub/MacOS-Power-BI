"""KIND1: column kinds after ExpandTableColumn / ExpandListColumn / ExpandRecordColumn / SplitColumn / TransformColumns / Table.Combine.

Replays tests/pq_kinds_answers.json (Power BI's saved answers for the kind probes) with evaluate_to_text. PENDING lists the
rows the engine cannot replay yet, with the reason; it must end empty.
"""
import json
import os

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ANSWERS = os.path.join(os.path.dirname(__file__), "pq_kinds_answers.json")

# id -> reason. Empty when every saved answer replays.
PENDING: dict = {}

with open(ANSWERS, encoding="utf-8") as handle:
    ROWS = json.load(handle)


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_saved_power_bi_kind_answer(row: dict) -> None:
    if row["id"] in PENDING:
        pytest.skip(PENDING[row["id"]])
    assert evaluate_to_text(row["m"]) == row["answer"]


def test_rows_and_pending_are_consistent() -> None:
    assert len(ROWS) == 507
    assert len(PENDING) == 0
    assert len({row["id"] for row in ROWS}) == len(ROWS)
    assert set(PENDING) <= {row["id"] for row in ROWS}


# ---- own unit tests per finding (hand-made inputs; the expected kinds are the findings, not engine output) ------------

def _kinds(m: str) -> list:
    """(name, kind) pairs of the result's Table columns, from the answer text."""
    import re
    text = evaluate_to_text(m)
    assert text.startswith("V:table:cols="), text
    return re.findall(r'"((?:[^"\\]|\\.)*)":"([a-z]+)"', text.split(";rows=")[0])


GROUP_TT = 'Table.Group(#table(type table [Region=text, Customer=text, Amount=number], {{"N","a",1},{"N","b",2}}), {"Region"}, {{"All", each _, %s}})'


def test_finding1_group_declared_type_drives_expansion_kind() -> None:
    # F1: the declared field kind wins; a name the declared type does not list is any
    m = 'Table.ExpandTableColumn(%s, "All", {"Customer","Amount","Missing"}, {"C2","A2","M2"})' % (
        GROUP_TT % "type table [Customer=text, Amount=number]")
    assert _kinds(m)[1:] == [("C2", "text"), ("A2", "number"), ("M2", "any")]


def test_finding1_plain_type_table_and_no_type_are_any() -> None:
    for agg in ("type table", None):
        spec = "{\"All\", each _}" if agg is None else "each _, type table"
        m = ('Table.ExpandTableColumn(Table.Group(#table({"K","V"}, {{1,2}}), {"K"}, {{"All", %s}}), "All", {"V"}, {"X"})'
             % ("each _" if agg is None else "each _, type table"))
        assert _kinds(m)[1:] == [("X", "any")], spec


def test_finding1_declared_type_survives_row_and_column_steps() -> None:
    base = GROUP_TT % "type table [Customer=text, Amount=number]"
    steps = [
        "Table.SelectRows(%s, each true)" % base,
        "Table.Sort(%s, {\"Region\", Order.Ascending})" % base,
        "Table.RenameColumns(%s, {{\"All\", \"Al\"}})" % base,
        "Table.Buffer(%s)" % base,
        "Table.ReorderColumns(%s, {\"All\", \"Region\"})" % base,
        "Table.SelectColumns(%s, {\"Region\", \"All\"})" % base,
        "Table.Distinct(%s, {\"Region\"})" % base,
        "Table.FirstN(%s, 1)" % base,
    ]
    for step in steps:
        column = "Al" if "Table.RenameColumns" in step else "All"
        m = 'Table.ExpandTableColumn(%s, "%s", {"Customer"}, {"C2"})' % (step, column)
        assert ("C2", "text") in _kinds(m), step


def test_finding1_transform_non_identity_replaces_declared_type() -> None:
    # F1: a non-identity TransformColumns of the nested column replaces the declared type
    base = GROUP_TT % "type table [Customer=text, Amount=number]"
    m = ('Table.ExpandTableColumn(Table.TransformColumns(%s, {{"All", each Table.FirstN(_, 1), type table [Customer=number]}}), '
         '"All", {"Customer"}, {"C2"})' % base)
    assert ("C2", "number") in _kinds(m)


def test_finding2_expand_list_item_kind() -> None:
    cases = {
        "{text}": "text",
        "type {nullable number}": "number",
        "type list": "any",
        "{any}": "any",
        "{{number}}": "list",
        "{[a=number]}": "record",
    }
    for declared, kind in cases.items():
        m = ('Table.ExpandListColumn(Table.AddColumn(#table({"K"}, {{1}}), "L", each {}, type %s), "L")'
             % declared.replace("type ", ""))
        if declared == "type list":
            m = 'Table.ExpandListColumn(Table.AddColumn(#table({"K"}, {{1}}), "L", each {}, type list), "L")'
        assert ("L", kind) in _kinds(m), declared


def test_finding3_expand_record_field_kind() -> None:
    m = 'Table.ExpandRecordColumn(Table.AddColumn(#table({"K"}, {{1}}), "R", each [a=1, b="x"], type [a=number, b=text]), "R", {"a","b","c"})'
    assert _kinds(m)[1:] == [("a", "number"), ("b", "text"), ("c", "any")]


def test_finding4_identity_keeps_kind_when_declared_admits_it() -> None:
    base = '#table(type table [a=number,b=text],{{1,"x"}})'
    keeps = 'Table.Schema(Table.TransformColumns(%s, {{"a", (x as number) as number => x, type text}}))[[Name],[Kind]]' % base
    changes = 'Table.Schema(Table.TransformColumns(%s, {{"b", (x as number) as number => x}}))[[Name],[Kind]]' % base
    assert evaluate_to_text(keeps).count('"number"') == 1  # a stays number, type text ignored
    # b does not admit number: no type arg, so the declared return kind of the function (number) is the kind
    assert 'list:[text:"b",text:"number"]' in evaluate_to_text(changes)


def test_finding5_split_kinds() -> None:
    text_m = 'Table.Schema(Table.SplitColumn(#table({"K","V"}, {{1,"a|b"}}), "V", Splitter.SplitTextByDelimiter("|"), {"R1","R2"}))[[Name],[Kind]]'
    assert 'list:[text:"R1",text:"text"]' in evaluate_to_text(text_m)
    any_m = 'Table.Schema(Table.SplitColumn(#table({"K","V"}, {{1,"a|b"}}), "V", Splitter.SplitByNothing(), {"R1"}))[[Name],[Kind]]'
    assert 'list:[text:"R1",text:"any"]' in evaluate_to_text(any_m)


def test_finding7_from_records_declared_kinds() -> None:
    m = 'Table.FromRecords({[a=1,b="x"]}, type table [a=number, b=text])'
    assert _kinds(m) == [("a", "number"), ("b", "text")]


def test_finding7_transform_column_types_sets_stated_kind() -> None:
    m = 'Table.TransformColumnTypes(#table({"a"}, {{"1"}}), {{"a", type nullable number}})'
    assert _kinds(m) == [("a", "number")]


def test_c147_corpus_shape_group_all_rows_then_expand() -> None:
    m = ('Table.ExpandTableColumn(Table.Group(#table(type table [Region=text, Customer=text, Amount=number], {{"N","a",1}}), '
         '{"Region"}, {{"All", each _, type table [Customer=text, Amount=number]}}), "All", {"Customer","Amount"}, {"C2","A2"})')
    assert _kinds(m)[1:] == [("C2", "text"), ("A2", "number")]


def test_c088_corpus_shape_split_to_rows_list_item_kind() -> None:
    m = ('Table.ExpandListColumn(Table.TransformColumns(#table(type table [Id=text, Ref=text], {{"1","a|b"}}), '
         '{{"Ref", Splitter.SplitTextByDelimiter("|", QuoteStyle.Csv), let itemType = (type nullable text) meta '
         '[Serialized.Text = true] in type {itemType}}}), "Ref")')
    assert _kinds(m) == [("Id", "text"), ("Ref", "text")]


def test_declared_kind_survives_as_plain_text_in_canonical_output() -> None:
    # the declared nested type is metadata: the answer text shows only the base kind
    m = 'Table.Group(#table({"K"}, {{1}}), {"K"}, {{"All", each _, type table [a=number]}})'
    assert '"All":"table"' in evaluate_to_text(m)


# ---- pass 2: Table.Combine with a columns argument (shown kinds any, natural kinds revealed by the next rebuilding step)

COMBINE_NAMES = ('Table.Combine({#table(type table [Customer=text, CreditLimit=number], {{"a",1}}), '
                 '#table(type table [Customer=text, CreditLimit=number], {{"a",1}})}, {"Customer","CreditLimit"})')


def test_pass2_shown_kind_is_any_through_keepers() -> None:
    for step in ("Table.Buffer(%s)", "Table.FirstN(%s, 1)", "Table.AddIndexColumn(%s, \"i\", 0, 1)"):
        out = evaluate_to_text("Table.Schema(" + (step % COMBINE_NAMES) + ")[[Name],[Kind]]")
        assert 'list:[text:"Customer",text:"any"]' in out, step


def test_pass2_select_columns_reveals_natural_kinds() -> None:
    out = _kinds("Table.SelectColumns(%s, {\"Customer\"})" % COMBINE_NAMES)
    assert out == [("Customer", "text")]


def test_pass2_name_in_no_table_is_null_once_revealed() -> None:
    out = evaluate_to_text('Table.Schema(Table.AddColumn(Table.Combine({#table({"a"}, {{1}})}, {"a","zz"}), "x", each 1))[[Name],[Kind]]')
    assert 'list:[text:"zz",text:"null"]' in out


def test_pass2_type_argument_reveals_merged_kinds_not_declared_ones() -> None:
    m = ('Table.AddColumn(Table.Combine({#table(type table [a=number], {{1}}), #table(type table [a=number], {{2}})}, '
         'type table [a=text]), "x", each 1)')
    assert _kinds(m) == [("a", "number"), ("x", "any")]


def test_pass2_same_declared_nested_type_survives_plain_combine() -> None:
    m = ('Table.ExpandTableColumn(Table.Combine({Table.Group(#table({"K","V"}, {{1,2}}), {"K"}, '
         '{{"All", each _, type table [V=number]}}), Table.Group(#table({"K","V"}, {{3,4}}), {"K"}, '
         '{{"All", each _, type table [V=number]}})}), "All", {"V"}, {"VV"})')
    assert ("VV", "number") in _kinds(m)


# ---- review fixes: _ShownKind pickling and SplitColumn part kinds

def test_shown_kind_copy_and_pickle_keep_natural_kind() -> None:
    import copy
    import pickle
    from analytics_studio.m_engine.table_fns import _ShownKind
    kind = _ShownKind("any", "text")
    for clone in (copy.copy(kind), copy.deepcopy(kind), pickle.loads(pickle.dumps(kind, protocol=2)),
                  pickle.loads(pickle.dumps(kind))):
        assert str(clone) == "any" and clone.natural == "text"


def test_split_by_nothing_non_text_with_extra_list_keeps_the_value() -> None:
    out = evaluate_to_text('Table.SplitColumn(#table({"K","V"}, {{1,5}}), "V", Splitter.SplitByNothing(), {"A","B"}, null, ExtraValues.List)')
    assert out.startswith("V:table:"), out
    assert "number:5" in out


def test_m_written_splitter_with_text_parts_works() -> None:
    out = evaluate_to_text('Table.SplitColumn(#table({"K","V"}, {{1,"a"}}), "V", (t) => {t, "z"}, {"A","B"})')
    assert out.startswith("V:table:") and 'text:"a",text:"z"' in out, out


def test_m_written_splitter_with_non_text_parts_is_an_explicit_gap() -> None:
    out = evaluate_to_text('Table.SplitColumn(#table({"K","V"}, {{1,"a"}}), "V", (t) => {1, 2}, {"A","B"})')
    assert "is not supported by this engine yet" in out, out
