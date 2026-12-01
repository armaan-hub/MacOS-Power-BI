"""Accept and reject rules, the exact Power BI error texts, the .NET UTF-8 rule and the entity limit (brief X1b).

Each expected text is copied from a Power BI answer (tests/pq_xml_input_answers.json has the full rows). These tests
name the mutants they catch: UTF-8 one U+FFFD per byte, one U+FFFD per error, &apos; not predefined, entity limit
removed, DTD comment apostrophe, xml:space check removed, second DOCTYPE allowed, '<' after the root, code page 38598
accepted, undefined single-byte mapped to U+FFFD, UTF-32 BOM ignored.
"""
import pytest

from analytics_studio.m_engine import values as V
from analytics_studio.m_engine.values import MError
from analytics_studio.m_engine.xml_fns import ENTITY_LIMIT, Node, Text, decode_xml_input, parse_xml

PREFIX = "DataFormat.Error: Xml processing failed. Either the input is invalid or it isn't supported. (Internal error: "


def _error(text):
    try:
        parse_xml(text)
    except MError as err:
        return f"{err.reason}: {err.message}"
    raise AssertionError("accepted, but Power BI rejects it")


def _accepts(text):
    parse_xml(text)
    return True


# --- accept / reject -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, message", [
    ("<r/><", PREFIX + "Data at the root level is invalid. Line 1, position 5.)"),
    ("<r/><!", PREFIX + "Data at the root level is invalid. Line 1, position 5.)"),
    ("<!DOCTYPE r><r/><!DOCTYPE r>", PREFIX + "Cannot have multiple DTDs. Line 1, position 17.)"),
    ("<r><!DOCTYPE r></r>", PREFIX + "Unexpected DTD declaration. Line 1, position 6.)"),
    ("<:a/>", PREFIX + "Name cannot begin with the ':' character, hexadecimal value 0x3A. Line 1, position 2.)"),
    ('<r xmlns:a="u"><a:/></r>', PREFIX + "Name cannot begin with the '/' character, hexadecimal value 0x2F. "
                                          "Line 1, position 19.)"),
    ('<r xmlns:a="u" a:b:c="1"/>', PREFIX + "The ':' character, hexadecimal value 0x3A, cannot be included in a "
                                            "name. Line 1, position 19.)"),
    ('<r xml:space="bogus"/>', PREFIX + "'bogus' is an invalid xml:space value. Line 1, position 4.)"),
    ('<!DOCTYPE r [<!ENTITY a "&a;">]><r>&a;</r>', PREFIX + "General entity 'a' references itself. "
                                                           "Line 1, position 29.)"),
    ('<!DOCTYPE r [<!ENTITY a "&zz;">]><r>&a;</r>', PREFIX + "Reference to undeclared entity 'zz'. "
                                                           "Line 1, position 27.)"),
    ("<!DOCTYPE r [<!-- <!ENTITY e \"v\"> -->]><r>&e;</r>", PREFIX + "Reference to undeclared entity 'e'. "
                                                              "Line 1, position 44.)"),
])
def test_power_bi_rejects_with_its_text(text, message):
    assert _error(text) == message


def test_dtd_comment_with_apostrophe_is_not_a_quote():
    assert _accepts('<!DOCTYPE r [<!-- it\'s --><!ENTITY e "v">]><r>&e;</r>')
    root = [c for c in parse_xml('<!DOCTYPE r [<!-- it\'s --><!ENTITY e "v">]><r>&e;</r>').children
            if isinstance(c, Node)][0]
    assert [c.value for c in root.children if isinstance(c, Text)] == ["v"]


def test_apos_is_predefined():
    root = [c for c in parse_xml("<r>&apos;&quot;</r>").children if isinstance(c, Node)][0]
    assert [c.value for c in root.children if isinstance(c, Text)] == ["'\""]


def test_xml_space_default_and_preserve_are_accepted():
    assert _accepts('<r xml:space="default"/>')
    assert _accepts('<r xml:space="preserve"/>')


def test_entity_expansion_of_1024_characters_is_accepted_and_1500_is_refused():
    assert ENTITY_LIMIT == 1024
    ok = '<!DOCTYPE r [<!ENTITY e "' + "x" * 1024 + '">]><r>&e;</r>'
    assert _accepts(ok)
    over = '<!DOCTYPE r [<!ENTITY e "' + "x" * 1500 + '">]><r>&e;</r>'
    assert _error(over) == PREFIX + "The input document has exceeded a limit set by MaxCharactersFromEntities.)"


def test_two_references_of_501_are_accepted_and_of_600_refused():
    body = '<!DOCTYPE r [<!ENTITY e "' + "x" * 501 + '">]><r><a>&e;</a><b>&e;</b></r>'
    assert _accepts(body)
    body = '<!DOCTYPE r [<!ENTITY e "' + "x" * 600 + '">]><r><a>&e;</a><b>&e;</b></r>'
    assert _error(body) == PREFIX + "The input document has exceeded a limit set by MaxCharactersFromEntities.)"


def test_nested_expansion_counts_at_every_level():
    # e2 gives 1,000 characters, but each nested reference is an expansion event too: 3,000 in total
    laughs = ('<!DOCTYPE r [<!ENTITY e0 "xxxxxxxxxx"><!ENTITY e1 "' + "&e0;" * 10 + '"><!ENTITY e2 "' + "&e1;" * 10
              + '">]><r><a>&e2;</a></r>')
    assert _error(laughs) == PREFIX + "The input document has exceeded a limit set by MaxCharactersFromEntities.)"


def test_small_entity_is_accepted():
    assert _accepts('<!DOCTYPE r [<!ENTITY e "' + "x" * 10 + '">]><r><a>&e;</a></r>')


# --- UTF-8 (.NET rule, measured) ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("data, expected", [
    (b"<r><a>\xe2\x82</a></r>", "\ufffd"),          # truncated 3-byte run: one U+FFFD for the valid prefix
    (b"<r><a>\xf0\x9f\x98</a></r>", "\ufffd"),      # truncated 4-byte run: one U+FFFD
    (b"<r><a>\xe2\x82\xac</a></r>", "\u20ac"),      # valid euro sign
    (b"<r><a>\xc3\x28</a></r>", "\ufffd("),         # bad continuation: lead and second byte are one U+FFFD
    (b"<r><a>\x80</a></r>", "\ufffd"),              # lone continuation byte
    (b"<r><a>\xed\xa0\x80</a></r>", "\ufffd\ufffd"),  # ED A0 is one U+FFFD (second byte out of range), 80 another
])
def test_utf8_invalid_sequences_follow_the_dotnet_rule(data, expected):
    text = decode_xml_input(V.Binary(data))
    root = [c for c in parse_xml(text).children if isinstance(c, Node)][0]
    a = [c for c in root.children if isinstance(c, Node) and c.name == "a"][0]
    assert "".join(c.value for c in a.children if isinstance(c, Text)) == expected


# --- code pages ------------------------------------------------------------------------------------------------------

def test_undefined_single_byte_keeps_its_value_as_a_c1_control():
    text = decode_xml_input(V.Binary(b"\x81"), V.Number(1252.0))
    assert text == "\u0081"


def test_code_page_38598_is_refused_by_name():
    with pytest.raises(MError) as info:
        decode_xml_input(V.Binary(b"<r/>"), V.Number(38598.0))
    assert info.value.message == "The text encoding 38598 is not supported by this engine yet."


def test_utf32_bom_is_honoured():
    data = b"\xff\xfe\x00\x00" + "<r/>".encode("utf-32-le")
    assert decode_xml_input(V.Binary(data)) == "<r/>"


def test_utf16_bom_with_one_byte_is_root_missing():
    text = decode_xml_input(V.Binary(b"\xff\xfeA"))
    assert text == ""
    assert _error(text) == PREFIX + "Root element is missing.)"
