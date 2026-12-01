"""Geography and Geometry well-known-text library (brief SF3): six functions.

Spatial values are ordinary M records: ``Kind`` plus coordinate fields (Longitude/Latitude for Geography, X/Y for
Geometry), optional Z, M and SRID, and ``Points`` / ``Rings`` / ``Components`` for the structured kinds. So no value
kind is added here.

Functions: Geography.FromWellKnownText, Geography.ToWellKnownText, GeographyPoint.From, Geometry.FromWellKnownText,
Geometry.ToWellKnownText, GeometryPoint.From. The Power BI saved answers (tests/pq_spatial_answers.json) are the
authority; each rule below names the answer it follows.

Reading: a lazy tokenizer (tokens are read only as the parser needs them; text after a complete value is ignored).
Token types: word 0, equal 1 (guess), number 2, semicolon 3, left paren 4 (guess), right paren 5, dot 6, comma 7.
The "found" token of an expectation error is the token just read, or the last token read at the end of the text.

Writing: strict. Records must match the shape of their Kind; any other field, null or text coordinate, or missing
structure raises the generic DataFormat.Error (BADREC) with the input record as Detail.

Numbers: .NET "G15" text (15 significant digits, uppercase E, at least two exponent digits, "-0" printed as 0).
"""
from __future__ import annotations

import math
import string

from . import values as V
from .values import MError, MValue, ParamSpec

DEFAULT_SRID = {"geography": 4326, "geometry": 0}

WORD, EQUAL, NUMBER, SEMI, LPAREN, RPAREN, DOT, COMMA = 0, 1, 2, 3, 4, 5, 6, 7
_TYPE_NAMES = {WORD: "Word", EQUAL: "Equal", NUMBER: "Number", SEMI: "Semicolon", LPAREN: "LeftParen",
               RPAREN: "RightParen", DOT: "Dot", COMMA: "Comma"}
_SINGLE = {"(": LPAREN, ")": RPAREN, ",": COMMA, ";": SEMI, "=": EQUAL, ".": DOT}
_WS = " \t\r\n"
_LETTERS = frozenset(string.ascii_letters)
_DIGITS = frozenset(string.digits)

PARSE_PREFIX = "Spatial text parsing failed. Either the input '"
PARSE_SUFFIX = "' is not valid Well Known Text input or it uses features that are not supported."
BADREC_TEXT = ("The given record does not appear to conform to what is expected for spatial values. Verify that the "
               "record and all nested records have Kind fields, that points have either Longitude and Latitude or X "
               "and Y coordinates, and that collection values have a Components field with valid records.")
KIND_TEXT = ("Token '{}' is not a valid spatial kind. Valid kinds are: POINT, LINESTRING, POLYGON, MULTIPOINT, "
             "MULTILINESTRING, MULTIPOLYGON, GEOMETRYCOLLECTION, and for geographic data only, FULLGLOBE.")
LAT_TEXT = "Invalid latitude coordinate {}. A latitude coordinate must be a value between -90.0 and +90.0 degrees."
LON_TEXT = "Invalid longitude coordinate {}. A longitude coordinate must be a value between -15069.0 and +15069.0 degrees"
RING_TEXT = ("Invalid spatial data: A polygon ring must contain at least four points, and the last point must be equal "
             "to the first point.")
LINE_TEXT = 'Invalid spatial data: the spatial type "LineString" must contain at least two points.'
FULLGLOBE_TEXT = 'Invalid spatial data: Invalid spatial type "FullGlobe".'
FULLGLOBE_COLLECTION_TEXT = 'Invalid spatial data: the spatial type "FullGlobe" cannot be part of a collection type.'
INT32_MIN, INT32_MAX = -2147483648, 2147483647
NAN = float("nan")


class _WktError(Exception):
    """Inner text of a parse failure (wrapped in the Spatial text parsing failed message)."""


def _g15(x: float) -> str:
    """.NET double.ToString("G15") as the Power BI answers print it."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    return ("%.15g" % x).replace("e", "E")


# ---- reading ----------------------------------------------------------------

class _Tok:
    __slots__ = ("kind", "text")

    def __init__(self, kind: int, text: str):
        self.kind = kind
        self.text = text


def _expect_text(name: str, found) -> str:
    return (f'Expecting token type "{name}" with text "" but found '
            f'"Type:[{found.kind}] Text:[{found.text}]".')


class _Lexer:
    def __init__(self, text: str):
        self.text = text
        self.pos = 0
        self.buf: list = []

    def scan(self, int_only: bool = False):
        text, n = self.text, len(self.text)
        while self.pos < n and text[self.pos] in _WS:
            self.pos += 1
        if self.pos >= n:
            return None
        c = text[self.pos]
        if c in _SINGLE:
            self.pos += 1
            return _Tok(_SINGLE[c], c)
        if c in _LETTERS:
            start = self.pos
            while self.pos < n and text[self.pos] in _LETTERS:
                self.pos += 1
            return _Tok(WORD, text[start:self.pos])
        if c in _DIGITS or c in "+-":
            return self._number(int_only)
        raise _WktError(f"Unexpected character '{c}' found in text.")

    def _number(self, int_only: bool) -> _Tok:
        text, n = self.text, len(self.text)
        start = self.pos
        if text[self.pos] in "+-":
            self.pos += 1
        while self.pos < n and text[self.pos] in _DIGITS:
            self.pos += 1
        if not int_only:
            dot_seen = False
            while self.pos < n:
                c = text[self.pos]
                if c in _DIGITS or c in "eE+-":
                    self.pos += 1
                elif c == "." and not dot_seen and self.pos + 1 < n and text[self.pos + 1] in _DIGITS:
                    dot_seen = True
                    self.pos += 1
                else:
                    break
        return _Tok(NUMBER, text[start:self.pos])


def _float(tok: _Tok) -> float:
    try:
        return float(tok.text)
    except ValueError:
        raise _WktError("Input string was not in a correct format.")


class _Parser:
    def __init__(self, text: str, geog: bool):
        self.lx = _Lexer(text)
        self.geog = geog
        self.last = None
        self.xname, self.yname = ("Longitude", "Latitude") if geog else ("X", "Y")

    def take(self, int_only: bool = False):
        tok = self.lx.buf.pop() if self.lx.buf else self.lx.scan(int_only)
        if tok is not None:
            self.last = tok
        return tok

    def peek(self):
        if not self.lx.buf:
            tok = self.lx.scan()
            if tok is None:
                return None
            self.lx.buf.append(tok)
        return self.lx.buf[-1]

    def fail(self, kind: int, tok):
        found = tok if tok is not None else self.last
        raise _WktError(_expect_text(_TYPE_NAMES[kind], found))

    def expect(self, kind: int):
        return self.want(kind, self.take())

    def want(self, kind: int, tok):
        if tok is None or tok.kind != kind:
            self.fail(kind, tok)
        return tok

    def num(self) -> float:
        return _float(self.expect(NUMBER))

    def coord(self):
        tok = self.take()
        if tok is not None and tok.kind == WORD and tok.text.upper() == "NULL":
            return None
        return _float(self.want(NUMBER, tok))

    def coords(self) -> list:
        vals = [self.num(), self.num()]
        while len(vals) < 4:
            tok = self.peek()
            if tok is None or not (tok.kind == NUMBER or (tok.kind == WORD and tok.text.upper() == "NULL")):
                break
            vals.append(self.coord())
        return vals

    def point_record(self, vals: list) -> dict:
        if self.geog:
            if not -90.0 <= vals[1] <= 90.0:
                raise _WktError(LAT_TEXT.format(_g15(vals[1])))
            if not -15069.0 <= vals[0] <= 15069.0:
                raise _WktError(LON_TEXT.format(_g15(vals[0])))
        rec = {"Kind": "POINT", self.xname: vals[0], self.yname: vals[1]}
        if len(vals) >= 3 and vals[2] is not None:
            rec["Z"] = vals[2]
        if len(vals) == 4 and vals[3] is not None:
            rec["M"] = vals[3]
        return rec

    def bare_point(self) -> dict:
        return self.point_record(self.coords())

    def nan_point(self) -> dict:
        return {"Kind": "POINT", self.xname: NAN, self.yname: NAN}

    def is_empty(self) -> bool:
        tok = self.peek()
        if tok is not None and tok.kind == WORD and tok.text.upper() == "EMPTY":
            self.take()
            return True
        return False

    def points_until_rparen(self) -> list:
        """Bare points separated by commas, up to and including the closing right paren."""
        pts = [self.bare_point()]
        while True:
            tok = self.take()
            if tok is not None and tok.kind == COMMA:
                pts.append(self.bare_point())
                continue
            self.want(RPAREN, tok)
            return pts

    def ring(self) -> dict:
        self.expect(LPAREN)
        pts = self.points_until_rparen()
        first, last = pts[0], pts[-1]
        if len(pts) < 4 or (first[self.xname], first[self.yname]) != (last[self.xname], last[self.yname]):
            raise _WktError(RING_TEXT)
        return {"Kind": "LINESTRING", "Points": [dict(p) for p in pts]}

    def rings_after_lparen(self) -> list:
        rings = []
        while True:
            if self.is_empty():
                pass  # a trailing or middle EMPTY ring is dropped (saved answers)
            else:
                rings.append(self.ring())
            tok = self.take()
            if tok is not None and tok.kind == COMMA:
                continue
            self.want(RPAREN, tok)
            return rings

    def linestring_points(self) -> list:
        self.expect(LPAREN)
        pts = self.points_until_rparen()
        if len(pts) < 2:
            raise _WktError(LINE_TEXT)
        return pts

    def geometry(self, word: _Tok, in_collection: bool) -> dict:
        w = word.text.upper()
        if w == "POINT":
            if self.is_empty():
                return self.nan_point()
            self.expect(LPAREN)
            rec = self.point_record(self.coords())
            self.expect(RPAREN)
            return rec
        if w == "LINESTRING":
            if self.is_empty():
                return {"Kind": "LINESTRING", "Points": []}
            return {"Kind": "LINESTRING", "Points": self.linestring_points()}
        if w == "POLYGON":
            if self.is_empty():
                return {"Kind": "POLYGON", "Rings": []}
            self.expect(LPAREN)
            return {"Kind": "POLYGON", "Rings": self.rings_after_lparen()}
        if w == "MULTIPOINT":
            return {"Kind": "MULTIPOINT", "Components": self.multipoint_members()}
        if w == "MULTILINESTRING":
            return {"Kind": "MULTILINESTRING", "Components": self.multiline_members()}
        if w == "MULTIPOLYGON":
            return {"Kind": "MULTIPOLYGON", "Components": self.multipolygon_members()}
        if w == "GEOMETRYCOLLECTION":
            return {"Kind": "GEOMETRYCOLLECTION", "Components": self.collection_members()}
        if w == "FULLGLOBE" and self.geog:
            if in_collection:
                raise _WktError(FULLGLOBE_COLLECTION_TEXT)
            return {"Kind": "FULLGLOBE"}
        if w == "FULLGLOBE":
            raise _WktError(FULLGLOBE_TEXT)
        raise _WktError(f'Unknown Tagged Text "{word.text}".')

    def members(self, one) -> list:
        """Parenthesised members separated by commas: ``( a, b )`` with one() reading each member."""
        self.expect(LPAREN)
        items = [one()]
        while True:
            tok = self.take()
            if tok is not None and tok.kind == COMMA:
                items.append(one())
                continue
            self.want(RPAREN, tok)
            return items

    def multipoint_members(self) -> list:
        if self.is_empty():
            return []

        def one() -> dict:
            if self.is_empty():
                return self.nan_point()
            self.expect(LPAREN)
            rec = self.bare_point()
            self.expect(RPAREN)
            return rec
        return self.members(one)

    def multiline_members(self) -> list:
        if self.is_empty():
            return []

        def one() -> dict:
            if self.is_empty():
                return {"Kind": "LINESTRING", "Points": []}
            return {"Kind": "LINESTRING", "Points": self.linestring_points()}
        return self.members(one)

    def multipolygon_members(self) -> list:
        if self.is_empty():
            return []

        def one() -> dict:
            if self.is_empty():
                return {"Kind": "POLYGON", "Rings": []}
            self.expect(LPAREN)
            return {"Kind": "POLYGON", "Rings": self.rings_after_lparen()}
        return self.members(one)

    def collection_members(self) -> list:
        if self.is_empty():
            return []

        def one() -> dict:
            tok = self.take()
            if tok is None or tok.kind != WORD:
                self.fail(WORD, tok)
            return self.geometry(tok, True)
        return self.members(one)


def _srid_quirk(srid: int) -> int:
    """Measured in the saved answers: SRID 2147483647 reads and writes as 2147483646 (cause not known)."""
    return srid - 1 if srid == INT32_MAX else srid


def _propagate_srid(node, srid: float) -> None:
    if isinstance(node, dict):
        node["SRID"] = srid
        for value in node.values():
            if isinstance(value, list):
                for item in value:
                    _propagate_srid(item, srid)


def _to_value(node):
    if isinstance(node, dict):
        return V.Record(tuple((key, _to_value(value)) for key, value in node.items()))
    if isinstance(node, list):
        return V.List(tuple(_to_value(item) for item in node))
    if isinstance(node, str):
        return V.Text(node)
    return V.Number(float(node))


def parse_wkt(text: str, geog: bool) -> MValue:
    """Geography.FromWellKnownText / Geometry.FromWellKnownText (brief R2, R11-R13)."""
    parser = _Parser(text, geog)
    try:
        srid = None
        tok = parser.take()
        if tok is None:
            raise _WktError('Unknown Tagged Text "".')
        if tok.kind == WORD and tok.text.upper() == "SRID":
            parser.expect(EQUAL)
            number = parser.take(int_only=True)
            if number is None or number.kind != NUMBER:
                parser.fail(NUMBER, number)
            try:
                srid = int(number.text)
            except ValueError:
                raise _WktError("Input string was not in a correct format.")
            if not INT32_MIN <= srid <= INT32_MAX:
                raise _WktError("Value was either too large or too small for an Int32.")
            srid = _srid_quirk(srid)
            parser.expect(SEMI)
            tok = parser.take()
            if tok is None:
                raise _WktError('Unknown Tagged Text "".')
            if tok.kind != WORD:
                raise _WktError(f'Unknown Tagged Text "{tok.text}".')
        rec = parser.geometry(tok, False)
    except _WktError as exc:
        inner = str(exc)
        raise MError("DataFormat.Error", PARSE_PREFIX + inner + PARSE_SUFFIX, detail=V.Text(text),
                     fmt=PARSE_PREFIX + inner + PARSE_SUFFIX)
    if srid is not None and srid != DEFAULT_SRID["geography" if geog else "geometry"]:
        _propagate_srid(rec, float(srid))
    return _to_value(rec)


# ---- writing ----------------------------------------------------------------

def _bad(top: V.Record) -> MError:
    return MError("DataFormat.Error", BADREC_TEXT, detail=top, fmt=BADREC_TEXT)


class _Writer:
    def __init__(self, top: V.Record, geog: bool):
        self.top = top
        self.geog = geog
        self.xname, self.yname = ("Longitude", "Latitude") if geog else ("X", "Y")

    def bad(self) -> MError:
        return _bad(self.top)

    def record(self, item) -> V.Record:
        item = V.force(item)
        if not isinstance(item, V.Record):
            raise self.bad()
        return item

    def check_fields(self, rec: V.Record, allowed: set) -> None:
        for name in rec.names():
            if name not in allowed:
                raise self.bad()

    def number(self, rec: V.Record, name: str, optional: bool):
        if not rec.has(name):
            if optional:
                return None
            raise self.bad()
        value = rec.get(name)
        if not isinstance(value, V.Number):
            raise self.bad()
        return value.value

    def kind(self, rec: V.Record) -> str:
        raw = rec.get("Kind")
        if not isinstance(raw, V.Text):
            raise self.bad()
        key = raw.value.upper()
        valid = {"POINT", "LINESTRING", "POLYGON", "MULTIPOINT", "MULTILINESTRING", "MULTIPOLYGON",
                 "GEOMETRYCOLLECTION"} | ({"FULLGLOBE"} if self.geog else set())
        if key in valid:
            return key
        if key == "FULLGLOBE":
            raise self.bad()
        raise MError("DataFormat.Error", KIND_TEXT.format(raw.value), detail=self.top, fmt=KIND_TEXT.format(raw.value))

    def structure(self, rec: V.Record, name: str) -> V.List:
        """The structure field (Points, Rings, Components): missing or not a list is an error before any shape check."""
        if not rec.has(name):
            raise MError("Expression.Error", f"The field '{name}' of the record wasn't found.")
        value = rec.get(name)
        if not isinstance(value, V.List):
            raise V.convert_error(value, V.TypeValue("list"))
        return value

    def items(self, rec: V.Record, name: str) -> list:
        return [self.record(item) for item in self.structure(rec, name).items]

    def srid_ok(self, rec: V.Record) -> None:
        self.number(rec, "SRID", True)

    def first_srid(self, rec: V.Record):
        """The SRID the writer prints: the first record in pre-order (top, then Points/Rings/Components) that has one."""
        if rec.has("SRID"):
            return rec.get("SRID")
        for name in ("Points", "Rings", "Components"):
            if rec.has(name) and isinstance(rec.get(name), V.List):
                for item in rec.get(name).items:
                    item = V.force(item)
                    if isinstance(item, V.Record):
                        found = self.first_srid(item)
                        if found is not None:
                            return found
        return None

    def point(self, rec: V.Record) -> tuple:
        """(x, y, z, m) of a POINT record; z and m are None when absent."""
        self.check_fields(rec, {"Kind", self.xname, self.yname, "Z", "M", "SRID"})
        x = self.number(rec, self.xname, False)
        y = self.number(rec, self.yname, False)
        z = self.number(rec, "Z", True)
        m = self.number(rec, "M", True)
        self.srid_ok(rec)
        return x, y, z, m

    def coords_text(self, rec: V.Record) -> str:
        x, y, z, m = self.point(rec)
        parts = [_g15(x), _g15(y)]
        if m is not None:
            parts.append(_g15(z) if z is not None else "null")
            parts.append(_g15(m))
        elif z is not None:
            parts.append(_g15(z))
        return " ".join(parts)

    def point_items(self, rec: V.Record, name: str) -> list:
        pts = self.items(rec, name)
        for p in pts:
            if self.kind(p) != "POINT":
                raise self.bad()
        return pts

    def geometry(self, rec: V.Record) -> str:
        """Full text of a geometry record, including its type word (POINT EMPTY, LINESTRING(...), ...)."""
        kind = self.kind(rec)
        if kind == "POINT":
            x, y, _, _ = self.point(rec)
            if math.isnan(x) and math.isnan(y):
                return "POINT EMPTY"
            return f"POINT({self.coords_text(rec)})"
        if kind == "FULLGLOBE":
            self.check_fields(rec, {"Kind", "SRID"})
            self.srid_ok(rec)
            return "FULLGLOBE"
        self.structure(rec, next(iter(_FIELD_OF[kind])))
        self.check_fields(rec, {"Kind", "SRID"} | _FIELD_OF[kind])
        self.srid_ok(rec)
        if kind == "LINESTRING":
            pts = self.point_items(rec, "Points")
            if not pts:
                return "LINESTRING EMPTY"
            return "LINESTRING(" + ", ".join(self.coords_text(p) for p in pts) + ")"
        if kind == "POLYGON":
            rings = self.rings(rec)
            if not rings:
                return "POLYGON EMPTY"
            return "POLYGON(" + ", ".join("(" + ", ".join(self.coords_text(p) for p in r) + ")" for r in rings) + ")"
        comps = self.items(rec, "Components")
        if kind == "MULTIPOINT":
            for c in comps:
                if self.kind(c) != "POINT":
                    raise self.bad()
                self.check_fields(c, {"Kind", self.xname, self.yname, "Z", "M", "SRID"})
                self.srid_ok(c)
            if not comps:
                return "MULTIPOINT EMPTY"
            return "MULTIPOINT(" + ", ".join("(" + self.coords_text(c) + ")" for c in comps) + ")"
        if kind == "MULTILINESTRING":
            texts = []
            for c in comps:
                if self.kind(c) != "LINESTRING":
                    raise self.bad()
                pts = self.point_items(c, "Points")
                texts.append("(" + ", ".join(self.coords_text(p) for p in pts) + ")")
            if not comps:
                return "MULTILINESTRING EMPTY"
            return "MULTILINESTRING(" + ", ".join(texts) + ")"
        if kind == "MULTIPOLYGON":
            texts = []
            for c in comps:
                if self.kind(c) != "POLYGON":
                    raise self.bad()
                rings = self.rings(c)
                if not rings:
                    texts.append("()")
                    continue
                texts.append("(" + ", ".join("(" + ", ".join(self.coords_text(p) for p in r) + ")"
                                             for r in rings) + ")")
            if not comps:
                return "MULTIPOLYGON EMPTY"
            return "MULTIPOLYGON(" + ", ".join(texts) + ")"
        # GEOMETRYCOLLECTION
        texts = []
        for c in comps:
            if self.kind(c) == "FULLGLOBE":
                raise self.bad()
            texts.append(self.geometry(c))
        if not comps:
            return "GEOMETRYCOLLECTION EMPTY"
        return "GEOMETRYCOLLECTION(" + ", ".join(texts) + ")"

    def rings(self, rec: V.Record) -> list:
        out = []
        for ring in self.items(rec, "Rings"):
            if self.kind(ring) != "LINESTRING":
                raise self.bad()
            self.check_fields(ring, {"Kind", "Points", "SRID"})
            self.srid_ok(ring)
            pts = self.point_items(ring, "Points")
            if len(pts) < 4:
                raise self.bad()
            first, last = pts[0], pts[-1]
            if (self.number(first, self.xname, False), self.number(first, self.yname, False)) != \
                    (self.number(last, self.xname, False), self.number(last, self.yname, False)):
                raise self.bad()
            out.append(pts)
        return out


_FIELD_OF = {
    "LINESTRING": {"Points"}, "POLYGON": {"Rings"}, "MULTIPOINT": {"Components"},
    "MULTILINESTRING": {"Components"}, "MULTIPOLYGON": {"Components"}, "GEOMETRYCOLLECTION": {"Components"},
}


def to_wkt(top: V.Record, geog: bool, omit_srid: bool) -> str:
    """Geography.ToWellKnownText / Geometry.ToWellKnownText (brief R6-R8)."""
    writer = _Writer(top, geog)
    body = writer.geometry(top)
    srid = writer.first_srid(top)
    if srid is not None and not omit_srid:
        if not isinstance(srid, V.Number):
            raise writer.bad()
        return f"SRID={_srid_quirk(V.to_int32(srid))};" + body
    return body


# ---- library functions ------------------------------------------------------

def _native(params: tuple, fn, return_type=None):
    specs = tuple(ParamSpec(name, type_, optional) for name, type_, optional in params)

    def invoke(bound: list) -> MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke, return_type=return_type)


def _num_nullable() -> V.TypeValue:
    return V.TypeValue("number", nullable=True)


def _point_from(geog: bool):
    xname, yname = ("Longitude", "Latitude") if geog else ("X", "Y")
    default = DEFAULT_SRID["geography" if geog else "geometry"]
    error_arity = "1 arguments were passed to a function which expects between 2 and 5."

    def make(first: MValue, second: MValue, z: MValue, m: MValue, srid: MValue) -> MValue:
        x, y = first.value, second.value
        if not (math.isfinite(x) and math.isfinite(y)):
            raise MError("Expression.Error", error_arity)
        fields = [("Kind", V.Text("POINT")), (xname, V.Number(x)), (yname, V.Number(y))]
        if not isinstance(z, V.Null):
            fields.append(("Z", V.Number(z.value)))
        if not isinstance(m, V.Null):
            fields.append(("M", V.Number(m.value)))
        if not isinstance(srid, V.Null):
            code = V.to_int32(srid)
            if code != default:
                fields.append(("SRID", V.Number(float(code))))
        return V.Record(tuple(fields))

    return _native((("longitude" if geog else "x", V.TypeValue("number"), False),
                    ("latitude" if geog else "y", V.TypeValue("number"), False),
                    ("z", _num_nullable(), True), ("m", _num_nullable(), True),
                    ("srid", _num_nullable(), True)), make, V.TypeValue("record"))


def _from_wkt(geog: bool):
    def invoke(text: MValue) -> MValue:
        if isinstance(text, V.Null):
            return V.Null()
        return parse_wkt(text.value, geog)

    return _native((("input", V.TypeValue("text", nullable=True), False),), invoke,
                   V.TypeValue("record", nullable=True))


def _to_wkt(geog: bool):
    def invoke(rec: MValue, omit: MValue) -> MValue:
        if isinstance(rec, V.Null):
            return V.Null()
        omit_srid = isinstance(omit, V.Logical) and omit.value
        return V.Text(to_wkt(rec, geog, omit_srid))

    return _native((("input", V.TypeValue("record", nullable=True), False),
                    ("omitSRID", V.TypeValue("logical", nullable=True), True)), invoke,
                   V.TypeValue("text", nullable=True))


SPATIAL_GLOBALS: dict = {
    "Geography.FromWellKnownText": _from_wkt(True),
    "Geography.ToWellKnownText": _to_wkt(True),
    "GeographyPoint.From": _point_from(True),
    "Geometry.FromWellKnownText": _from_wkt(False),
    "Geometry.ToWellKnownText": _to_wkt(False),
    "GeometryPoint.From": _point_from(False),
}
