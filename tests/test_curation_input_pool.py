"""Complete input deduplication must preserve content, occurrences and hostile JSON keys."""

import copy

import pytest

from html_to_markdown.curation_input_pool import (
    ESCAPED,
    REFERENCE,
    VERSION,
    canonical,
    pack,
    restore,
)
from html_to_markdown.enrichment.analysis import sha


def payload():
    media = {"sha256": "a" * 64, "ocr": "source account placeholder and complete commands\n" * 60}
    return {
        "original": [media, media],
        "candidate": [media],
        "body": "full body " * 200,
        "duplicate_body": "full body " * 200,
        "empty": "",
        "zero": 0,
        "false": False,
    }


def test_complete_media_body_and_placement_round_trip_without_input_mutation():
    value = payload()
    before = copy.deepcopy(value)
    encoded = pack(value)
    assert restore(encoded) == before == value
    assert len(canonical(encoded)) < len(canonical(value))
    assert len(restore(encoded)["original"]) == 2


def test_restored_logical_occurrences_are_independently_mutable():
    restored = restore(pack(payload()))
    restored["original"][0]["ocr"] = "changed occurrence"
    assert restored["original"][1]["ocr"] != "changed occurrence"
    assert restored["candidate"][0]["ocr"] != "changed occurrence"


def test_native_shape_and_unicode_are_preserved():
    value = {
        "nested": {"code": "😀 é 漢字\n" * 150},
        "null": None,
        "integer": 2,
        "floating": 1.25,
        "array": [True, False, "", 0],
    }
    assert restore(pack(value)) == value


def test_hostile_literal_reference_and_escape_keys_are_not_interpreted():
    value = {
        REFERENCE: "literal, not a reference",
        ESCAPED: [["key", "literal"]],
        "nested": {REFERENCE: "x" * 600},
        "repeated": {REFERENCE: "x" * 600},
    }
    assert restore(pack(value)) == value


def test_distinct_and_coincident_facts_keep_separate_positions():
    value = {
        "facts": [{"address": str(n), "text": "shared complete source fact" * 40} for n in range(3)]
    }
    assert [v["address"] for v in restore(pack(value))["facts"]] == ["0", "1", "2"]


def test_missing_value_cannot_reconstruct():
    encoded = pack(payload())
    encoded["values"].pop(next(iter(encoded["values"])))
    with pytest.raises(ValueError, match="missing"):
        restore(encoded)


def test_changed_complete_value_is_rejected():
    encoded = pack(payload())
    key = next(iter(encoded["values"]))
    encoded["values"][key] = "changed and truncated"
    with pytest.raises(ValueError, match="referenced value changed"):
        restore(encoded)


def test_unused_value_cannot_smuggle_unreviewed_content():
    encoded = pack(payload())
    data = "unreferenced content"
    encoded["values"][sha(canonical(data))] = data
    with pytest.raises(ValueError, match="unreferenced"):
        restore(encoded)


def test_changed_root_guard_cannot_rebind_content():
    encoded = pack(payload())
    encoded["logical_payload_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="logical payload changed"):
        restore(encoded)


def test_cyclic_registry_is_rejected():
    key = "a" * 64
    encoded = {
        "representation": VERSION,
        "logical_payload_sha256": "b" * 64,
        "payload": {REFERENCE: key},
        "values": {key: {REFERENCE: key}},
    }
    with pytest.raises(ValueError, match="cyclic"):
        restore(encoded)


def test_unknown_version_or_extra_envelope_data_is_rejected():
    encoded = pack(payload())
    encoded["representation"] = "unknown"
    with pytest.raises(ValueError, match="unsupported"):
        restore(encoded)
    encoded = pack(payload())
    encoded["extra"] = "outside input"
    with pytest.raises(ValueError, match="unsupported"):
        restore(encoded)


def test_duplicate_escaped_object_keys_cannot_hide_original_data():
    encoded = {
        "representation": VERSION,
        "logical_payload_sha256": "a" * 64,
        "payload": {ESCAPED: [["key", 1], ["key", 2]]},
        "values": {},
    }
    with pytest.raises(ValueError, match="duplicate"):
        restore(encoded)


def test_nonfinite_json_is_rejected():
    with pytest.raises(ValueError):
        pack({"number": float("nan")})
