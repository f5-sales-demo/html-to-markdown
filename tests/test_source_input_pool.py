"""Lossless source structure and text coverage, including hostile representation keys."""

import copy
import json

import pytest

from html_to_markdown.source_input_pool import pack, restore


def ordered(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@pytest.mark.parametrize(
    "value",
    [
        {"$object": {"$text": [1, False, None]}, "representation": "literal", "nodes": []},
        {"unicode": "Zażółć 東京\r\n" * 120, "mixed": "α\u2028β\rγ\n" * 100},
        {"distinct": "".join(chr(0x400 + i % 1000) for i in range(20000))},
        {"values": [None, True, False, 0, -4, 1.25, "", [], {}, ["nested"]]},
        {str(i): {"b": i, "a": "ordered"} for i in range(200)},
        {"lines": "same complete line\n" * 500, "other": "same complete line\n" * 20},
    ],
)
def test_complete_order_types_and_occurrences(value):
    encoded = pack(value)
    assert ordered(restore(encoded)) == ordered(value)
    assert encoded == pack(value)
    assert max((len(ordered(node)) for node in encoded["pages"]), default=0) < 20000


def test_mutation_and_missing_or_duplicate_or_unused_units_reject():
    encoded = pack({"body": "x" * 20000, "order": [1, 2, 1]})
    for mutate in [
        lambda p: p["texts"].pop(),
        lambda p: p["texts"].append(p["texts"][0]),
        lambda p: p.update(root=[1, []]),
        lambda p: p["texts"].__setitem__(0, "changed"),
        lambda p: p.update(version="unknown"),
    ]:
        changed = copy.deepcopy(encoded)
        mutate(changed)
        with pytest.raises((ValueError, IndexError)):
            restore(changed)


def test_cycle_and_bool_reference_reject():
    for pages in [[[[3, [0]]]], [[[3, [True]]]]]:
        with pytest.raises(ValueError):
            restore(
                {
                    "version": "complete-source-input/1",
                    "root": [3, [0]],
                    "shapes": [],
                    "texts": [],
                    "pages": pages,
                    "logical_payload_sha256": "0" * 64,
                }
            )


def test_non_json_types_and_nonfinite_reject():
    for value in [{"a": float("nan")}, {1: "key"}, {"a": (1, 2)}, {"a": float("inf")}]:
        with pytest.raises((ValueError, TypeError)):
            pack(value)


def test_repeated_structures_share_without_losing_occurrence_order():
    item = {"field": "body", "text": "full line " * 200}
    original = {"items": [item, item, {"different": 3}, item]}
    encoded = pack(original)
    assert len(ordered(encoded)) < len(ordered(original))
    restored = restore(encoded)
    restored["items"][0]["field"] = "changed"
    assert restored["items"][1]["field"] == "body"
