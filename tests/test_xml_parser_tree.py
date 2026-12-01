"""parse_xml tree shape: namespaces, defaults, entities, CDATA, comments, PIs, positions, line endings, limits."""
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.xml_fns import CData, Node, PI, Text, parse_xml


def _root(doc):
    elements = [c for c in doc.children if isinstance(c, Node)]
    assert len(elements) == 1
    return elements[0]


def _error(text):
    try:
        parse_xml(text)
    except MError as err:
        return f"{err.reason}: {err.message}"
    raise AssertionError("no error")


def test_default_and_prefixed_namespaces():
    doc = parse_xml('<r xmlns="urn:d" xmlns:p="urn:p"><p:a p:k="1" j="2"/><b/></r>')
    root = _root(doc)
    assert (root.name, root.namespace, root.prefix) == ("r", "urn:d", "")
    a, b = root.children
    assert (a.name, a.namespace, a.prefix) == ("a", "urn:p", "p")
    assert (b.name, b.namespace) == ("b", "urn:d")
    flags = [(x.local, x.namespace, x.value, x.xmlns) for x in root.attributes]
    assert flags == [("xmlns", "http://www.w3.org/2000/xmlns/", "urn:d", True),
                     ("p", "http://www.w3.org/2000/xmlns/", "urn:p", True)]
    assert [(x.local, x.namespace, x.value, x.raw_name) for x in a.attributes] == [
        ("k", "urn:p", "1", "p:k"), ("j", "", "2", "j")]


def test_attlist_default_is_a_real_attribute():
    root = _root(parse_xml('<!DOCTYPE r [<!ATTLIST r k CDATA "dflt">]><r/>'))
    assert [(x.local, x.value, x.defaulted) for x in root.attributes] == [("k", "dflt", True)]


def test_internal_entity_to_text():
    root = _root(parse_xml('<!DOCTYPE r [<!ENTITY e "x&amp;y">]><r>a&e;b</r>'))
    assert [c.value for c in root.children if isinstance(c, Text)] == ["ax&yb"]


def test_internal_entity_to_markup_becomes_an_element():
    root = _root(parse_xml('<!DOCTYPE r [<!ENTITY m "<b>z</b>">]><r>a&m;c</r>'))
    kinds = [type(c).__name__ for c in root.children]
    assert kinds == ["Text", "Node", "Text"]
    assert root.children[1].name == "b"
    assert [c.value for c in root.children[1].children] == ["z"]
    assert root.children[2].value == "c"


def test_cdata_is_flagged_and_separate_from_text():
    root = _root(parse_xml("<r><![CDATA[x<y]]>z</r>"))
    assert [(type(c).__name__, c.value) for c in root.children] == [("CData", "x<y"), ("Text", "z")]
    assert isinstance(root.children[0], CData)


def test_comments_and_pis_kept_in_order():
    doc = parse_xml("<!--c1--><?pi d?><r><!--c2--><?p2 x?>t</r><!--c3-->")
    assert [type(c).__name__ for c in doc.children] == ["Comment", "PI", "Node", "Comment"]
    assert doc.children[0].value == "c1"
    assert isinstance(doc.children[1], PI) and doc.children[1].target == "pi" and doc.children[1].value == "d"
    root = _root(doc)
    assert [type(c).__name__ for c in root.children] == ["Comment", "PI", "Text"]
    assert root.children[1].target == "p2" and root.children[2].value == "t"


def test_line_and_position_of_nodes():
    root = _root(parse_xml("<r>\n  <a/>\n</r>"))
    assert (root.line, root.position) == (1, 1)
    a = root.children[1]
    assert (a.line, a.position) == (2, 3)


def test_position_counts_utf16_units_for_astral_characters():
    root = _root(parse_xml("<r>\U0001F600<a/></r>"))
    a = root.children[1]
    # "<r>" is 3 units, the astral character is 2 units, so '<' of <a is unit 6 (1-based)
    assert (a.line, a.position) == (1, 6)


def test_crlf_lone_cr_and_char_references():
    root = _root(parse_xml("<r>\r\na\rb&#13;&#10;</r>"))
    assert root.children[0].value == "\na\nb\r\n"


def test_attribute_whitespace_is_normalised_to_spaces():
    root = _root(parse_xml('<r a="x\ty\nz\r\nw"/>'))
    assert root.attributes[0].value == "x y z w"


def test_no_break_space_is_not_whitespace():
    root = _root(parse_xml("<r> </r>"))
    assert root.children[0].value == " "


def test_astral_character_in_text():
    root = _root(parse_xml("<r>\U0001F600</r>"))
    assert root.children[0].value == "\U0001F600"


def test_bom_character_at_start_is_data_at_root_level():
    assert _error("﻿<r/>") == ("DataFormat.Error: Xml processing failed. Either the input is invalid or it "
                                    "isn't supported. (Internal error: Data at the root level is invalid. "
                                    "Line 1, position 1.)")


def test_thousand_level_nesting_without_recursion_error():
    depth = 1000
    root = _root(parse_xml("<a>" * depth + "x" + "</a>" * depth))
    level = 1
    node = root
    while node.children and isinstance(node.children[0], Node):
        node = node.children[0]
        level += 1
    assert level == depth
    assert node.children[0].value == "x"


def test_hundred_kilobyte_text_node():
    root = _root(parse_xml("<r>" + "x" * 100000 + "</r>"))
    assert len(root.children) == 1 and len(root.children[0].value) == 100000


def test_five_thousand_sibling_elements():
    root = _root(parse_xml("<r>" + "<a/>" * 5000 + "</r>"))
    assert len(root.children) == 5000
    assert all(isinstance(c, Node) and c.name == "a" for c in root.children)


def test_text_cdata_comment_and_pi_have_line_and_position():
    doc = parse_xml("<!--c--><?pi d?>\n<r>a<![CDATA[x]]><!--k--><?p q?>b</r>")
    comment, pi = doc.children[0], doc.children[1]
    assert (comment.line, comment.position) == (1, 1)
    assert (pi.line, pi.position) == (1, 9)
    root = _root(doc)
    text_a, cdata, k, p2, text_b = root.children
    assert (root.line, root.position) == (2, 1)
    assert (text_a.line, text_a.position) == (2, 4)
    assert (cdata.line, cdata.position) == (2, 5)
    assert (k.line, k.position) == (2, 18)
    assert (p2.line, p2.position) == (2, 26)
    assert (text_b.line, text_b.position) == (2, 33)


def test_element_carries_position_of_lt_and_name_position_one_past():
    root = _root(parse_xml("<r>\n  <a/>\n</r>"))
    a = root.children[1]
    assert (a.position, a.name_position) == (3, 4)
    assert (a.line, a.name_position) == (2, 4)


def test_multibyte_characters_are_counted_in_characters_not_bytes():
    # "é" and "€" are 2 and 3 UTF-8 bytes, one UTF-16 unit each: the '<' of <a is character 5 (1-based position 6)
    root = _root(parse_xml("<r>é€<a/></r>"))
    a = root.children[1]
    assert (a.line, a.position) == (1, 6)


def test_line_and_position_are_computed_only_when_read():
    doc = parse_xml("<r>\n<a/></r>")
    root = _root(doc)
    assert root.loc._starts is None  # the locator is built on the first position request
    assert root.position == 1
    assert root.loc._starts is not None
