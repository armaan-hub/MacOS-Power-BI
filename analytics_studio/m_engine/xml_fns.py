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
        if code in CODEPAGE_CODEC:
            return code
        if code in UNDECODABLE_CODEPAGES:
            raise _unsupported(f"Xml.Tables encoding {code} ({UNDECODABLE_CODEPAGES[code]})")
        raise V.generic_error("The text encoding is invalid.")
    raise _unsupported("Xml.Tables encoding argument of this type")


def decode_xml_input(value: V.MValue, encoding: Optional[V.MValue] = None) -> str:
    """Xml.Tables / Xml.Document input: Text or Binary in, text out (brief P1-P3)."""
    if isinstance(value, V.Text):
        return value.value  # text input ignores the encoding argument
    if not isinstance(value, V.Binary):
        raise V.generic_error("The parameter is expected to be of type Text.Type or Binary.Type.")
    code = _encoding_code_page(encoding)
    data = value.value
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8", "xml_input_per_byte")
    if data.startswith(codecs.BOM_UTF16_LE):
        return data[2:].decode("utf-16-le", "xml_input_per_byte")
    if data.startswith(codecs.BOM_UTF16_BE):
        return data[2:].decode("utf-16-be", "xml_input_per_byte")
    if code is None:
        return data.decode("utf-8", "xml_input_per_byte")
    errors = "xml_input_ascii_question" if code == 20127 else "xml_input_per_byte"
    return data.decode(CODEPAGE_CODEC[code], errors)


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


@dataclass
class Text:
    value: str
    line: int = 0
    position: int = 0


@dataclass
class CData:
    value: str
    line: int = 0
    position: int = 0


@dataclass
class Comment:
    value: str
    line: int = 0
    position: int = 0


@dataclass
class PI:
    target: str
    value: str
    line: int = 0
    position: int = 0


@dataclass
class Node:
    kind: str  # "document" (the root of the result) or "element"
    name: str = ""  # local name
    namespace: str = ""
    prefix: str = ""
    raw_name: str = ""
    attributes: List[Attr] = field(default_factory=list)
    children: list = field(default_factory=list)  # Node | Text | CData | Comment | PI
    line: int = 0
    position: int = 0


# ---------------------------------------------------------------------------------------------
# Characters
# ---------------------------------------------------------------------------------------------

_INVALID_CHAR = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
_NAME_START = re.compile(
    "[:A-Z_a-zÀ-ÖØ-öø-˿Ͱ-ͽͿ-῿‌-‍"
    "⁰-↏Ⰰ-⿯、-퟿豈-﷏ﷰ-�\U00010000-\U000effff]")
_NAME_CHAR = re.compile(
    "[:A-Z_a-zÀ-ÖØ-öø-˿Ͱ-ͽͿ-῿‌-‍"
    "⁰-↏Ⰰ-⿯、-퟿豈-﷏ﷰ-�\U00010000-\U000effff"
    "\\-.0-9·̀-ͯ‿-⁀]")
_WS = " \t\r\n"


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
    """Character index -> (line, position). Line breaks: LF, CRLF, lone CR. Position: UTF-16 units, 1-based."""

    def __init__(self, text: str):
        starts = [0]
        n = len(text)
        for i, c in enumerate(text):
            if c == "\n" or (c == "\r" and text[i + 1:i + 2] != "\n"):
                starts.append(i + 1)
        self.starts = starts
        astral = [0] * (n + 1)
        acc = 0
        for i, c in enumerate(text):
            if ord(c) > 0xFFFF:
                acc += 1
            astral[i + 1] = acc
        self.astral = astral
        self.n = n

    def line_pos(self, index: int) -> Tuple[int, int]:
        index = max(0, min(index, self.n))
        k = bisect.bisect_right(self.starts, index) - 1
        start = self.starts[k]
        return k + 1, (index - start) + (self.astral[index] - self.astral[start]) + 1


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
        text = self.text
        if text.startswith("&#", i):
            m = re.compile(r"&#(x[0-9A-Fa-f]+|[0-9]+);").match(text, i)
            if not m:
                raise self._generic(i)
            digits = m.group(1)
            value = int(digits[1:], 16) if digits[0] == "x" else int(digits)
            digits_index = i + 3 if digits[0] == "x" else i + 2
            if value > 0x10FFFF or not _is_xml_char_code(value):
                if value > 0x10FFFF:
                    raise self._generic(digits_index)
                raise _Fail(f"'{_shown(chr(value))}', hexadecimal value {'0x%02X' % value if value < 0x100 else '0x%04X' % value}, is an invalid character.",
                            digits_index)
            return m.end()
        m = re.compile(r"&([^;&<\s]*)(;?)").match(text, i)
        name = m.group(1) if m else ""
        if not name or not _is_name_start(name[0]) or not all(_is_name_char(x) for x in name) or m.group(2) != ";":
            raise _Fail("An error occurred while parsing EntityName.", i + 1)
        if name not in self.entities:
            raise _Fail(f"Reference to undeclared entity '{name}'.", i + 1)
        return m.end()

    def _markup(self, i: int) -> int:
        text = self.text
        if text.startswith("<!--", i):
            return self._comment(i)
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
            if not self.stack and not self.root_seen:
                raise _Fail("Data at the root level is invalid.", i)
            raise self._eof_error()
        if _is_name_start(text[i + 1]):
            return self._start_tag(i)
        raise self._invalid_char(i + 1, "name_start")

    def _comment(self, i: int) -> int:
        text = self.text
        end = text.find("-->", i + 4)
        if end < 0:
            raise self._generic(self.n)
        body = text[i + 4:end]
        bad = _INVALID_CHAR.search(body)
        if bad:
            raise self._generic(i + 4 + bad.start())
        k = body.find("--")
        if k >= 0:
            raise _Fail("An XML comment cannot contain '--', and '-' cannot be the last character.", i + 4 + k)
        if body.endswith("-"):
            raise self._generic(end - 1)
        return end + 3

    def _pi(self, i: int) -> int:
        text = self.text
        end = text.find("?>", i + 2)
        if end < 0:
            raise self._generic(self.n)
        m = re.compile(r"<\?([^\s?>]+)").match(text, i)
        target = m.group(1) if m else ""
        if target.lower() == "xml" and target == "xml":
            if i == 0:
                self._declaration(end + 2)
            else:
                raise _Fail("Unexpected XML declaration. The XML declaration must be the first node in the document, "
                            "and no white space characters are allowed to appear before it.", i + 2)
        return end + 2

    def _declaration(self, end: int):
        text = self.text
        head = re.compile(r"<\?xml[ \t\r\n]+").match(text)
        if not head:
            raise self._generic(5)
        m = re.compile(r"version[ \t\r\n]*=[ \t\r\n]*([\"'])([^\"']*)\1").match(text, head.end())
        if not m:
            raise _Fail("Syntax for an XML declaration is invalid.", head.end())
        if m.group(2) != "1.0":
            raise _Fail(f"Version number '{m.group(2)}' is invalid.", m.start(2))

    def _doctype(self, i: int) -> int:
        text = self.text
        m = re.compile(r"<!DOCTYPE[ \t\r\n]").match(text, i)
        if not m:
            raise self._generic(i)
        j = m.end()
        depth = 0
        quote = None
        while j < self.n:
            ch = text[j]
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            elif ch == ">" and depth == 0:
                break
            j += 1
        else:
            raise self._generic(self.n)
        body = text[i:j]
        for name in re.findall(r"<!ENTITY[ \t\r\n]+(?:%[ \t\r\n]+)?([^ \t\r\n%>\"']+)", body):
            self.entities.add(name)
        return j + 1

    def _end_tag(self, i: int) -> int:
        text = self.text
        j = i + 2
        if j >= self.n:
            if not self.stack:
                raise _Fail("Data at the root level is invalid.", i)
            raise self._eof_error()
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
        start_name, start_lt = self.stack[-1]
        # ws then '>' expected
        while k < self.n and text[k] in _WS:
            k += 1
        if k >= self.n:
            raise self._eof_error()
        if text[k] != ">":
            raise self._generic(k)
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
        if j < n and text[j] == "&":
            raise self._invalid_char(j, "name")
        if j < n and text[j] not in _WS + "/>=\"'<":
            raise self._generic(j)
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
                raise self._generic(j)
            if not _is_name_start(ch):
                if ch in "\"'=<" or ch == "/":
                    raise self._generic(j)
                raise self._invalid_char(j, "name_start")
            a_start = j
            while j < n and _is_name_char(text[j]):
                j += 1
            aname = text[a_start:j]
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
                raise self._generic(j)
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
        self.pending: Optional[list] = None  # [is_cdata, parts]
        self.in_cdata = False

    def _flush(self):
        if self.pending is None:
            return
        is_cdata, parts = self.pending
        self.pending = None
        if self.stack[-1] is self.doc:
            return
        value = "".join(parts)
        self.stack[-1].children.append(CData(value) if is_cdata else Text(value))

    def _chars(self, data: str):
        if self.stack[-1] is self.doc:
            return
        if self.pending is None or self.pending[0] != self.in_cdata:
            self._flush()
            self.pending = [self.in_cdata, []]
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
        node.line, node.position = self.loc.line_pos(lt)
        seen = set()
        for raw, value in pairs:
            at = pos_of.get(raw, name_index)
            if raw == "xmlns" or raw.startswith("xmlns:"):
                local_a = "xmlns" if raw == "xmlns" else raw[6:]
                node.attributes.append(Attr(local_a, XMLNS_NS, value, raw, xmlns=True))
                continue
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

    def on_cdata_end(self):
        self._flush()
        self.in_cdata = False

    def on_comment(self, data: str):
        self._flush()
        self.stack[-1].children.append(Comment(data))

    def on_pi(self, target: str, data: str):
        self._flush()
        self.stack[-1].children.append(PI(target, data))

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
    offsets = [0] * (len(text) + 1)
    off = 0
    for i, c in enumerate(text):
        o = ord(c)
        off += 1 if o < 0x80 else 2 if o < 0x800 else 3 if o < 0x10000 else 4
        offsets[i + 1] = off

    def convert(byte_index: int) -> int:
        return bisect.bisect_right(offsets, byte_index) - 1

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

