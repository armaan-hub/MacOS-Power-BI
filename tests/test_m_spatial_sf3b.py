"""SF3b fix pass for the spatial well-known-text library (brief SF3b, fix items 1-15).

Rows: tests/pq_spatial_answers_sf3b.json, from the Team-Thinker TASK 103 batches (x, m, n, k, g, srid) and the
corrected g8 batch (ids g8c-*). Each row is evaluated with evaluate_to_text and compared exactly with the saved
Power BI answer. KNOWN_DIFFERENT lists rows that still differ, with the reason; each one is asserted to still differ.

OWN tests (marked OWN below) are derived from the brief's rules and the Power BI answers, not copied from one row.
"""
import json
import math
import os
import random

import pytest

from analytics_studio.m_engine import spatial_fns as S
from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.m_engine.values import MError

ROWS_FILE = os.path.join(os.path.dirname(__file__), "pq_spatial_answers_sf3b.json")

KNOWN_DIFFERENT = {
    "t103-g2-g048": ("one G15 element: Power BI's double for the literal 0.1406922263931875 is the next double up "
                     "from the nearest double the engine reads; the G15 rounding rule agrees on the other 10,199 "
                     "values (number-literal conversion question, not G15)"),
}

with open(ROWS_FILE, encoding="utf-8") as handle:
    ROWS = json.load(handle)


def _rec(**fields):
    return V.Record(tuple(fields.items()))


def _list(*items):
    return V.List(tuple(items))


def _point(x, y, **extra):
    fields = {"Kind": V.Text("POINT"), "X": V.Number(x), "Y": V.Number(y)}
    fields.update(extra)
    return V.Record(tuple(fields.items()))


def _nested_gc(depth: int, inner: V.Record) -> V.Record:
    node = inner
    for _ in range(depth):
        node = V.Record((("Kind", V.Text("GEOMETRYCOLLECTION")), ("Components", V.List((node,)))))
    return node


@pytest.mark.parametrize("row", ROWS, ids=[row["id"] for row in ROWS])
def test_sf3b_row_matches_power_bi_saved_answer(row):
    got = evaluate_to_text(row["expr"])
    if row["id"] in KNOWN_DIFFERENT:
        assert got != row["answer"], f"now matches; remove from KNOWN_DIFFERENT: {KNOWN_DIFFERENT[row['id']]}"
        return
    assert got == row["answer"]


def test_sf3b_row_count_and_ids():
    ids = [row["id"] for row in ROWS]
    assert len(ids) == len(set(ids)) == 2145
    assert set(KNOWN_DIFFERENT) <= set(ids)


# ---- OWN: item 1, SRID 2147483647 is read and written exactly ---------------------------------------------

def test_own_item1_no_srid_quirk_left():
    assert not hasattr(S, "_srid_quirk")


def test_own_item1_srid_max_round_trip_text_and_record():
    assert evaluate_to_text('Geography.ToWellKnownText(Geography.FromWellKnownText("SRID=2147483647;POINT(1 2)"))') \
        == 'V:text:"SRID=2147483647;POINT(1 2)"'
    assert evaluate_to_text('Geometry.FromWellKnownText("SRID=2147483647;POINT(1 2)")[SRID]') == "V:number:2147483647"
    assert evaluate_to_text('Geometry.ToWellKnownText([Kind="POINT",X=1,Y=2,SRID=2147483647])') \
        == 'V:text:"SRID=2147483647;POINT(1 2)"'


# ---- OWN: item 2, the "=" token is named Equals ------------------------------------------------------------

def test_own_item2_equals_token_name():
    got = evaluate_to_text('Geometry.FromWellKnownText("SRID(4326);POINT(1 2)")')
    assert 'Expecting token type "Equals" with text "" but found "Type:[4] Text:[(]".' in got


# ---- OWN: item 3, collection members are read as tagged text -----------------------------------------------

@pytest.mark.parametrize("text, found", [
    ("GEOMETRYCOLLECTION(POINT(1 2),)", ")"),
    ("GEOMETRYCOLLECTION(POINT(1 2),(", "("),
    ("GEOMETRYCOLLECTION(=", "="),
    ("GEOMETRYCOLLECTION(1", "1"),
    ("GEOMETRYCOLLECTION(", ""),
])
def test_own_item3_collection_member_tagged_text(text, found):
    with pytest.raises(MError) as info:
        S.parse_wkt(text, True)
    assert f'Unknown Tagged Text "{found}".' in info.value.message


# ---- OWN: item 4, whitespace at the end of text is the token found -----------------------------------------

@pytest.mark.parametrize("text, found", [
    ("POINT(1 ", "Type:[8] Text:[ ]"),
    ("POINT ( ", "Type:[8] Text:[ ]"),
    ("POINT(1 2 ", "Type:[8] Text:[ ]"),
    ("POINT(1 2", "Type:[2] Text:[2]"),
])
def test_own_item4_end_of_text_whitespace(text, found):
    with pytest.raises(MError) as info:
        S.parse_wkt(text, True)
    assert found in info.value.message


# ---- OWN: item 5, a coordinate may be Number ["." Number] with whitespace around the dot -------------------

@pytest.mark.parametrize("text, x", [
    ("POINT(1. 5 2)", 1.5), ("POINT(1 .5 2)", 1.5), ("POINT(1 . 5 2)", 1.5), ("POINT(1.  5 2)", 1.5),
    ("POINT(1.5e1 2)", 15.0), ("POINT(100. 1)", None),
])
def test_own_item5_dot_grammar(text, x):
    if x is None:
        with pytest.raises(MError) as info:
            S.parse_wkt(text, True)
        assert 'found "Type:[5] Text:[)]"' in info.value.message
        return
    value = S.parse_wkt(text, True)
    assert value.get("Longitude").value == x


def test_own_item5_dot_errors():
    with pytest.raises(MError) as info:
        S.parse_wkt("POINT(1.)", True)
    assert 'found "Type:[5] Text:[)]"' in info.value.message
    with pytest.raises(MError) as info:
        S.parse_wkt("POINT(1.e1 2)", True)
    assert 'found "Type:[0] Text:[e]"' in info.value.message
    for text in ("POINT(1e5.5 2)", "POINT(1e5 .5 2)", "SRID=1e3;POINT(1 2)"):
        with pytest.raises(MError) as info:
            S.parse_wkt(text, True)
        assert "Input string was not in a correct format." in info.value.message


# ---- OWN: item 6, G15 ties round away from zero -------------------------------------------------------------

@pytest.mark.parametrize("x, text", [
    (774907725243646.5, "774907725243647"),
    (250019979686382.5, "250019979686383"),
    (650238276822.0625, "650238276822.063"),
    (0.5, "0.5"),
    (-774907725243646.5, "-774907725243647"),  # negative ties symmetric (guess; not in the Power BI rows)
])
def test_own_item6_g15_ties_away_from_zero(x, text):
    assert S._g15(x) == text


# ---- OWN: item 7, overflow is an error; subnormals still match -----------------------------------------------

@pytest.mark.parametrize("text", ["POINT(1e309 2)", "POINT(-1e309 2)"])
def test_own_item7_overflow_is_error(text):
    with pytest.raises(MError) as info:
        S.parse_wkt(text, True)
    assert "Value was either too large or too small for a Double." in info.value.message


def test_own_item7_subnormal_parses():
    assert S.parse_wkt("POINT(1e-320 2)", True).get("Longitude").value == 1e-320


# ---- OWN: item 8, eager lookahead after a tagged-text word and after EMPTY ----------------------------------

def test_own_item8_bad_character_after_word_is_reported_first():
    for text in ("XYZ\x01", "POINT\x01(1 2)", "POINT EMPTY\x01"):
        with pytest.raises(MError) as info:
            S.parse_wkt(text, False)
        assert "Unexpected character '\x01' found in text." in info.value.message


def test_own_item8_whitespace_stops_the_lookahead_and_tail_is_ignored():
    empty = S.parse_wkt("POINT EMPTY \x01", False)  # whitespace before the bad character: not read
    assert math.isnan(empty.get("X").value) and math.isnan(empty.get("Y").value)
    assert S.parse_wkt("POINT(1 2) \x01junk", False).get("X").value == 1.0  # text after ")" is ignored


# ---- OWN: item 9, nesting limit 28 (parse) and the writer guard (500 levels) --------------------------------

def _gc_text(levels: int, tail: str) -> str:
    return "GEOMETRYCOLLECTION(" * levels + tail + ")" * levels


@pytest.mark.parametrize("levels, tail, ok", [
    (27, "POINT(1 2)", True), (27, "POINT EMPTY", True), (27, "POLYGON((0 0,0 1,1 1,0 0))", True),
    (27, "MULTIPOINT EMPTY", True), (27, "GEOMETRYCOLLECTION EMPTY", True),
    (27, "MULTIPOINT((1 2))", False), (27, "MULTIPOINT(EMPTY)", False), (27, "MULTILINESTRING((0 0,1 1))", False),
    (27, "MULTIPOLYGON(((0 0,0 1,1 1,0 0)))", False), (28, "POINT(1 2)", False),
])
def test_own_item9_nesting_limit(levels, tail, ok):
    text = _gc_text(levels, tail)
    if ok:
        S.parse_wkt(text, True)
    else:
        with pytest.raises(MError) as info:
            S.parse_wkt(text, True)
        assert "only 28 levels of nesting are supported in collection types." in info.value.message


def test_own_item9_deep_text_is_error_not_recursion():
    with pytest.raises(MError):
        S.parse_wkt(_gc_text(3000, "POINT(1 2)"), True)


def test_own_item9_writer_guard_500_levels():
    ok = _nested_gc(499, _point(1, 2))
    assert S.to_wkt(ok, False, True).startswith("GEOMETRYCOLLECTION(")
    with pytest.raises(MError) as info:
        S.to_wkt(_nested_gc(501, _point(1, 2)), False, True)
    assert "not supported by this engine yet" in info.value.message


# ---- OWN: item 10, unknown Kind names in the message per character; non-top kinds are BADREC ----------------

@pytest.mark.parametrize("kind, shown", [
    ("Foo", "FOO"), ("ß", "ß"), ("POıNT", "POıNT"), ("LINEſTRING", "LINEſTRING"), ("POİNT", "POİNT"),
])
def test_own_item10_unknown_kind_message(kind, shown):
    top = _rec(Kind=V.Text(kind), X=V.Number(1.0), Y=V.Number(2.0))
    with pytest.raises(MError) as info:
        S.to_wkt(top, False, True)
    assert f"Token '{shown}' is not a valid spatial kind." in info.value.message


def test_own_item10_unknown_kind_in_point_of_multipoint_is_badrec():
    bad = V.Record((("Kind", V.Text("Foo")), ("X", V.Number(1.0)), ("Y", V.Number(2.0))))
    top = V.Record((("Kind", V.Text("MULTIPOINT")), ("Components", V.List((bad,)))))
    with pytest.raises(MError) as info:
        S.to_wkt(top, False, True)
    assert info.value.message == S.BADREC_TEXT


# ---- OWN: item 11, empty structures are "<KIND> EMPTY" whatever the other fields --------------------------

def test_own_item11_empty_structure_ignores_other_fields():
    top = V.Record((("Kind", V.Text("LINESTRING")), ("Points", V.List(())), ("Z", V.Number(3.0)),
                    ("Foo", V.Text("x"))))
    assert S.to_wkt(top, False, True) == "LINESTRING EMPTY"


def test_own_item11_srid_converted_first_on_empty_structure():
    top = V.Record((("Kind", V.Text("LINESTRING")), ("Points", V.List(())), ("SRID", V.Text("x"))))
    assert evaluate_to_text('Geometry.ToWellKnownText([Kind="LINESTRING",Points={},SRID="x"])') \
        == 'ERR:Expression.Error: We cannot convert the value "x" to type Number.'
    with pytest.raises(MError) as info:
        S.to_wkt(top, False, True)
    assert info.value.message == 'We cannot convert the value "x" to type Number.'


def test_own_item11_srid_seven_on_empty_structure():
    assert evaluate_to_text('Geometry.ToWellKnownText([Kind="LINESTRING",Points={},SRID=7])') \
        == "V:text:\"SRID=7;LINESTRING EMPTY\""


# ---- OWN: item 12, FULLGLOBE is a Geography collection member only ------------------------------------------

def test_own_item12_fullglobe_in_collection_geography():
    assert evaluate_to_text('Geography.ToWellKnownText([Kind="GEOMETRYCOLLECTION",Components={[Kind="FULLGLOBE"]}])') \
        == 'V:text:"GEOMETRYCOLLECTION(FULLGLOBE)"'


def test_own_item12_fullglobe_rejected_by_geometry_and_in_multipoint():
    collection = V.Record((("Kind", V.Text("GEOMETRYCOLLECTION")),
                           ("Components", V.List((V.Record((("Kind", V.Text("FULLGLOBE")),)),)))))
    with pytest.raises(MError) as info:
        S.to_wkt(collection, False, True)
    assert info.value.message == S.BADREC_TEXT
    multi = V.Record((("Kind", V.Text("MULTIPOINT")),
                      ("Components", V.List((V.Record((("Kind", V.Text("FULLGLOBE")),)),)))))
    with pytest.raises(MError) as info:
        S.to_wkt(multi, True, True)
    assert info.value.message == S.BADREC_TEXT


# ---- OWN: item 13, one distinct SRID per object, pre-order list, also with omitSRID true --------------------

@pytest.mark.parametrize("expr, text", [
    ('Geometry.ToWellKnownText([Kind="LINESTRING",Points={[Kind="POINT",X=1,Y=2,SRID=5],[Kind="POINT",X=1,Y=2,SRID=6]}],true)',
     "Cannot serialize a spatial object if different components of it reference different spatial reference identifiers. Seen: '5, 6'"),
    ('Geometry.ToWellKnownText([Kind="LINESTRING",Points={[Kind="POINT",X=1,Y=2,SRID=5],[Kind="POINT",X=1,Y=2]},SRID=7])',
     "Cannot serialize a spatial object if different components of it reference different spatial reference identifiers. Seen: '7, 5'"),
])
def test_own_item13_distinct_srid_error(expr, text):
    assert evaluate_to_text(expr) == "ERR:DataFormat.Error: " + text


def test_own_item13_one_distinct_value_prints_and_none_is_skipped():
    top = V.Record((("Kind", V.Text("LINESTRING")),
                    ("Points", V.List((_point(1, 2), _point(1, 2, SRID=V.Number(6.0))))),))
    assert S.to_wkt(top, False, False) == "SRID=6;LINESTRING(1 2, 1 2)"


# ---- OWN: item 14, NaN ring endpoints are BADREC; closure compares x and y only -------------------------------

def _ring(points):
    return V.Record((("Kind", V.Text("LINESTRING")), ("Points", V.List(tuple(points)))))


def _polygon(points):
    return V.Record((("Kind", V.Text("POLYGON")), ("Rings", V.List((_ring(points),)))))


def test_own_item14_nan_ring_endpoint_is_badrec():
    nan = float("nan")
    points = [_point(0, 0), _point(0, 1), _point(1, 1), _point(nan, 0)]
    with pytest.raises(MError) as info:
        S.to_wkt(_polygon(points), False, True)
    assert info.value.message == S.BADREC_TEXT


def test_own_item14_ring_last_point_differs_only_in_y_is_badrec():
    points = [_point(0, 0), _point(0, 1), _point(1, 1), _point(0, 2)]
    with pytest.raises(MError) as info:
        S.to_wkt(_polygon(points), False, True)
    assert info.value.message == S.BADREC_TEXT


def test_own_item14_ring_closure_ignores_z_and_nested_srid():
    points = [_point(0, 0, Z=V.Number(5.0)), _point(0, 1), _point(1, 1), _point(0, 0, Z=V.Number(9.0))]
    assert S.to_wkt(_polygon(points), False, True).startswith("POLYGON((0 0 5, 0 1, 1 1, 0 0 9))")


# ---- OWN: item 15, an error argument raises before arity and type errors --------------------------------------

@pytest.mark.parametrize("expr, message", [
    ('GeometryPoint.From(1,2,3,4,5,error "e")', "Expression.Error: e"),
    ('GeometryPoint.From(error "e")', "Expression.Error: e"),
    ('GeometryPoint.From("x",error "b")', "Expression.Error: b"),
    ('GeometryPoint.From(null,error "e")', "Expression.Error: e"),
    ('Geometry.ToWellKnownText(5,error "b")', "Expression.Error: b"),
    ('Geometry.FromWellKnownText("POINT(1 2)",error "b")', "Expression.Error: b"),
    ('Geography.ToWellKnownText(error "e",2,3)', "Expression.Error: e"),
])
def test_own_item15_error_argument_wins(expr, message):
    assert evaluate_to_text(expr) == "ERR:" + message


def test_own_item15_arity_and_type_errors_without_error_argument():
    assert evaluate_to_text('GeometryPoint.From(1,2,3,4,5,6)').startswith(
        "ERR:Expression.Error: 6 arguments were passed to a function which expects between 2 and 5.")
    assert evaluate_to_text('Geometry.FromWellKnownText(1,2)').startswith("ERR:Expression.Error:")


# ---- OWN: fuzz, only MError or success (new alphabet: dots, exponents, whitespace, escapes) ---------------

_ALPHABET = ["POINT", "POINT ", "EMPTY", " EMPTY", "LINESTRING", "POLYGON", "MULTIPOINT", "GEOMETRYCOLLECTION",
             "SRID", "SRID=", "=", "(", ")", ",", ";", ".", " ", "\t", "\n", "1", "2", "5", "0", "e", "E", "+", "-",
             "1e5", "1.5", "x", "\x01", "İ", "NULL", "FULLGLOBE", "2147483647", "1e309"]


def test_own_fuzz_100k_texts_only_error_or_success():
    rng = random.Random(103)
    errors = 0
    for _ in range(100000):
        text = "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 12)))
        for geog in (True, False):
            try:
                S.parse_wkt(text, geog)
            except MError as exc:
                assert exc.reason == "DataFormat.Error", (text, exc.reason)
                errors += 1
    assert errors > 0


def _fuzz_value(rng: random.Random, depth: int):
    choice = rng.random()
    if depth >= 4 or choice < 0.3:
        return rng.choice([V.Null(), V.Text(rng.choice(["POINT", "x", ""])),
                           V.Number(rng.choice([float("nan"), 1.0, 2.0, 1.5, 2147483647.0, 7.0, 1e300])),
                           V.Logical(True)])
    fields = []
    for name in rng.sample(["Kind", "X", "Y", "Z", "SRID", "Points", "Rings", "Components", "Foo"], rng.randint(0, 5)):
        if name == "Kind":
            fields.append((name, V.Text(rng.choice(["POINT", "LINESTRING", "POLYGON", "MULTIPOINT", "FULLGLOBE",
                                                    "GEOMETRYCOLLECTION", "Foo"]))))
        elif name in ("Points", "Rings", "Components"):
            fields.append((name, V.List(tuple(_fuzz_value(rng, depth + 1) for _ in range(rng.randint(0, 3))))))
        else:
            fields.append((name, _fuzz_value(rng, depth + 1)))
    return V.Record(tuple(fields))


def test_own_fuzz_100k_records_only_error_or_success():
    rng = random.Random(104)
    errors = 0
    for _ in range(100000):
        record = _fuzz_value(rng, 0)
        if not isinstance(record, V.Record):
            continue
        for geog in (True, False):
            try:
                S.to_wkt(record, geog, rng.random() < 0.5)
            except MError as exc:
                assert exc.reason in ("DataFormat.Error", "Expression.Error"), exc.reason
                errors += 1
    assert errors > 0
