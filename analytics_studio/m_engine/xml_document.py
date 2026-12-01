"""Xml.Document(contents, optional encoding): the document table of an XML document (brief X3).

Input: decode_xml_input and parse_xml of xml_fns.py, as for Xml.Tables (a text input is not stripped of a leading
U+FEFF: it is an error; the encoding argument is ignored for text input). The rules are D1-D8 of Team-Thinker TASK 85
(the executable model is the Document part of model2_h.py); the Power BI answers are the authority
(tests/pq_xml_document_answers.json).

Shape rules in one place:
- One row for the root element: Name:text (local name), Namespace:text (its namespace URI, '' if none),
  Value:any, Attributes:table (D1).
- Attributes:table has Name, Namespace, Value (all text), one row per attribute in document order. xmlns declarations
  and attributes in the xml namespace (xml:lang, xml:space) are left out; other namespaced attributes keep their URI (D4).
- Value (D2, D3, D7): element children and no text (non-blank text or any CDATA section) give a nested table of the
  same four columns, one row per child, whitespace between children dropped. Text only, or CDATA: text, with text
  nodes escaped (&, <, > only) and CDATA content raw. No children and no text (empty, whitespace-only, comments or
  processing instructions only): an empty table of the same four columns.
- Mixed content (children and text): the inner XML text (D5). Text nodes escaped, whitespace-only text nodes dropped,
  CDATA sections kept verbatim as <![CDATA[...]]>, comments and processing instructions dropped, child elements written
  as <name attr="v">...</name>, or <name attr="v" /> when self-closing in the source.
- Namespace declarations (D8, guess): an element or attribute inside the inner XML whose prefix is bound outside the
  inner XML, and not yet declared inside it, gets the xmlns declaration written on it (first use only).
"""
from __future__ import annotations

from . import values as V
from .xml_fns import XML_NS, CData, Node, Text, decode_xml_input, is_self_closing, parse_xml

DOC_COLS = (("Name", "text"), ("Namespace", "text"), ("Value", "any"), ("Attributes", "table"))
ATTR_COLS = (("Name", "text"), ("Namespace", "text"), ("Value", "text"))
_WS = " \t\r\n"


def _esc_text(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _esc_attr(t: str) -> str:
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("\n", "&#xA;").replace("\r", "&#xD;"))


def _space(e: Node, inherited: bool) -> bool:
    """Effective xml:space="preserve" on e (own or inherited); "default" cancels it, other values inherit (D)."""
    for a in e.attributes:
        if a.namespace == XML_NS and a.local == "space":
            if a.value == "preserve":
                return True
            if a.value == "default":
                return False
    return inherited


def _decls(node: Node) -> dict:
    """Namespace declarations on the start tag: prefix ('' for the default namespace) -> URI."""
    out = {}
    for a in node.attributes:
        if a.xmlns:
            out["" if a.raw_name == "xmlns" else a.raw_name[6:]] = a.value
    return out


def _selfclosing(node: Node, text: str) -> bool:
    if node.children:
        return False
    if node.selfclosing is not None:  # entity markup: the flag from the replacement text
        return node.selfclosing
    return is_self_closing(text, node.index)


def _attributes_table(node: Node) -> V.Table:
    rows = tuple((V.Text(a.local), V.Text(a.namespace), V.Text(a.value))
                 for a in node.attributes if not a.xmlns and a.namespace != XML_NS)
    return V.Table(ATTR_COLS, rows)


def _outer(e: Node, text: str, outside: dict, shown: dict, with_tag: bool, pres: bool = False) -> str:
    """Inner XML of a container, or (with_tag) the serialised element e. outside: prefix -> URI in scope at e's start tag
    (for a container: including its own declarations). shown: prefixes declared in the output by the ancestors inside
    the inner XML. One frame per level, so deep documents do not exhaust the stack."""
    own = _decls(e) if with_tag else {}
    pres = _space(e, pres)
    if with_tag:
        here = {**outside, **own}
        shown_here = {**shown, **own}
        extra = []
        if e.namespace and outside.get(e.prefix) == e.namespace and e.prefix not in shown_here and e.prefix != "xml":
            extra.append((e.prefix, e.namespace))
            shown_here[e.prefix] = e.namespace
        for a in e.attributes:
            if a.xmlns or ":" not in a.raw_name or not a.namespace:
                continue
            p = a.raw_name.split(":", 1)[0]
            if p != "xml" and outside.get(p) == a.namespace and p not in shown_here:
                extra.append((p, a.namespace))
                shown_here[p] = a.namespace
    else:
        here = outside
        shown_here = shown
        extra = []
    pieces = []
    for c in e.children:
        if isinstance(c, Text):
            if c.value.strip(_WS) or (pres and c.value):
                pieces.append(_esc_text(c.value))
        elif isinstance(c, CData):
            pieces.append("<![CDATA[" + c.value + "]]>")
        elif isinstance(c, Node):
            pieces.append(_outer(c, text, here, shown_here, True, pres))
    if not with_tag:
        return "".join(pieces)
    # A: source-order attributes (own xmlns included), then the added declarations in reverse first-use order
    decl_text = "".join(f' xmlns:{p}="{_esc_attr(u)}"' if p else f' xmlns="{_esc_attr(u)}"' for p, u in reversed(extra))
    attr_text = "".join(f' {a.raw_name}="{_esc_attr(a.value)}"' for a in e.attributes)
    start = "<" + e.raw_name + attr_text + decl_text
    if not e.children and _selfclosing(e, text):
        return start + " />"
    return start + ">" + "".join(pieces) + "</" + e.raw_name + ">"


def _row(e: Node, text: str, scope: dict, pres: bool = False) -> tuple:
    """One row (Name, Namespace, Value, Attributes) for element e; scope: prefix -> URI at e's parent."""
    here = {**scope, **_decls(e)}
    pres = _space(e, pres)
    # C (D7): a CDATA node before any non-blank text node: Value is the first CDATA node's content, nothing else
    for c in e.children:
        if isinstance(c, CData):
            return (V.Text(e.name), V.Text(e.namespace), V.Text(c.value), _attributes_table(e))
        if isinstance(c, Text) and c.value.strip(_WS):
            break
    elems = [c for c in e.children if isinstance(c, Node)]
    has_text = any(isinstance(c, CData) or (isinstance(c, Text) and c.value.strip(_WS)) for c in e.children)
    if elems and not has_text:
        value = V.Table(DOC_COLS, tuple(_row(c, text, here, pres) for c in elems))
    elif elems:
        value = V.Text(_outer(e, text, here, {}, False, pres))
    elif has_text and any(isinstance(c, CData) for c in e.children) and any(
            isinstance(c, Text) and c.value.strip(_WS) for c in e.children):
        # text and CDATA together (no child elements): the inner XML keeps the CDATA wrapper (answer d04)
        value = V.Text(_outer(e, text, here, {}, False, pres))
    elif has_text and any(isinstance(c, CData) for c in e.children):
        value = V.Text("".join(c.value for c in e.children if isinstance(c, CData)))  # CDATA only: raw (D7)
    elif has_text:
        value = V.Text("".join(_esc_text(c.value) for c in e.children if isinstance(c, Text)))
    else:
        value = V.Table(DOC_COLS, ())
    return (V.Text(e.name), V.Text(e.namespace), value, _attributes_table(e))


def xml_document(contents: V.MValue, encoding: V.MValue = V.Null()) -> V.MValue:
    """Xml.Document: the one-row table of the root element (brief X3, rules D1-D8)."""
    text = decode_xml_input(contents, encoding)
    doc = parse_xml(text)
    roots = [c for c in doc.children if isinstance(c, Node)]
    return V.Table(DOC_COLS, (_row(roots[0], text, {}, False),))


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> V.MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


XML_DOCUMENT_GLOBALS: dict = {
    "Xml.Document": _native((("contents", False), ("encoding", True)), xml_document),
}
