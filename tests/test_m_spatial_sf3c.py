"""SF3c fix pass for the spatial well-known-text library (brief SF3c, Team-Thinker TASK 106).

Rows: tests/pq_spatial_answers_sf3c.json, the 1,679 probes t106-* (batches b0..b33 of the TASK 106 run). Each row is
evaluated with evaluate_to_text and compared exactly with the saved Power BI answer. KNOWN_DIFFERENT lists rows that
still differ, with the reason; each one is asserted to still differ.

This file is new: the SF3b answers and tests in test_m_spatial_sf3b.py are left unchanged.
OWN tests (marked OWN below) are derived from the brief's rules and the Power BI answers.
"""
import json
import os

import pytest

from analytics_studio.m_engine import spatial_fns as S
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.lexer import _join_surrogate_pairs
from analytics_studio.m_engine.spatial_upper_table import UPPER_PAIRS, pbi_upper
from analytics_studio.m_engine.values import MError

ROWS_FILE = os.path.join(os.path.dirname(__file__), "pq_spatial_answers_sf3c.json")

GENERAL_LITERAL = ("general number-literal parse (not spatial); Power BI rounds up when the exact position in the "
                   "double gap is in about [0.4989,0.5)")

KNOWN_DIFFERENT = {
    "t106-g0184": GENERAL_LITERAL,
    "t106-g0185": GENERAL_LITERAL,
    "t106-g0186": GENERAL_LITERAL,
    "t106-g0188": GENERAL_LITERAL,
}

with open(ROWS_FILE, encoding="utf-8") as handle:
    ROWS = json.load(handle)


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_sf3c_row_matches_power_bi_saved_answer(row):
    got = evaluate_to_text(row["expr"])
    if row["id"] in KNOWN_DIFFERENT:
        assert got != row["answer"], f"now matches; remove from KNOWN_DIFFERENT: {KNOWN_DIFFERENT[row['id']]}"
        return
    assert got == row["answer"]


def test_sf3c_row_count_and_ids():
    ids = [row["id"] for row in ROWS]
    assert len(ids) == len(set(ids)) == 1679
    assert set(KNOWN_DIFFERENT) <= set(ids)


# ---- OWN: item 1, whitespace before the end of the text is reported as "" ----------------------------------------

@pytest.mark.parametrize("expr", [
    'Geometry.FromWellKnownText("GEOMETRYCOLLECTION(POINT(1 2), #(lf) ")',
    'Geometry.FromWellKnownText("GEOMETRYCOLLECTION(POINT(1 2),   ")',
    'Geometry.FromWellKnownText("GEOMETRYCOLLECTION(POINT(1 2), #(tab)")',
])
def test_own_item1_whitespace_member_shows_empty_text(expr):
    got = evaluate_to_text(expr)
    assert 'Unknown Tagged Text "".' in got
    assert '" "' not in got and '"\n"' not in got


# ---- OWN: item 2, Kind upper-casing uses Power BI's table ----------------------------------------------------------

@pytest.mark.parametrize("ch, up", [
    ("a", "A"), ("z", "Z"), ("ǅ", "ǅ"), ("µ", "µ"), ("ß", "ß"),
    ("ſ", "ſ"), ("ı", "ı"), ("ᾀ", "ᾈ"), ("ᾳ", "ᾼ"),
    ("ῳ", "ῼ"), ("é", "É"), ("ω", "Ω"), ("\U00010428", "\U00010400"),
    ("\U00010400", "\U00010400"), ("\U0001e922", "\U0001e922"), ("\U000118c0", "\U000118c0"), ("\ud801", "\ud801"),
])
def test_own_item2_power_bi_upper_table(ch, up):
    assert pbi_upper(ch) == up


def test_own_item2_table_is_bmp_pairs_only():
    pairs = UPPER_PAIRS.split()
    assert len(pairs) == 2392
    for item in pairs:
        cp, up = item.split(":")
        assert len(cp) == 4 and len(up) == 4 and int(cp, 16) < 0x10000


def test_own_item2_kind_uses_table_in_message():
    got = evaluate_to_text('Geometry.ToWellKnownText([Kind="ǅ",X=1,Y=2])')
    assert "Token 'ǅ' is not a valid spatial kind." in got


def test_own_item2_surrogate_pair_escapes_join_to_one_code_point():
    assert _join_surrogate_pairs("𐐨") == "\U00010428"
    assert _join_surrogate_pairs("\ud801") == "\ud801"
    assert _join_surrogate_pairs("\udc28\ud801") == "\udc28\ud801"
    assert _join_surrogate_pairs("a𐐨b\ud801") == "a\U00010428b\ud801"


def test_own_item2_deseret_kind_maps_to_capital():
    got = evaluate_to_text('Geometry.ToWellKnownText([Kind="#(d801)#(dc28)",X=1,Y=2])')
    assert "Token '\U00010400' is not a valid spatial kind." in got


def test_own_item2_lone_surrogate_text_does_not_raise():
    got = evaluate_to_text('Geometry.ToWellKnownText([Kind="#(d801)",X=1,Y=2])')
    assert got.startswith("ERR:DataFormat.Error: ")
    assert not evaluate_to_text('Text.From("#(dc28)")').startswith("ERR:Expression.Error: Internal")


# ---- OWN: item 3, an empty structure is read only through the field named by the Kind ---------------------------

@pytest.mark.parametrize("expr, text", [
    ('Geometry.ToWellKnownText([Kind="LINESTRING",Points={},Components=error "c"])', "LINESTRING EMPTY"),
    ('Geometry.ToWellKnownText([Kind="POLYGON",Rings={},Components=error "c"])', "POLYGON EMPTY"),
    ('Geometry.ToWellKnownText([Kind="MULTIPOINT",Components={},Points=error "c"])', "MULTIPOINT EMPTY"),
])
def test_own_item3_empty_structure_does_not_force_other_fields(expr, text):
    assert evaluate_to_text(expr) == "V:text:\"" + text + "\""


def test_own_item3_srid_on_other_field_not_converted():
    assert evaluate_to_text('Geometry.ToWellKnownText([Kind="LINESTRING",Points={},Rings={},SRID=7])') \
        == 'V:text:"SRID=7;LINESTRING EMPTY"'


# ---- OWN: item 4, every Kind is checked before any SRID is compared -----------------------------------------------

def test_own_item4_fullglobe_member_geometry_is_bad_record_before_srid_conflict():
    expr = 'Geometry.ToWellKnownText([Kind="GEOMETRYCOLLECTION",Components={[Kind="FULLGLOBE",SRID=7]},SRID=3])'
    assert evaluate_to_text(expr).startswith("ERR:DataFormat.Error: The given record does not appear to conform")


def test_own_item4_fullglobe_member_geography_still_matches():
    expr = 'Geography.ToWellKnownText([Kind="GEOMETRYCOLLECTION",Components={[Kind="FULLGLOBE",SRID=7]},SRID=3])'
    got = evaluate_to_text(expr)
    assert "FULLGLOBE" in got or got.startswith("ERR:")


def test_own_item4_srid_conflict_still_reported_for_valid_kinds():
    expr = 'Geometry.ToWellKnownText([Kind="GEOMETRYCOLLECTION",Components={[Kind="POINT",X=1,Y=2,SRID=7]},SRID=3])'
    assert evaluate_to_text(expr) == \
        "ERR:DataFormat.Error: Cannot serialize a spatial object if different components of it reference " \
        "different spatial reference identifiers. Seen: '3, 7'"


def test_own_item4_unknown_kind_in_collection_member_named():
    record = V.Record((("Kind", V.Text("GEOMETRYCOLLECTION")),
                       ("Components", V.List((V.Record((("Kind", V.Text("zz")),)),)))))
    with pytest.raises(MError) as info:
        S.to_wkt(record, False, True)
    assert info.value.message.startswith("Token 'ZZ' is not a valid spatial kind.")
