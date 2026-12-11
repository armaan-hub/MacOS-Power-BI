"""FIX30: Record.* functions (MissingField modes, repeated names, argument errors, Record.FromList, ReorderFields order).
The rows of tests/pq_record_answers.json are Power BI's answers (`pbi`); every row must equal `evaluate_to_text(expr)`
except the ALLOWED_REFUSED rows, which are out of scope (a value the engine refuses) and must stay refusals."""
import json
import random
from pathlib import Path

import pytest

from analytics_studio.m_engine.evaluator import evaluate_to_text

ROWS = json.loads((Path(__file__).parent / "pq_record_answers.json").read_text(encoding="utf-8"))
BY_ID = {row["id"]: row for row in ROWS}

# Out of scope (FIX30): the Text.Format rows with the fr-FR culture (a value), the list with a failing field
# (rc1_47; rc1_42 is equal to Power BI since FIX37, lazy record values), and the AddField rows whose answer is unjson because the field value is a function.
ALLOWED_REFUSED = [
    "rc1_47", "rc1_116", "rc1_157", "rc1_223",
    "rc2_599", "rc2_600", "rc2_602", "rc2_605", "rc2_606", "rc2_608", "rc2_611", "rc2_612", "rc2_614",
    "rc2_707", "rc2_708", "rc2_710", "rc2_713", "rc2_714", "rc2_716", "rc2_719", "rc2_720", "rc2_722",
]


@pytest.mark.parametrize("row_id", [row["id"] for row in ROWS if row["id"] not in ALLOWED_REFUSED])
def test_record_row_equals_power_bi(row_id):
    row = BY_ID[row_id]
    assert evaluate_to_text(row["expr"]) == row["pbi"], row_id


@pytest.mark.parametrize("row_id", ALLOWED_REFUSED)
def test_out_of_scope_row_stays_a_refusal(row_id):
    got = evaluate_to_text(BY_ID[row_id]["expr"])
    assert got.startswith("ERR:"), (row_id, got[:120])


# ---- property tests ----------------------------------------------------------

def _record_literal(names, rng):
    return "[" + ",".join(f"{name}={rng.randint(0, 9)}" for name in names) + "]"


def _list_literal(names):
    return "{" + ",".join(f'"{name}"' for name in names) + "}"


def _reference_reorder(record_names, listed, mode):
    """Independent model of ReorderFields (FIX30 section 2): slots are the record's fields, then the missing listed
    names in listed order; the listed names fill, in listed order, the slots they occupy sorted by position."""
    phantoms = [name for name in listed if name not in record_names]
    slots = list(record_names) + phantoms
    occupied = sorted(slots.index(name) for name in listed)
    placed = list(slots)
    for position, name in zip(occupied, listed):
        placed[position] = name
    if mode == "Ignore":
        return [name for name in placed if name not in phantoms]
    return placed


@pytest.mark.parametrize("seed", range(200))
def test_reorder_fields_names_follow_the_slot_model(seed):
    rng = random.Random(3000 + seed)
    pool = [f"f{i}" for i in range(8)]
    record_names = rng.sample(pool, rng.randint(1, 5))
    rest = [name for name in pool if name not in record_names]
    present = rng.sample(record_names, rng.randint(0, min(3, len(record_names))))
    absent = rng.sample(rest, rng.randint(0, min(3, len(rest))))
    listed = present + absent
    rng.shuffle(listed)
    if not listed:
        return
    mode = rng.choice(["Ignore", "UseNull"])
    expr = (f"Text.Combine(Record.FieldNames(Record.ReorderFields({_record_literal(record_names, rng)},"
            f"{_list_literal(listed)},MissingField.{mode})),\",\")")
    got = evaluate_to_text(expr)
    expected = _reference_reorder(record_names, listed, mode)
    assert got == f'V:text:"{",".join(expected)}"', (record_names, listed, mode, got)
    assert sorted(expected) == sorted(record_names + ([] if mode == "Ignore" else
                                                      [name for name in listed if name not in record_names]))


@pytest.mark.parametrize("seed", range(100))
def test_remove_fields_use_null_equals_ignore(seed):
    rng = random.Random(7000 + seed)
    pool = [f"g{i}" for i in range(6)]
    record_names = rng.sample(pool, rng.randint(1, 5))
    selector = rng.sample(pool, rng.randint(1, 4))
    record = _record_literal(record_names, rng)
    use_null = evaluate_to_text(f"Record.FieldNames(Record.RemoveFields({record},{_list_literal(selector)},"
                                f"MissingField.UseNull))")
    ignore = evaluate_to_text(f"Record.FieldNames(Record.RemoveFields({record},{_list_literal(selector)},"
                              f"MissingField.Ignore))")
    assert use_null == ignore, (record, selector)


# FIX30e: nested list literals stay eager (as on main): the answers are main's, measured at 40e91539
NESTED_PROBES = [
    ('List.Sum(List.Transform(Record.FromList({{1,error "x",3}},{"a"})[a], each 1))', 'ERR:Expression.Error: x'),
    ('List.Count(List.Select(Record.FromList({{1,error "x",3}},{"a"})[a], each true))', 'ERR:Expression.Error: x'),
    ('Text.Combine(List.Transform(Record.FromList({{1,error "x",3}},{"a"})[a], each "a"), ",")', 'ERR:Expression.Error: x'),
    ('List.Accumulate(Record.FromList({{1,error "x",3}},{"a"})[a], 0, (s,c)=>s+1)', 'ERR:Expression.Error: x'),
    ('List.Count(List.Distinct(Record.FromList({{1,error "x",3}},{"a"})[a]))', 'ERR:Expression.Error: x'),
    ('List.Count(List.Difference(Record.FromList({{1,error "x",3}},{"a"})[a], {1}))', 'ERR:Expression.Error: x'),
    ('List.Count(List.Skip(Record.FromList({{1,error "x",3}},{"a"})[a], each _ = 1))', 'ERR:Expression.Error: x'),
    ('try List.Sum(List.Transform(Record.FromList({{1,error "x",3}},{"a"})[a], each 1)) otherwise -1', 'V:number:-1'),
    ('Record.FromList({{error "a"}},{"a"})[a] = {error "b"}', 'ERR:Expression.Error: a'),
]


@pytest.mark.parametrize("expr, expected", NESTED_PROBES)
def test_nested_list_literal_in_record_fromlist_is_eager_as_on_main(expr, expected):
    assert evaluate_to_text(expr) == expected


def test_fix30_answers_still_equal_power_bi_for_1217_rows():
    equal = sum(1 for row in ROWS if evaluate_to_text(row["expr"]) == row["pbi"])
    assert equal == 1218, equal  # FIX37: rc1_42 (Record.FieldValues with a failing field) now equals Power BI
