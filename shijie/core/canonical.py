"""RFC 8785 JSON Canonicalization Scheme helpers.

The implementation accepts only the JSON data model.  In particular, non-finite
numbers, integers outside the interoperable IEEE-754 integer range, lone UTF-16
surrogates, non-string mapping keys, and cyclic containers are rejected.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

MAX_SAFE_INTEGER = (1 << 53) - 1


class CanonicalizationError(ValueError):
    """Raised when a value is outside the RFC 8785 / I-JSON data model."""


def _validate_string(value: str) -> None:
    for char in value:
        codepoint = ord(char)
        if 0xD800 <= codepoint <= 0xDFFF:
            raise CanonicalizationError("lone UTF-16 surrogate is not valid I-JSON")


def _quote(value: str) -> str:
    _validate_string(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _utf16_sort_key(value: str) -> bytes:
    _validate_string(value)
    return value.encode("utf-16-be")


def _serialize_float(value: float) -> str:
    if not math.isfinite(value):
        raise CanonicalizationError("non-finite numbers are not valid JSON")
    if value == 0:
        return "0"

    negative = value < 0
    rendered = repr(abs(value)).lower()
    if "e" in rendered:
        mantissa, exponent_text = rendered.split("e", 1)
        exponent = int(exponent_text)
    else:
        mantissa = rendered
        exponent = 0

    if "." in mantissa:
        whole, fraction = mantissa.split(".", 1)
        digits = whole + fraction
        decimal_position = len(whole) + exponent
    else:
        digits = mantissa
        decimal_position = len(digits) + exponent

    leading_zeroes = len(digits) - len(digits.lstrip("0"))
    digits = digits.lstrip("0") or "0"
    decimal_position -= leading_zeroes
    digits = digits.rstrip("0") or "0"
    digit_count = len(digits)

    if digit_count <= decimal_position <= 21:
        output = digits + ("0" * (decimal_position - digit_count))
    elif 0 < decimal_position <= 21:
        output = digits[:decimal_position] + "." + digits[decimal_position:]
    elif -6 < decimal_position <= 0:
        output = "0." + ("0" * -decimal_position) + digits
    else:
        scientific_exponent = decimal_position - 1
        output = digits[0]
        if digit_count > 1:
            output += "." + digits[1:]
        output += "e"
        if scientific_exponent >= 0:
            output += "+"
        output += str(scientific_exponent)

    return ("-" if negative else "") + output


def canonicalize(value: Any) -> str:
    """Return the RFC 8785 canonical JSON text for *value*."""

    active: set[int] = set()

    def encode(item: Any) -> str:
        if item is None:
            return "null"
        if item is True:
            return "true"
        if item is False:
            return "false"
        if isinstance(item, int):
            if abs(item) > MAX_SAFE_INTEGER:
                raise CanonicalizationError(
                    "integer is outside the interoperable IEEE-754 range"
                )
            return str(item)
        if isinstance(item, float):
            return _serialize_float(item)
        if isinstance(item, str):
            return _quote(item)

        if isinstance(item, Mapping):
            identity = id(item)
            if identity in active:
                raise CanonicalizationError("cyclic objects are not valid JSON")
            active.add(identity)
            try:
                entries: list[tuple[str, Any]] = []
                for key, child in item.items():
                    if not isinstance(key, str):
                        raise CanonicalizationError("JSON object keys must be strings")
                    entries.append((key, child))
                entries.sort(key=lambda entry: _utf16_sort_key(entry[0]))
                return "{" + ",".join(
                    f"{_quote(key)}:{encode(child)}" for key, child in entries
                ) + "}"
            finally:
                active.remove(identity)

        if isinstance(item, Sequence) and not isinstance(
            item, (str, bytes, bytearray, memoryview)
        ):
            identity = id(item)
            if identity in active:
                raise CanonicalizationError("cyclic arrays are not valid JSON")
            active.add(identity)
            try:
                return "[" + ",".join(encode(child) for child in item) + "]"
            finally:
                active.remove(identity)

        raise CanonicalizationError(
            f"unsupported JSON value type: {type(item).__name__}"
        )

    return encode(value)


def canonicalize_bytes(value: Any) -> bytes:
    """Return UTF-8 encoded RFC 8785 canonical JSON."""

    return canonicalize(value).encode("utf-8")

