"""Lossless complete JSON values with every repeated occurrence retained by reference."""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from typing import Any

from .enrichment.analysis import sha

VERSION = "complete-curation-input/1"
REFERENCE = "$complete_value"
ESCAPED = "$complete_object"
MINIMUM_BYTES = 512


def canonical(value: Any) -> bytes:
    """Use one strict deterministic representation for all logical value guards."""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def pack(payload: dict[str, Any]) -> dict[str, Any]:
    """Intern repeated complete values; keep distinct values and every original placement."""
    original = canonical(payload)
    counts: Counter[str] = Counter()
    values: dict[str, Any] = {}

    def census(value: Any) -> None:
        data = canonical(value)
        if len(data) >= MINIMUM_BYTES:
            digest = sha(data)
            if digest in values and canonical(values[digest]) != data:
                raise ValueError("complete input value digest collision")
            counts[digest] += 1
            values[digest] = value
        if isinstance(value, dict):
            if any(not isinstance(key, str) for key in value):
                raise ValueError("complete input object keys must be strings")
            for child in value.values():
                census(child)
        elif isinstance(value, list):
            for child in value:
                census(child)

    census(payload)
    selected = {digest for digest, count in counts.items() if count > 1}

    def encode(value: Any, *, select: bool = True) -> Any:
        data = canonical(value)
        digest = sha(data)
        if select and digest in selected:
            return {REFERENCE: digest}
        if isinstance(value, dict):
            if REFERENCE in value or ESCAPED in value:
                return {ESCAPED: [[key, encode(child)] for key, child in sorted(value.items())]}
            return {key: encode(child) for key, child in value.items()}
        if isinstance(value, list):
            return [encode(child) for child in value]
        return value

    encoded = {
        "representation": VERSION,
        "logical_payload_sha256": sha(original),
        "payload": encode(payload),
        "values": {digest: encode(values[digest], select=False) for digest in sorted(selected)},
    }
    if canonical(restore(encoded)) != original:
        raise ValueError("complete input restoration changed original content")
    return encoded


def restore(encoded: dict[str, Any]) -> dict[str, Any]:
    """Verify every referenced value, original placement, root guard and registry custody."""
    if set(encoded) != {"representation", "logical_payload_sha256", "payload", "values"} or (
        encoded["representation"] != VERSION
    ):
        raise ValueError("unsupported complete input representation")
    pool = encoded["values"]
    if not isinstance(pool, dict) or any(
        not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) for key in pool
    ):
        raise ValueError("invalid complete input value registry")
    resolved: dict[str, Any] = {}
    active: set[str] = set()
    used: set[str] = set()

    def decode(value: Any) -> Any:
        if isinstance(value, dict):
            if REFERENCE in value:
                if set(value) != {REFERENCE} or not isinstance(value[REFERENCE], str):
                    raise ValueError("invalid complete input reference")
                digest = value[REFERENCE]
                if digest not in pool or digest in active:
                    raise ValueError("missing or cyclic complete input reference")
                used.add(digest)
                if digest not in resolved:
                    active.add(digest)
                    restored = decode(pool[digest])
                    active.remove(digest)
                    if sha(canonical(restored)) != digest:
                        raise ValueError("complete input referenced value changed")
                    resolved[digest] = restored
                return copy.deepcopy(resolved[digest])
            if ESCAPED in value:
                pairs = value[ESCAPED]
                if set(value) != {ESCAPED} or not isinstance(pairs, list):
                    raise ValueError("invalid escaped complete input object")
                result = {}
                for pair in pairs:
                    if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                        raise ValueError("invalid escaped complete input object member")
                    if pair[0] in result:
                        raise ValueError("duplicate escaped complete input object member")
                    result[pair[0]] = decode(pair[1])
                return result
            return {key: decode(child) for key, child in value.items()}
        if isinstance(value, list):
            return [decode(child) for child in value]
        return value

    payload = decode(encoded["payload"])
    if used != set(pool):
        raise ValueError("unreferenced complete input registry value")
    if (
        not isinstance(payload, dict)
        or sha(canonical(payload)) != encoded["logical_payload_sha256"]
    ):
        raise ValueError("complete input logical payload changed")
    return payload
