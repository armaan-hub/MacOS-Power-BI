"""Xml.Tables(contents, optional options, optional encoding): the table shape of an XML document (brief X2).

Input: decode_xml_input and parse_xml of xml_fns.py. The parsed Node tree is turned into _El objects (a port of
the executable reference model of Team-Thinker TASK 85, model2_h.py, onto the real tree), then built into
V.Table values. Rules T0-T12 of the brief; the Power BI answers are the authority (tests/pq_xml_tables_answers.json).

Shape rules in one place:
- A child whose namespace differs from its container's goes into a pseudo-element named by the namespace URI
  (one per URI). Namespaced attributes become Attribute:<local> columns of the pseudo-element for their URI.
- A container cell is Element:Text (no element children, and attribute-free self-closing or non-blank text),
  then one column per child-name group, then one Attribute:<local> per plain attribute.
- A group of one simple leaf is a text cell; any other group is a nested table of instances.
- The root is a one-row table when it has a plain attribute, a single simple-leaf child, or is text-only;
  otherwise a navigation table Name:text, Table:table with one row per child-name group.
- Options: a record or null (its content is ignored); anything else is a conversion error.
Known limit: a zero-column table (no cells) has one row per instance; Power BI's row count there is not
stable, so it is not tested (brief T12).
"""
from __future__ import annotations

from typing import List

from . import values as V
from .xml_fns import CData, Node, Text, decode_xml_input, parse_xml

ELEMENT_TEXT = "Element:Text"
_WS = " \t\r\n"
_NAMESPACE_PSEUDO_NAME = "Namespace:"  # pseudo-element for a child without a namespace inside a namespaced container


class _El:
    """An element, or a pseudo-element (pseudo=True) named by a namespace URI."""

    __slots__ = ("name", "ns", "attrs", "decl", "selfclosing", "children", "text", "pseudo")

    def __init__(self, name: str, ns: str, attrs: list, decl: bool, selfclosing: bool, children: list,
                 text: str, pseudo: bool = False):
        self.name = name
        self.ns = ns
        self.attrs = attrs  # [(local, namespace, value)], xmlns declarations excluded
        self.decl = decl  # any xmlns or xmlns:prefix declaration on the start tag
        self.selfclosing = selfclosing
        self.children = children  # element children (or pseudo-element children)
        self.text = text  # direct text and CDATA, comments and processing instructions left out
        self.pseudo = pseudo

    def has_text(self) -> bool:
        return self.text.strip(_WS) != ""

    def plain_attrs(self) -> list:
        return [a for a in self.attrs if a[1] == ""]


class _Tbl:
    """Internal table: rows hold str (text), None (null), or _Tbl (nested table)."""

    __slots__ = ("cols", "rows")

    def __init__(self, cols: list, rows: list):
        self.cols = cols
        self.rows = rows


def _is_self_closing(text: str, start: int) -> bool:
    """True when the start tag at character index start ends with '/>'. Attribute values may hold '>' and '/'."""
    i = start + 1
    quote = ""
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ">":
            return text[i - 1] == "/"
        i += 1
    return False


def _from_node(node: Node, text: str) -> _El:
    children: list = []
    body: list = []
    for child in node.children:
        if isinstance(child, Node):
            children.append(_from_node(child, text))
        elif isinstance(child, (Text, CData)):
            body.append(child.value)
    attrs = [(a.local, a.namespace, a.value) for a in node.attributes if not a.xmlns]
    decl = any(a.xmlns for a in node.attributes)
    selfclosing = not node.children and _is_self_closing(text, node.index)
    return _El(node.name, node.namespace, attrs, decl, selfclosing, children, "".join(body))


def _simple_leaf(e: _El) -> bool:
    return not e.attrs and (not e.selfclosing or not e.decl) and not e.children and (e.selfclosing or e.has_text())


def _is_empty_pair(e: _El) -> bool:
    return not e.attrs and not e.children and not e.selfclosing and not e.has_text()


def _split_ns(e: _El) -> List[_El]:
    """Children and namespaced attributes of e as table items: real children in document order, pseudo-elements
    in order of first appearance among the children, then the pseudo-elements made only from attributes."""
    items: List[_El] = []
    pseudo = {}
    for c in e.children:
        if c.ns == e.ns:
            items.append(c)
            continue
        p = pseudo.get(c.ns)
        if p is None:
            p = _El(c.ns or _NAMESPACE_PSEUDO_NAME, c.ns, [], False, False, [], "", pseudo=True)
            pseudo[c.ns] = p
            items.append(p)
        p.children.append(c)
    for local, ns, value in e.attrs:
        if ns == "":
            continue
        p = pseudo.get(ns)
        if p is None:
            p = _El(ns, ns, [], False, False, [], "", pseudo=True)
            pseudo[ns] = p
            items.append(p)
        p.attrs.append((local, "", value))
    return items


def _groups(items: List[_El]) -> dict:
    grouped: dict = {}
    for item in items:
        grouped.setdefault(item.name, []).append(item)
    return grouped


def _eff(child: _El, container: _El) -> _El:
    """A self-closing attribute-free child of a container with attributes, declarations or pseudo-ness behaves as
    an empty pair <c></c> (no Element:Text cell)."""
    if (container.attrs or container.decl or container.pseudo) and child.selfclosing and not child.attrs \
            and not child.decl and not child.children:
        return _El(child.name, child.ns, [], False, False, [], "")
    return child


def _cells(e: _El) -> list:
    out: list = []
    items = _split_ns(e)
    if not e.children and ((e.selfclosing and not e.attrs) or e.has_text()):
        out.append((ELEMENT_TEXT, e.text if e.has_text() else ""))
    for name, group in _groups(items).items():
        out.append((name, _group_cell([_eff(c, e) for c in group])))
    for local, ns, value in e.attrs:
        if ns == "":
            out.append(("Attribute:" + local, value))
    return out


def _group_cell(group: List[_El]):
    if len(group) == 1 and _simple_leaf(group[0]):
        return group[0].text if group[0].has_text() else ""
    return _instances(group)


def _instances(els: List[_El]) -> _Tbl:
    cols: list = []
    dicts: list = []
    for e in els:
        cells = _cells(e)
        dicts.append(dict(cells))
        for name, _ in cells:
            if name not in cols:
                cols.append(name)
    any_self = any(x.selfclosing and not x.attrs and not x.children for x in els)
    rows: list = []
    for e, d in zip(els, dicts):
        row = []
        for name in cols:
            if name in d:
                row.append(d[name])
            elif name == ELEMENT_TEXT and _is_empty_pair(e) and any_self:
                row.append("")
            else:
                row.append(None)
        rows.append(row)
    kinds = []
    for j, name in enumerate(cols):
        values = [r[j] for r in rows if r[j] is not None]
        is_table = [isinstance(v, _Tbl) for v in values]
        if not any(is_table):
            kind = "text"
        elif all(is_table):
            kind = "table"
        else:
            kind = "any"
            for r in rows:
                if isinstance(r[j], str):
                    r[j] = _Tbl([(ELEMENT_TEXT, "text")], [[r[j]]])
        kinds.append((name, kind))
    return _Tbl(kinds, rows)


def _root(e: _El) -> _Tbl:
    items = _split_ns(e)
    grouped = _groups(items)
    single_leaf = any(len(group) == 1 and _simple_leaf(_eff(group[0], e)) for group in grouped.values())
    if e.plain_attrs() or single_leaf or (not items and e.has_text()):
        return _instances([e])
    rows: list = []
    for name, group in grouped.items():
        group = [_eff(c, e) for c in group]
        rows.append([name, _root(group[0]) if len(group) == 1 else _instances(group)])
    return _Tbl([("Name", "text"), ("Table", "table")], rows)


def _value(item) -> V.MValue:
    if item is None:
        return V.Null()
    if isinstance(item, str):
        return V.Text(item)
    return V.Table(tuple(item.cols), tuple(tuple(_value(cell) for cell in row) for row in item.rows))


def xml_tables(contents: V.MValue, options: V.MValue = V.Null(), encoding: V.MValue = V.Null()) -> V.MValue:
    """Xml.Tables. The options content is ignored; only its type is checked (a record or null)."""
    if not isinstance(contents, (V.Text, V.Binary)):
        decode_xml_input(contents, encoding)  # raises the contents type error
    if not isinstance(options, (V.Null, V.Record)):
        raise V.convert_error(options, V.TypeValue("record"))
    text = decode_xml_input(contents, encoding)
    doc = parse_xml(text)
    roots = [c for c in doc.children if isinstance(c, Node)]
    return _value(_root(_from_node(roots[0], text)))


def _native(params: tuple, fn):
    specs = tuple(V.ParamSpec(name, None, optional) for name, optional in params)

    def invoke(bound: list) -> V.MValue:
        return fn(*[V.force(item) for item in bound])

    return V.Function(specs, invoke)


XML_TABLES_GLOBALS: dict = {
    "Xml.Tables": _native((("contents", False), ("options", True), ("encoding", True)), xml_tables),
}
