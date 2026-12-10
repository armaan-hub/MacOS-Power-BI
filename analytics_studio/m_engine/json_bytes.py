"""FIX25: the text of a binary that Json.Document reads (byte-order marks, encodings, truncated bytes).

Power BI answers (measured 2026-12-10): a byte-order mark decides the decoding and wins over the encoding argument;
exactly one mark is removed. Without a mark the bytes are UTF-8 (.NET style) or the code page of the encoding
argument. The decoders are the xml_fns ones (the same Power BI rules), except that UTF-8 drops an incomplete sequence
at the very end of the input.
"""
from __future__ import annotations

import math
from typing import Optional

from . import values as V
from .xml_fns import (
    BOM_UTF32_BE,
    BOM_UTF32_LE,
    CODEPAGE_CODEC,
    REFUSED_CODEPAGES,
    SINGLE_BYTE_CODEPAGES,
    UNDECODABLE_CODEPAGES,
    _decode_single_byte,
    _decode_utf16,
    _decode_utf32,
    decode_utf8_net,
)

UTF8_BOM = b"\xef\xbb\xbf"
UTF16_BE_BOM = b"\xfe\xff"
UTF16_LE_BOM = b"\xff\xfe"
_MARKS = (BOM_UTF32_LE, BOM_UTF32_BE, UTF8_BOM, UTF16_BE_BOM, UTF16_LE_BOM)


def starts_with_mark(data: bytes) -> bool:
    """True when the bytes start with the bytes of any byte-order mark (FF FE is the UTF-16 LE and UTF-32 LE start)."""
    return any(data.startswith(mark) for mark in _MARKS)


def _unserialisable_detail() -> V.MValue:
    """A Detail whose field fails when it is read (Json.FromValue reads it: the probe shows "?")."""
    def fail() -> V.MValue:
        raise V.MError("DataFormat.Error", "The Detail value cannot be read.", fmt="The Detail value cannot be read.")
    return V.Record((("Value", V.Thunk(fail)),))


def encoding_code(encoding: Optional[V.MValue]) -> Optional[int]:
    """The code page of a Json.Document encoding argument, or None for null. Power BI's messages (measured):
    a text is a conversion error, a non-integer or an out-of-range number is the 32 bit range error (its Detail is
    the number), any other number that is not a code page is "The text encoding is invalid." (Detail: the number)."""
    if encoding is None or isinstance(encoding, V.Null):
        return None
    if isinstance(encoding, V.Text):
        # measured: the Detail of this conversion error cannot be serialised (the probe reads "?"); a function value is
        # that kind of Detail here
        message = f'We cannot convert the value "{encoding.value}" to type Number.'
        raise V.MError("Expression.Error", message, detail=_unserialisable_detail(), fmt=message)
    if isinstance(encoding, V.Logical):
        raise V.generic_error(f"We cannot convert the value {'true' if encoding.value else 'false'} to type Number.")
    if isinstance(encoding, V.List):
        raise V.generic_error("We cannot convert a value of type List to type Number.")
    if not isinstance(encoding, V.Number):
        raise V.generic_error("We cannot convert the value to type Number.")
    value = encoding.value
    if math.isnan(value) or math.isinf(value) or not value.is_integer() or value >= 2147483648 or value < -2147483648:
        message = "The number is out of range of a 32 bit integer value."
        raise V.MError("Expression.Error", message, detail=V.Number(value), fmt=message)
    code = int(value)
    if code == 65001 or code in CODEPAGE_CODEC or code in REFUSED_CODEPAGES or code in UNDECODABLE_CODEPAGES:
        return code
    message = "The text encoding is invalid."
    raise V.MError("Expression.Error", message, detail=V.Number(float(code)), fmt=message)


def decode_binary(data: bytes, encoding: Optional[V.MValue]) -> str:
    """The text of the bytes (code points). The encoding argument is validated first; a mark wins over it."""
    code = encoding_code(encoding)
    if data.startswith(BOM_UTF32_LE):
        return _decode_utf32(data[4:], big_endian=False)
    if data.startswith(BOM_UTF32_BE):
        return _decode_utf32(data[4:], big_endian=True)
    if data.startswith(UTF8_BOM):
        return decode_utf8_net(data[3:], drop_incomplete_tail=True)
    if data.startswith(UTF16_BE_BOM):
        return _decode_utf16(data[2:], big_endian=True, bom=True)
    if data.startswith(UTF16_LE_BOM):
        return _decode_utf16(data[2:], big_endian=False, bom=True)
    if code is None or code == 65001:
        return decode_utf8_net(data, drop_incomplete_tail=True)
    if code in REFUSED_CODEPAGES or code in UNDECODABLE_CODEPAGES:
        raise V.generic_error("The Json.Document encoding argument is not supported by this engine yet.")
    if code == 12000:
        return _decode_utf32(data, big_endian=False)
    if code == 12001:
        return _decode_utf32(data, big_endian=True)
    if code == 1200:
        return _decode_utf16(data, big_endian=False, bom=False)
    if code == 1201:
        return _decode_utf16(data, big_endian=True, bom=False)
    if code == 20127:
        return "".join(chr(b) if b < 0x80 else "?" for b in data)
    if code == 10000 or code in SINGLE_BYTE_CODEPAGES:
        return _decode_single_byte(data, code)
    return data.decode(CODEPAGE_CODEC[code], "xml_input_per_byte")
