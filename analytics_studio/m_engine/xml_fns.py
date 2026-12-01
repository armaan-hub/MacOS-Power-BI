"""Xml input decoding and a strict XML parser with Power BI's error texts (Xml.Tables / Xml.Document inputs).

Functions only. Xml.Tables and Xml.Document are registered by a later slice.

How it works (rules P1-P6 of the Team-Thinker report; measured answers are the authority):
- decode_xml_input turns an M Text or Binary value into text: a BOM wins, UTF-8 by default, invalid bytes
  become U+FFFD one per byte, the encoding= declaration inside the XML is ignored.
- parse_xml runs a lexical pass first. The pass checks every token against XML 1.0 and returns the .NET
  message and position (1-based, UTF-16 units) of the first problem, and it records every start tag with
  its name and attribute positions. Then expat (stdlib, namespace processing OFF) builds the tree on the
  text before that problem, so expat's own error is used when it comes first. Namespaces are resolved
  here so xmlns declarations keep their document order.
"""
from __future__ import annotations

import bisect
import codecs
import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from xml.parsers import expat

from . import values as V
from .table_fns import _unsupported

XML_FAIL = "Xml processing failed. Either the input is invalid or it isn't supported."
XML_NS = "http://www.w3.org/XML/1998/namespace"
XMLNS_NS = "http://www.w3.org/2000/xmlns/"
PREDEFINED_ENTITIES = frozenset(["lt", "gt", "amp", "apos", "quot"])
# Power BI refuses a document whose general-entity expansion exceeds this many characters in total
# (1,024 ok, 1,500 fails; the exact threshold between 1,025 and 1,200 is unmeasured).
ENTITY_LIMIT = 1024
_ENTITY_VALUE_REF = re.compile(r"&([^;&]*);")


def _internal(message: str) -> V.MError:
    return V.MError("DataFormat.Error", f"{XML_FAIL} (Internal error: {message})")


class _Fail(Exception):
    """A parse error: .NET message text and the 0-based character index it refers to."""

    def __init__(self, message: str, index: int, positional: bool = True):
        super().__init__(message)
        self.message = message
        self.index = index
        self.positional = positional


def _per_byte_replacement(err: UnicodeError):
    return ("\ufffd" * (err.end - err.start), err.end)


def _ascii_question_replacement(err: UnicodeError):
    return ("?" * (err.end - err.start), err.end)


codecs.register_error("xml_input_per_byte", _per_byte_replacement)
codecs.register_error("xml_input_ascii_question", _ascii_question_replacement)

# Windows code page -> Python codec (brief P3). Code page 57002 has no Python codec.
CODEPAGE_CODEC = {
    0: "cp1252", 437: "cp437", 850: "cp850", 932: "cp932", 936: "gbk", 949: "cp949", 950: "cp950",
    1250: "cp1250", 1251: "cp1251", 1252: "cp1252", 1253: "cp1253", 1254: "cp1254", 1255: "cp1255",
    1256: "cp1256", 1257: "cp1257", 1258: "cp1258", 10000: "mac_roman", 12000: "utf-32-le",
    12001: "utf-32-be", 20127: "ascii", 20932: "euc_jp", 28591: "latin-1", 28592: "iso8859_2",
    28605: "iso8859_15", 38598: "iso8859_8", 50220: "iso2022_jp", 51932: "euc_jp", 54936: "gb18030",
    65000: "utf-7", 65001: "utf-8", 1200: "utf-16-le", 1201: "utf-16-be",
}
UNDECODABLE_CODEPAGES = {57002: "ISCII Devanagari, no Python codec"}
# Power BI's bytes differ from Python's codec in many places for these pages: refused by name (brief X1b item 4).
REFUSED_CODEPAGES = frozenset({38598, 65000, 932, 936, 949, 950, 20932, 51932, 50220})
# Single-byte pages: a byte the Windows table leaves undefined becomes the code point with the same value (C1 control).
SINGLE_BYTE_CODEPAGES = frozenset({0, 1250, 1251, 1252, 1253, 1254, 1255, 1257, 1258})
# Page 10000 (Macintosh): byte 0xBD is U+2126 in Power BI (Python gives U+03A9).
MAC_ROMAN_OVERRIDES = {0xBD: "Ω"}
# Undefined bytes that Power BI maps to a code point other than the same value (all measured, q2a batch).
SINGLE_BYTE_OVERRIDES = {
    1253: {0xAA: 0xF8F9, 0xD2: 0xF8FA, 0xFF: 0xF8FB},
    1255: {0xCA: 0x05BA, 0xD9: 0xF88D, 0xDA: 0xF88E, 0xDB: 0xF88F, 0xDC: 0xF890, 0xDD: 0xF891, 0xDE: 0xF892,
           0xDF: 0xF893, 0xFB: 0xF894, 0xFC: 0xF895, 0xFF: 0xF896},
    1257: {0xA1: 0xF8FC, 0xA5: 0xF8FD},
}
BOM_UTF32_LE = b"\xff\xfe\x00\x00"
BOM_UTF32_BE = b"\x00\x00\xfe\xff"


def _encoding_code_page(encoding: Optional[V.MValue]) -> Optional[int]:
    """Validate the encoding argument (brief P3). Returns None for the default."""
    if encoding is None or isinstance(encoding, V.Null):
        return None
    if isinstance(encoding, V.Text):
        raise V.generic_error(f'We cannot convert the value "{encoding.value}" to type Number.')
    if isinstance(encoding, V.Logical):
        raise V.generic_error(f"We cannot convert the value {'true' if encoding.value else 'false'} to type Number.")
    if isinstance(encoding, V.List):
        raise V.generic_error("We cannot convert a value of type List to type Number.")
    if isinstance(encoding, V.Number):
        val = encoding.value
        if math.isnan(val) or math.isinf(val) or not val.is_integer() \
                or val >= 2147483648 or val < -2147483648:
            raise V.generic_error("The number is out of range of a 32 bit integer value.")
        code = int(val)
        if code in REFUSED_CODEPAGES:
            raise _unsupported(f"text encoding {code}")
        if code in CODEPAGE_CODEC:
            return code
        if code in UNDECODABLE_CODEPAGES:
            raise _unsupported(f"Xml.Tables encoding {code} ({UNDECODABLE_CODEPAGES[code]})")
        raise V.generic_error("The text encoding is invalid.")
    raise _unsupported("Xml.Tables encoding argument of this type")


def decode_utf8_net(data: bytes) -> str:
    """UTF-8 the way the .NET Framework decodes it (measured in the Power BI answers, brief X1b item 3)."""
    def cont(b: int) -> bool:
        return 0x80 <= b <= 0xBF

    out: List[str] = []
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b < 0x80:
            out.append(chr(b))
            i += 1
            continue
        if 0xC2 <= b <= 0xDF:
            if i + 1 < n and cont(data[i + 1]):
                out.append(chr(((b & 0x1F) << 6) | (data[i + 1] & 0x3F)))
                i += 2
            else:
                out.append("�")
                i += 1
            continue
        if 0xE0 <= b <= 0xEF:
            lo, hi = (0xA0, 0xBF) if b == 0xE0 else (0x80, 0x9F) if b == 0xED else (0x80, 0xBF)
            need = 2
        elif 0xF0 <= b <= 0xF4:
            lo, hi = (0x90, 0xBF) if b == 0xF0 else (0x80, 0x8F) if b == 0xF4 else (0x80, 0xBF)
            need = 3
        else:  # 80-C1 and F5-FF
            out.append("�")
            i += 1
            continue
        if i + 1 < n and lo <= data[i + 1] <= hi:
            j, k = i + 2, 1
            while k < need and j < n and cont(data[j]):
                j += 1
                k += 1
            if k == need:
                out.append(data[i:j].decode("utf-8"))
            else:  # a truncated run is one U+FFFD that consumes the valid prefix
                out.append("�")
            i = j
        elif i + 1 < n and cont(data[i + 1]):  # second byte out of range: lead and second byte are one U+FFFD
            out.append("�")
            i += 2
        else:
            out.append("�")
            i += 1
    return "".join(out)


def _decode_utf16(data: bytes, big_endian: bool, bom: bool) -> str:
    """UTF-16 units; a lone surrogate is one U+FFFD. An odd trailing byte is dropped after a BOM (measured, w04);
    without a BOM it becomes one U+FFFD (kept from X1: not measured)."""
    units = []
    for k in range(0, len(data) - 1, 2):
        units.append((data[k] << 8 | data[k + 1]) if big_endian else (data[k + 1] << 8 | data[k]))
    out: List[str] = []
    k = 0
    while k < len(units):
        u = units[k]
        if 0xD800 <= u <= 0xDBFF and k + 1 < len(units) and 0xDC00 <= units[k + 1] <= 0xDFFF:
            out.append(chr(0x10000 + ((u - 0xD800) << 10) + (units[k + 1] - 0xDC00)))
            k += 2
            continue
        out.append("\ufffd" if 0xD800 <= u <= 0xDFFF else chr(u))
        k += 1
    if len(data) % 2 and not bom:
        out.append("\ufffd")
    return "".join(out)


def _decode_utf32(data: bytes, big_endian: bool) -> str:
    """UTF-32 units; an invalid unit (surrogate or above U+10FFFF) is one U+FFFD. A partial last unit is dropped
    (not measured)."""
    out: List[str] = []
    for k in range(0, len(data) - 3, 4):
        v = int.from_bytes(data[k:k + 4], "big" if big_endian else "little")
        out.append(chr(v) if v <= 0x10FFFF and not 0xD800 <= v <= 0xDFFF else "\ufffd")
    return "".join(out)


def _decode_single_byte(data: bytes, code: int) -> str:
    """Per byte. An undefined byte is the code point of the same value, except the bytes listed in
    SINGLE_BYTE_OVERRIDES (measured in the Power BI answers for code pages 1253, 1255 and 1257)."""
    codec = CODEPAGE_CODEC[code]
    overrides = SINGLE_BYTE_OVERRIDES.get(code, {})
    out: List[str] = []
    for b in data:
        if code == 10000 and b in MAC_ROMAN_OVERRIDES:
            out.append(MAC_ROMAN_OVERRIDES[b])
            continue
        if b in overrides:
            out.append(chr(overrides[b]))
            continue
        try:
            out.append(bytes([b]).decode(codec))
        except UnicodeDecodeError:
            out.append(chr(b))
    return "".join(out)


def decode_xml_input(value: V.MValue, encoding: Optional[V.MValue] = None) -> str:
    """Xml.Tables / Xml.Document input: Text or Binary in, text out (brief P1-P3)."""
    if isinstance(value, V.Text):
        return value.value  # text input ignores the encoding argument
    if not isinstance(value, V.Binary):
        raise V.generic_error("The parameter is expected to be of type Text.Type or Binary.Type.")
    code = _encoding_code_page(encoding)
    data = value.value
    if data.startswith(BOM_UTF32_LE):
        return _decode_utf32(data[4:], big_endian=False)
    if data.startswith(BOM_UTF32_BE):
        return _decode_utf32(data[4:], big_endian=True)
    if data.startswith(codecs.BOM_UTF8):
        return decode_utf8_net(data[3:])
    if data.startswith(codecs.BOM_UTF16_LE):
        return _decode_utf16(data[2:], big_endian=False, bom=True)
    if data.startswith(codecs.BOM_UTF16_BE):
        return _decode_utf16(data[2:], big_endian=True, bom=True)
    if code is None or code == 65001:
        return decode_utf8_net(data)
    if code == 12000:
        return _decode_utf32(data, big_endian=False)
    if code == 12001:
        return _decode_utf32(data, big_endian=True)
    if code == 1200:
        return _decode_utf16(data, big_endian=False, bom=False)
    if code == 1201:
        return _decode_utf16(data, big_endian=True, bom=False)
    if code == 20127:
        return data.decode("ascii", "xml_input_ascii_question")
    if code == 10000 or code in SINGLE_BYTE_CODEPAGES:
        return _decode_single_byte(data, code)
    return data.decode(CODEPAGE_CODEC[code], "xml_input_per_byte")


# ---------------------------------------------------------------------------------------------
# Tree
# ---------------------------------------------------------------------------------------------

@dataclass
class Attr:
    local: str
    namespace: str
    value: str
    raw_name: str
    xmlns: bool = False  # an xmlns or xmlns:prefix declaration (namespace XMLNS_NS)
    defaulted: bool = False  # supplied by an ATTLIST default, not written in the tag


class _Positioned:
    """Line and position are computed on first use from the character index and the shared locator."""
    loc: object
    index: int

    @property
    def line(self) -> int:
        return self.loc.line_pos(self.index)[0] if self.loc is not None else 0

    @property
    def position(self) -> int:
        return self.loc.line_pos(self.index)[1] if self.loc is not None else 0


@dataclass
class Text(_Positioned):
    value: str
    loc: object = field(default=None, repr=False, compare=False)
    index: int = field(default=0, repr=False, compare=False)


@dataclass
class CData(_Positioned):
    value: str
    loc: object = field(default=None, repr=False, compare=False)
    index: int = field(default=0, repr=False, compare=False)


@dataclass
class Comment(_Positioned):
    value: str
    loc: object = field(default=None, repr=False, compare=False)
    index: int = field(default=0, repr=False, compare=False)


@dataclass
class PI(_Positioned):
    target: str
    value: str
    loc: object = field(default=None, repr=False, compare=False)
    index: int = field(default=0, repr=False, compare=False)


@dataclass
class Node(_Positioned):
    kind: str  # "document" (the root of the result) or "element"
    name: str = ""  # local name
    namespace: str = ""
    prefix: str = ""
    raw_name: str = ""
    attributes: List[Attr] = field(default_factory=list)
    children: list = field(default_factory=list)  # Node | Text | CData | Comment | PI
    loc: object = field(default=None, repr=False, compare=False)
    index: int = field(default=0, repr=False, compare=False)

    @property
    def name_position(self) -> int:
        """One past the '<' (same line): where the name starts."""
        return self.position + 1


# ---------------------------------------------------------------------------------------------
# Characters
# ---------------------------------------------------------------------------------------------

_INVALID_CHAR = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
_NAME_START = re.compile(
    "[:A-Z_a-zÀ-ÖØ-öø-˿Ͱ-ͽͿ-῿‌-‍"
    "⁰-↏Ⰰ-⿯、-퟿豈-﷏ﷰ-＀｠-￼\U00010000-\U000effff]")
_NAME_CHAR = re.compile(
    "[:A-Z_a-zÀ-ÖØ-öø-˿Ͱ-ͽͿ-῿‌-‍"
    "⁰-↏Ⰰ-⿯、-퟿豈-﷏ﷰ-＀｠-￼\U00010000-\U000effff"
    "\\-.0-9·̀-ͯ‿-⁀]")
_WS = " \t\r\n"
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_ASTRAL = re.compile("[\U00010000-\U0010ffff]")
_NON_ASCII = re.compile("[^\x00-\x7f]")


def _is_name_start(c: str) -> bool:
    return bool(c) and _NAME_START.fullmatch(c) is not None


def _is_name_char(c: str) -> bool:
    return bool(c) and _NAME_CHAR.fullmatch(c) is not None


def _is_xml_char_code(v: int) -> bool:
    return v in (0x9, 0xA, 0xD) or 0x20 <= v <= 0xD7FF or 0xE000 <= v <= 0xFFFD or 0x10000 <= v <= 0x10FFFF


def _shown(c: str) -> str:
    """NUL is shown as '.', and a surrogate code point as U+FFFD (measured in the Power BI answers)."""
    if c == "\x00":
        return "."
    if 0xD800 <= ord(c) <= 0xDFFF:
        return "\ufffd"
    return c


def _hex_code(c: str) -> str:
    return "0x%02X" % ord(c)


class _Locator:
    """Character index -> (line, position). Line breaks: LF, CRLF, lone CR. Position: UTF-16 units, 1-based.

    Built on the first position request only (a 5 MB document does not pay for it until a position is read)."""

    def __init__(self, text: str):
        self.text = text
        self.n = len(text)
        self._starts: Optional[List[int]] = None
        self._astral: Optional[List[int]] = None

    def _build(self):
        starts = [0]
        for m in _LINE_BREAK.finditer(self.text):
            starts.append(m.end())
        self._starts = starts
        self._astral = [m.start() for m in _ASTRAL.finditer(self.text)]

    def line_pos(self, index: int) -> Tuple[int, int]:
        if self._starts is None:
            self._build()
        index = max(0, min(index, self.n))
        k = bisect.bisect_right(self._starts, index) - 1
        start = self._starts[k]
        astral = self._astral
        astral_between = bisect.bisect_left(astral, index) - bisect.bisect_left(astral, start)
        return k + 1, (index - start) + astral_between + 1


# ---------------------------------------------------------------------------------------------
# Lexical pass
# ---------------------------------------------------------------------------------------------

@dataclass
class _AttrRec:
    raw: str
    name_index: int
    value_open: int
    value_close: int


@dataclass
class _TagRec:
    lt: int
    name: str
    name_index: int
    attrs: List[_AttrRec]


class _Lexer:
    def __init__(self, text: str, loc: _Locator):
        self.text = text
        self.n = len(text)
        self.loc = loc
        self.records: List[_TagRec] = []
        self.stack: List[Tuple[str, int]] = []  # open elements: (raw name, index of '<')
        self.root_seen = False
        self.root_closed = False
        self.entities = set(PREDEFINED_ENTITIES)
        self.entity_decls: dict = {}  # internal general entities: name -> (value, value start, closing quote)
        self.entity_total = 0  # characters charged to general-entity references so far
        self._expansions: dict = {}  # name -> (produced, charged), memoized
        self.dtd_seen = False
        self.token_start = 0  # start of the token being lexed; expat only sees the text before it

    # -- error helpers ---------------------------------------------------------------------------
    def _generic(self, index: int) -> _Fail:
        return _Fail("not well-formed (invalid token)", index, True)

    def _eof_error(self) -> _Fail:
        if self.stack:
            names = ", ".join(name for name, _ in reversed(self.stack))
            return _Fail(f"Unexpected end of file has occurred. The following elements are not closed: {names}.",
                         self.n)
        if not self.root_seen:
            return _Fail("Root element is missing.", self.n, positional=False)
        return None

    def _invalid_char(self, index: int, context: str) -> _Fail:
        c = self.text[index]
        if context == "name_start":
            return _Fail(f"Name cannot begin with the '{_shown(c)}' character, hexadecimal value {_hex_code(c)}.",
                         index)
        if context == "name":
            return _Fail(f"The '{_shown(c)}' character, hexadecimal value {_hex_code(c)}, cannot be included in a name.",
                         index)
        if context == "text":
            return _Fail(f"'{_shown(c)}', hexadecimal value {_hex_code(c)}, is an invalid character.", index)
        return self._generic(index)

    # -- main loop -------------------------------------------------------------------------------
    def run(self) -> Optional[_Fail]:
        try:
            self._loop()
        except _Fail as fail:
            return fail
        return self._eof_error()

    def _loop(self):
        text, n = self.text, self.n
        i = 0
        while i < n:
            self.token_start = i
            c = text[i]
            if c == "<":
                i = self._markup(i)
            elif c == "&":
                i = self._reference(i, in_attr=False)
            else:
                m = re.compile(r"[<&]").search(text, i)
                j = m.start() if m else n
                chunk = text[i:j]
                bad = _INVALID_CHAR.search(chunk)
                if bad:
                    raise self._invalid_char(i + bad.start(), "text")
                if not self.stack:
                    k = next((x for x, ch in enumerate(chunk) if ch not in _WS), None)
                    if k is not None:
                        raise _Fail("Data at the root level is invalid.", i + k)
                elif "]]>" in chunk:
                    raise _Fail("']]>' is not allowed in character data.", i + chunk.index("]]>"))
                i = j

    def _reference(self, i: int, in_attr: bool) -> int:
        text, n = self.text, self.n
        if text.startswith("&#", i):
            j = i + 2
            hexmode = text.startswith("x", j)
            if hexmode:
                j += 1
            kind = "hexadecimal" if hexmode else "decimal"
            base = 16 if hexmode else 10
            dstart = j
            value = 0
            while j < n and text[j] in ("0123456789abcdefABCDEF" if hexmode else "0123456789"):
                value = value * base + int(text[j], 16)
                if value > 2147483647:
                    raise _Fail("Invalid value of a character entity reference.", j)
                j += 1
            if j == dstart or j >= n or text[j] != ";":
                raise _Fail(f"Invalid syntax for a {kind} numeric entity reference.", j)
            if value > 0x10FFFF:
                raise _Fail("'�', hexadecimal value 0xDC00, is an invalid character.", dstart)
            if not _is_xml_char_code(value):
                raise _Fail(f"'{_shown(chr(value))}', hexadecimal value {'0x%02X' % value if value < 0x100 else '0x%04X' % value}, is an invalid character.",
                            dstart)
            return j + 1
        m = re.compile(r"&([^;&<\s]*)(;?)").match(text, i)
        name = m.group(1) if m else ""
        if not name or not _is_name_start(name[0]) or not all(_is_name_char(x) for x in name):
            raise _Fail("An error occurred while parsing EntityName.", i + 1)
        k = i + 1 + len(name)
        if m.group(2) != ";":
            if k >= n:
                raise self._generic(n)
            raise _Fail(f"'{text[k]}' is an unexpected token. The expected token is ';'.", k)
        if name not in self.entities:
            raise _Fail(f"Reference to undeclared entity '{name}'.", i + 1)
        if name in self.entity_decls:
            self.entity_total += self._expand(name, (name,))[1]
            if self.entity_total > ENTITY_LIMIT:
                raise _Fail("The input document has exceeded a limit set by MaxCharactersFromEntities.", i,
                            positional=False)
        return m.end()

    def _expand(self, name: str, chain: tuple) -> Tuple[int, int]:
        """(characters the entity produces, characters charged for it): the charge adds every nested reference's
        charge, so each expansion event counts (a 3-level laughs entity charges 3,000; Power BI refuses it).
        Memoized: each entity is expanded once."""
        if name in self._expansions:
            return self._expansions[name]
        value, vstart, _ = self.entity_decls[name]
        produced = 0
        nested = 0
        pos = 0
        for m in _ENTITY_VALUE_REF.finditer(value):
            produced += m.start() - pos
            pos = m.end()
            ref = m.group(1)
            if ref.startswith("#") or ref in PREDEFINED_ENTITIES:
                produced += 1
            elif ref in self.entity_decls:
                if ref in chain:
                    raise _Fail(f"General entity '{ref}' references itself.", self.entity_decls[ref][2])
                p, c = self._expand(ref, chain + (ref,))
                produced += p
                nested += c
            elif ref not in self.entities:
                raise _Fail(f"Reference to undeclared entity '{ref}'.", vstart + m.start() + 1)
        produced += len(value) - pos
        self._expansions[name] = (produced, produced + nested)
        return self._expansions[name]

    def _markup(self, i: int) -> int:
        text = self.text
        if text.startswith("<!-", i) and not text.startswith("<!--", i):
            if i + 3 < self.n:
                raise _Fail(f"'{text[i + 3]}' is an unexpected token. The expected token is '-'.", i + 3)
            raise self._generic(self.n)
        if text.startswith("<!--", i):
            return self._comment(i)
        if text.startswith("<![", i) and not text.startswith("<![CDATA[", i):
            word = re.compile(r"[A-Za-z]*").match(text, i + 3).group(0)
            if word and word != "CDATA":
                raise _Fail(f"'{word}' is an unexpected token. The expected token is 'CDATA['.", i + 3)
            raise self._generic(i)
        if text.startswith("<![CDATA[", i):
            end = text.find("]]>", i + 9)
            if end < 0:
                raise _Fail("Unexpected end of file while parsing CDATA has occurred.", self.n)
            if not self.stack:
                raise _Fail("Data at the root level is invalid.", i)
            bad = _INVALID_CHAR.search(text, i + 9, end)
            if bad:
                raise self._invalid_char(bad.start(), "text")
            return end + 3
        if text.startswith("<?", i):
            return self._pi(i)
        if text.startswith("<!", i):
            return self._doctype(i)
        if text.startswith("</", i):
            return self._end_tag(i)
        if i + 1 >= self.n:
            if not self.stack:
                raise _Fail("Data at the root level is invalid.", i)  # a lone '<' outside the root element
            raise self._eof_error()
        if _is_name_start(text[i + 1]):
            return self._start_tag(i)
        raise self._invalid_char(i + 1, "name_start")

    def _comment(self, i: int) -> int:
        text, n = self.text, self.n
        k = text.find("--", i + 4)  # the first "--" ends the comment only when it is followed by '>'
        body_end = n if k < 0 else k
        bad = _INVALID_CHAR.search(text, i + 4, body_end)
        if bad:
            raise self._invalid_char(bad.start(), "text")
        if k < 0:
            raise _Fail("Unexpected end of file while parsing Comment has occurred.", n)
        if text[k + 2:k + 3] != ">":
            raise _Fail("An XML comment cannot contain '--', and '-' cannot be the last character.", k)
        return k + 3

    def _pi(self, i: int) -> int:
        text, n = self.text, self.n
        m = re.compile(r"<\?([^\s?>]+)").match(text, i)
        if m and m.group(1) == "xml" and i == 0:
            return self._declaration(i)
        end = text.find("?>", i + 2)
        if end < 0:
            if not m:
                raise self._invalid_char(i + 2, "name_start")
            raise _Fail("Unexpected end of file while parsing PI has occurred.", n)
        if not m:
            raise self._invalid_char(i + 2, "name_start")
        target = m.group(1)
        if target.lower() == "xml":
            if target != "xml":
                raise _Fail(f"'{target}' is an invalid name for processing instructions.", i + 2)
            raise _Fail("Unexpected XML declaration. The XML declaration must be the first node in the document, "
                        "and no white space characters are allowed to appear before it.", i + 2)
        bad = _INVALID_CHAR.search(text, i + 2, end)
        if bad:
            raise self._invalid_char(bad.start(), "text")
        return end + 2

    def _declaration(self, i: int) -> int:
        """<?xml version="1.0" encoding=... standalone=...?> at the start of the document. Returns the index after '?>'."""
        text, n = self.text, self.n
        j = i + 5
        if j >= n or text[j] not in _WS:
            raise self._generic(j if j < n else n)

        def skip_ws(k: int) -> int:
            while k < n and text[k] in _WS:
                k += 1
            return k

        def quoted(k: int) -> int:
            """Index of the closing quote of the literal that starts at k (which must be a quote)."""
            if k >= n or text[k] not in "\"'":
                token_end = k
                while token_end < n and text[token_end] not in _WS + "?>":
                    token_end += 1
                if k >= n:
                    raise self._generic(n)
                raise _Fail(f"'{text[k:token_end]}' is an unexpected token. The expected token is '\"' or '''.", k)
            close = text.find(text[k], k + 1)
            if close < 0:
                raise self._generic(n)
            return close

        j = skip_ws(j)
        if not text.startswith("version", j):
            raise _Fail("Syntax for an XML declaration is invalid.", j)
        j = skip_ws(j + 7)
        if j >= n or text[j] != "=":
            raise _Fail("Syntax for an XML declaration is invalid.", j)
        j = skip_ws(j + 1)
        close = quoted(j)
        if text[j + 1:close] != "1.0":
            raise _Fail(f"Version number '{text[j + 1:close]}' is invalid.", j + 1)
        j = close + 1
        while True:
            had_ws = j < n and text[j] in _WS
            j = skip_ws(j)
            if j >= n:
                raise self._generic(n)
            if text.startswith("?>", j):
                return j + 2
            if text[j] == "?":
                raise _Fail("'?' is an unexpected token. The expected token is ''>''.", j)
            if not had_ws:
                raise _Fail(f"'{text[j]}' is an unexpected token. The expected token is '?>'.", j)
            word_end = j
            while word_end < n and (text[word_end].isalpha() or text[word_end] == "-"):
                word_end += 1
            word = text[j:word_end]
            if word not in ("encoding", "standalone"):
                raise _Fail("Syntax for an XML declaration is invalid.", j)
            k = skip_ws(word_end)
            if k >= n or text[k] != "=":
                raise _Fail("Syntax for an XML declaration is invalid.", k if k < n else n)
            k = skip_ws(k + 1)
            close = quoted(k)
            value = text[k + 1:close]
            if word == "standalone" and value not in ("yes", "no"):
                raise _Fail("Syntax for an XML declaration is invalid.", k)
            j = close + 1

    def _doctype(self, i: int) -> int:
        text, n = self.text, self.n
        if self.stack:
            if text.startswith("<!DOCTYPE", i):
                raise _Fail("Unexpected DTD declaration.", i + 2)
            raise self._generic(i)
        if not self.stack and self.root_seen:
            if self.dtd_seen and text.startswith("<!DOCTYPE", i):
                raise _Fail("Cannot have multiple DTDs.", i)
            raise _Fail("Data at the root level is invalid.", i)
        if self.dtd_seen:
            raise _Fail("Cannot have multiple DTDs.", i)
        word = re.compile(r"<!([A-Za-z]*)").match(text, i).group(1)
        if word != "DOCTYPE":
            if word.upper() == "DOCTYPE":
                raise _Fail(f"'{word}' is an unexpected token. The expected token is 'DOCTYPE'.", i + 2)
            raise self._generic(i)
        j = i + 9
        if j >= n:
            raise self._generic(n)
        if text[j] not in _WS:
            raise _Fail(f"'{text[j]}' is an unexpected token. Expecting white space.", j)
        self.dtd_seen = True
        quote = None
        while j < n:
            ch = text[j]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "[":
                j = self._subset(j + 1) + 1  # the index of ']' plus one
                while j < n and text[j] in _WS:
                    j += 1
                if j >= n:
                    raise self._generic(n)
                if text[j] != ">":
                    raise self._generic(j)
                return j + 1
            elif ch == ">":
                return j + 1
            j += 1
        raise self._generic(n)

    def _subset(self, j: int) -> int:
        """Internal DTD subset from just after '['. Returns the index of the ']'. Comments and PIs are skipped."""
        text, n = self.text, self.n
        while True:
            while j < n and text[j] in _WS:
                j += 1
            if j >= n:
                raise self._generic(n)
            if text[j] == "]":
                return j
            if text.startswith("<!--", j):
                end = text.find("-->", j + 4)
                if end < 0:
                    raise self._generic(n)
                j = end + 3
                continue
            if text.startswith("<?", j):
                end = text.find("?>", j + 2)
                if end < 0:
                    raise self._generic(n)
                j = end + 2
                continue
            if text.startswith("<!ENTITY", j):
                j = self._entity_decl(j)
                continue
            if text.startswith("<!", j):
                for kw in ("<!ELEMENT", "<!ATTLIST", "<!NOTATION"):
                    if text.startswith(kw, j):
                        j = self._skip_decl(j)
                        break
                else:
                    raise _Fail("Expected DTD markup was not found.", j + 2)
                continue
            if text[j] == "\x00":
                raise self._invalid_char(j, "text")
            raise _Fail("Expected DTD markup was not found.", j)

    def _skip_decl(self, j: int) -> int:
        text, n = self.text, self.n
        quote = None
        j += 2
        while j < n:
            ch = text[j]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == ">":
                return j + 1
            j += 1
        raise self._generic(n)

    def _entity_decl(self, j: int) -> int:
        """<!ENTITY name "value"> inside the internal subset. Parameter entities are skipped (not general)."""
        text, n = self.text, self.n
        k = j + 8
        if k >= n or text[k] not in _WS:
            raise self._generic(k if k < n else n)
        while k < n and text[k] in _WS:
            k += 1
        is_param = k < n and text[k] == "%"
        if is_param:
            k += 1
            if k >= n or text[k] not in _WS:
                raise self._generic(k if k < n else n)
            while k < n and text[k] in _WS:
                k += 1
        name_start = k
        while k < n and _is_name_char(text[k]):
            k += 1
        name = text[name_start:k]
        if not name or not _is_name_start(name[0]):
            raise self._generic(name_start)
        if k >= n:
            raise self._generic(n)
        if text[k] not in _WS:
            raise _Fail(f"'{text[k]}' is an unexpected token. Expecting white space.", k)
        while k < n and text[k] in _WS:
            k += 1
        if k >= n:
            raise self._generic(n)
        if text.startswith(("SYSTEM", "PUBLIC"), k) and not is_param:
            # external entity: accepted, never loaded; a reference to it adds no text (Power BI answer m34)
            self.entities.add(name)
            literals = 2 if text.startswith("PUBLIC", k) else 1
            k += 6
            for _ in range(literals):
                while k < n and text[k] in _WS:
                    k += 1
                if k >= n or text[k] not in "\"'":
                    raise self._generic(min(k, n))
                close = text.find(text[k], k + 1)
                if close < 0:
                    raise self._generic(n)
                k = close + 1
                while k < n and text[k] in _WS:
                    k += 1
            if k >= n or text[k] != ">":
                raise self._generic(min(k, n))
            return k + 1
        if text[k] in "\"'":
            quote = text[k]
            close = text.find(quote, k + 1)
            if close < 0:
                raise self._generic(n)
            if not is_param:
                self.entities.add(name)
                self.entity_decls.setdefault(name, (text[k + 1:close], k + 1, close))
            k = close + 1
            while k < n and text[k] in _WS:
                k += 1
            if k >= n:
                raise self._generic(n)
            if text[k] != ">":
                raise self._generic(k)
            return k + 1
        raise self._generic(k)

    def _check_qname(self, name: str, start: int) -> None:
        """Colon rules of a name (element, end tag or attribute), measured in the Power BI answers."""
        if name.startswith(":"):
            raise _Fail("Name cannot begin with the ':' character, hexadecimal value 0x3A.", start)
        colons = [k for k, c in enumerate(name) if c == ":"]
        if len(colons) > 1:
            raise _Fail("The ':' character, hexadecimal value 0x3A, cannot be included in a name.",
                         start + colons[1])
        if name.endswith(":"):
            k = start + len(name)  # the local part is empty: the next character must start a name
            if k >= self.n:
                raise self._eof_error() or self._generic(self.n)
            raise self._invalid_char(k, "name_start")

    def _end_tag(self, i: int) -> int:
        text = self.text
        j = i + 2
        if j >= self.n:
            if not self.stack:
                raise _Fail("Data at the root level is invalid.", i)
            raise self._eof_error()
        if text[j] == ">" and self.stack:
            raise _Fail("Unexpected end of file while parsing Name has occurred.", j)
        if not _is_name_start(text[j]):
            if not self.stack:
                raise _Fail("Unexpected end tag.", j)
            raise self._invalid_char(j, "name_start")
        k = j
        while k < self.n and _is_name_char(text[k]):
            k += 1
        name = text[j:k]
        if not self.stack:
            raise _Fail("Unexpected end tag.", j)
        self._check_qname(name, j)
        start_name, start_lt = self.stack[-1]
        # ws then '>' expected
        while k < self.n and text[k] in _WS:
            k += 1
        if k >= self.n:
            raise self._eof_error()
        if text[k] != ">":
            raise _Fail(f"'{text[k]}' is an unexpected token. The expected token is '>'.", k)
        if name != start_name:
            line, pos = self.loc.line_pos(start_lt + 1)
            end_line, end_pos = self.loc.line_pos(j)
            raise _Fail(f"The '{start_name}' start tag on line {line} position {pos} does not match the end tag of "
                        f"'{name}'. Line {end_line}, position {end_pos}.", j, positional=False)
        self.stack.pop()
        if not self.stack:
            self.root_closed = True
        return k + 1

    def _start_tag(self, lt: int) -> int:
        text, n = self.text, self.n
        j = lt + 1
        while j < n and _is_name_char(text[j]):
            j += 1
        name = text[lt + 1:j]
        self._check_qname(name, lt + 1)
        if j < n and text[j] == "&":
            raise self._invalid_char(j, "name")
        if j < n and text[j] not in _WS + "/>=\"'<":
            raise self._invalid_char(j, "name")
        attrs: List[_AttrRec] = []
        seen = set()
        selfclose = False
        while True:
            while j < n and text[j] in _WS:
                j += 1
            if j >= n:
                if not self.stack:
                    raise _Fail("Data at the root level is invalid.", lt)
                raise self._eof_error()
            ch = text[j]
            if ch == ">":
                j += 1
                break
            if ch == "/":
                if text[j + 1:j + 2] == ">":
                    selfclose = True
                    j += 2
                    break
                if j + 1 >= n:
                    raise self._eof_error() if self.stack else _Fail("Data at the root level is invalid.", lt)
                raise _Fail(f"'{text[j + 1]}' is an unexpected token. The expected token is '>'.", j + 1)
            if ch in "\"'<=" or ch == ":" or not _is_name_start(ch):
                raise self._invalid_char(j, "name_start")
            a_start = j
            while j < n and _is_name_char(text[j]):
                j += 1
            aname = text[a_start:j]
            self._check_qname(aname, a_start)
            if j < n and text[j] == "&":
                raise self._invalid_char(j, "name")
            while j < n and text[j] in _WS:
                j += 1
            if j >= n:
                raise self._eof_error() if self.stack else _Fail("Data at the root level is invalid.", lt)
            if text[j] != "=":
                raise _Fail(f"'{text[j]}' is an unexpected token. The expected token is '='.", j)
            j += 1
            while j < n and text[j] in _WS:
                j += 1
            if j >= n:
                raise self._eof_error() if self.stack else _Fail("Data at the root level is invalid.", lt)
            if text[j] not in "\"'":
                raise _Fail(f"'{text[j]}' is an unexpected token. The expected token is '\"' or '''.", j)
            quote = text[j]
            j += 1
            vstart = j
            while True:
                if j >= n:
                    raise _Fail("There is an unclosed literal string.", n)
                ch = text[j]
                if ch == quote:
                    break
                if ch == "<":
                    raise _Fail("'<', hexadecimal value 0x3C, is an invalid attribute character.", j)
                if ch == "&":
                    j = self._reference(j, in_attr=True)
                    continue
                if not _is_xml_char_code(ord(ch)):
                    raise self._invalid_char(j, "text")
                j += 1
            value_close = j
            if aname in seen:
                raise _Fail(f"'{aname}' is a duplicate attribute name.", a_start)
            seen.add(aname)
            attrs.append(_AttrRec(aname, a_start, vstart - 1, value_close))
            j += 1
            if j < n and text[j] not in _WS + "/>":
                if _is_name_start(text[j]):
                    raise _Fail(f"'{text[j]}' is an unexpected token. Expecting white space.", j)
                raise self._invalid_char(j, "name_start")
        self.records.append(_TagRec(lt, name, lt + 1, attrs))
        if not self.stack and self.root_closed:
            raise _Fail("There are multiple root elements.", lt + 1)
        self.root_seen = True
        if selfclose:
            if not self.stack:
                self.root_closed = True
        else:
            self.stack.append((name, lt))
        return j


# ---------------------------------------------------------------------------------------------
# Tree building (expat on the text the lexical pass accepted)
# ---------------------------------------------------------------------------------------------

class _Builder:
    def __init__(self, text: str, loc: _Locator, records: List[_TagRec], bytes_to_char):
        self.text = text
        self.loc = loc
        self.by_lt = {r.lt: r for r in records}
        self.bytes_to_char = bytes_to_char
        self.doc = Node(kind="document")
        self.stack: List[Node] = [self.doc]
        self.ns_stack: List[dict] = [{"xml": XML_NS, "": ""}]
        self.depth = 0
        self.pending: Optional[list] = None  # [is_cdata, parts, character index of the first part]
        self.in_cdata = False
        self.cdata_index = 0  # character index of the '<' of the CDATA section being read

    def _flush(self):
        if self.pending is None:
            return
        is_cdata, parts, index = self.pending
        self.pending = None
        if self.stack[-1] is self.doc:
            return
        value = "".join(parts)
        node = CData(value, self.loc, index) if is_cdata else Text(value, self.loc, index)
        self.stack[-1].children.append(node)

    def _here(self) -> int:
        """Character index of the expat event being handled."""
        return self.bytes_to_char(self.p.CurrentByteIndex)

    def _chars(self, data: str):
        if self.stack[-1] is self.doc:
            return
        if self.pending is None or self.pending[0] != self.in_cdata:
            self._flush()
            self.pending = [self.in_cdata, [], self.cdata_index if self.in_cdata else self._here()]
        self.pending[1].append(data)

    def on_start(self, name: str, attrs: list):
        self._flush()
        lt = self.bytes_to_char(self.p.CurrentByteIndex)
        rec = self.by_lt.get(lt)
        pairs = [(attrs[i], attrs[i + 1]) for i in range(0, len(attrs), 2)]
        pos_of = {a.raw: a.name_index for a in rec.attrs} if rec else {}
        open_of = {a.raw: a.value_open for a in rec.attrs} if rec else {}
        name_index = rec.name_index if rec else lt + 1
        scope = dict(self.ns_stack[-1])
        for raw, value in pairs:
            if raw == "xmlns":
                scope[""] = value
            elif raw.startswith("xmlns:"):
                prefix = raw[6:]
                at = open_of.get(raw, name_index)
                if value == "":
                    raise _Fail("Invalid namespace declaration.", at)
                if prefix == "xmlns":
                    raise _Fail('Prefix "xmlns" is reserved for use by XML.', pos_of.get(raw, name_index))
                if (prefix == "xml") != (value == XML_NS):
                    raise _Fail('Prefix "xml" is reserved for use by XML and can be mapped only to namespace name '
                                '"http://www.w3.org/XML/1998/namespace".', pos_of.get(raw, name_index))
                scope[prefix] = value
        self.ns_stack.append(scope)
        if ":" in name:
            prefix, local = name.split(":", 1)
            if ":" in local:
                raise _Fail("The ':' character, hexadecimal value 0x3A, cannot be included in a name.",
                            name_index + name.index(":", name.index(":") + 1))
        else:
            prefix, local = "", name
        if prefix and prefix not in scope:
            raise _Fail(f"'{prefix}' is an undeclared prefix.", name_index)
        node = Node(kind="element", name=local, namespace=scope.get(prefix, ""), prefix=prefix, raw_name=name)
        node.loc, node.index = self.loc, lt
        seen = set()
        for raw, value in pairs:
            at = pos_of.get(raw, name_index)
            if raw == "xmlns" or raw.startswith("xmlns:"):
                local_a = "xmlns" if raw == "xmlns" else raw[6:]
                node.attributes.append(Attr(local_a, XMLNS_NS, value, raw, xmlns=True))
                continue
            if raw == "xml:space" and value not in ("default", "preserve"):
                raise _Fail(f"'{value}' is an invalid xml:space value.", at)
            if ":" in raw:
                ap, al = raw.split(":", 1)
                if ap not in scope:
                    raise _Fail(f"'{ap}' is an undeclared prefix.", at)
                ans = scope[ap]
            else:
                al, ans = raw, ""
            if (ans, al) in seen:
                raise _Fail(f"'{raw}' is a duplicate attribute name.", at)
            seen.add((ans, al))
            node.attributes.append(Attr(al, ans, value, raw, defaulted=raw not in pos_of))
        self.stack[-1].children.append(node)
        self.stack.append(node)

    def on_end(self, name: str):
        self._flush()
        self.stack.pop()
        self.ns_stack.pop()

    def on_chars(self, data: str):
        self._chars(data)

    def on_cdata_start(self):
        self._flush()
        self.in_cdata = True
        self.cdata_index = self._here()

    def on_cdata_end(self):
        self._flush()
        self.in_cdata = False

    def on_comment(self, data: str):
        self._flush()
        self.stack[-1].children.append(Comment(data, self.loc, self._here()))

    def on_pi(self, target: str, data: str):
        self._flush()
        self.stack[-1].children.append(PI(target, data, self.loc, self._here()))

    def build(self, text: str, final: bool) -> Node:
        p = expat.ParserCreate("utf-8", None)
        self.p = p
        p.ordered_attributes = True
        p.StartElementHandler = self.on_start
        p.EndElementHandler = self.on_end
        p.CharacterDataHandler = self.on_chars
        p.StartCdataSectionHandler = self.on_cdata_start
        p.EndCdataSectionHandler = self.on_cdata_end
        p.CommentHandler = self.on_comment
        p.ProcessingInstructionHandler = self.on_pi
        try:
            p.Parse(text.encode("utf-8", "surrogatepass"), final)
        except expat.ExpatError as err:
            # expat's own text and the character index of its error (used only where the lexical pass passed)
            raise _Fail(expat.ErrorString(err.code), self.bytes_to_char(p.ErrorByteIndex), True)
        self._flush()
        return self.doc


def _byte_to_char_map(text: str):
    """UTF-8 byte offset (as expat reports it) -> character index. Sparse: only non-ASCII characters are tabled."""
    if text.isascii():
        return lambda byte_index: byte_index
    table = None

    def convert(byte_index: int) -> int:
        nonlocal table
        if table is None:
            table = []  # (char index, byte start, utf-8 length) of every non-ASCII character
            extra = 0
            for m in _NON_ASCII.finditer(text):
                ch = ord(m.group(0))
                size = 2 if ch < 0x800 else 3 if ch < 0x10000 else 4
                table.append((m.start(), m.start() + extra, size))
                extra += size - 1
            table_starts[:] = [row[1] for row in table]
        j = bisect.bisect_right(table_starts, byte_index) - 1
        if j < 0:
            return byte_index
        char_index, byte_start, size = table[j]
        offset = byte_index - byte_start
        return char_index if offset < size else char_index + offset - (size - 1)

    table_starts: List[int] = []
    return convert


def _to_fail(loc: _Locator, err: _Fail) -> V.MError:
    if not err.positional:
        return _internal(err.message)
    line, pos = loc.line_pos(err.index)
    return _internal(f"{err.message} Line {line}, position {pos}.")


def parse_xml(text: str) -> Node:
    """Strict XML 1.0 with namespaces (brief P4-P5). Returns a "document" node: prolog nodes, then the root."""
    loc = _Locator(text)
    if text.startswith("﻿"):
        raise _to_fail(loc, _Fail("Data at the root level is invalid.", 0))
    lexer = _Lexer(text, loc)
    lex_err = lexer.run()
    if lex_err is None:
        try:
            return _Builder(text, loc, lexer.records, _byte_to_char_map(text)).build(text, True)
        except _Fail as fail:
            raise _to_fail(loc, fail)
    # the lexical error stands unless expat or a namespace rule fails earlier in the text
    prefix = text[:lexer.token_start]
    try:
        _Builder(prefix, loc, lexer.records, _byte_to_char_map(prefix)).build(prefix, False)
    except _Fail as fail:
        raise _to_fail(loc, fail)
    raise _to_fail(loc, lex_err)

