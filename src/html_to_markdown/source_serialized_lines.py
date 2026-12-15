"""Lossless factored serialized source lines for versioned native input."""

from __future__ import annotations

import json
import re
from typing import Any

from .source_input_pool import pack as pack_input


def json_text_units(raw: str) -> list[str]:
    if len(raw) >= 4096:
        try:
            value = json.loads(raw)
        except ValueError:
            value = None
        if isinstance(value, (dict, list)):
            tokens = []
            start = 0
            quoted = escaped = False
            for index, char in enumerate(raw):
                if quoted:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        quoted = False
                elif char == '"':
                    quoted = True
                elif char in ",[]{}":
                    tokens.append(raw[start : index + 1])
                    start = index + 1
            if start < len(raw):
                tokens.append(raw[start:])
            if "".join(tokens) == raw:
                return tokens
    return raw.splitlines(keepends=True)


ESCAPED_LINE = re.compile(r"\\+[nr]")


def source_line_units(raw: str) -> list[str]:
    result = []
    for token in json_text_units(raw):
        start = 0
        for boundary in ESCAPED_LINE.finditer(token):
            result.append(token[start : boundary.end()])
            start = boundary.end()
        if start < len(token):
            result.append(token[start:])
    if "".join(result) != raw:
        raise ValueError("source line factoring changed original characters")
    return result


def pack(payload: dict[str, Any]) -> dict[str, Any]:
    return pack_input(payload, text_units=source_line_units)
