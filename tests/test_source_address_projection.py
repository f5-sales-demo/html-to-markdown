"""Exact address guards and structural source text survive native input compaction."""

from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from test_source_input_projection import Client, logical_request

from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.contracts import EDITOR_MODEL
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_boundary_review import (
    execute_source_request,
    parse_source_response,
    source_logical_request,
)
from html_to_markdown.source_input_projection import project_source_request, restore_source_payload
from html_to_markdown.source_review import PrivacyDecision, addressed_spans


def address_module():
    return importlib.import_module("html_to_markdown.source_address_projection")


def oversized_request() -> dict[str, Any]:
    body = logical_request()
    payload = json.loads(body["input"][0]["content"][0]["text"])
    text = "Run curl --retry 3 within 30 seconds; keep 64 MB and Unicode Ω.\n" * 140
    payload["fields"]["body"] = text
    payload["body"] = text
    payload["source_article_html"] = "<article>" + text + "</article>"
    payload["addressed_spans"] = addressed_spans(payload["fields"])
    payload["structural_addresses"] = [
        {
            "address": "p" + str(n),
            "source_address": "parent/child/" + str(n),
            "sha256": sha(text),
            "text": text,
        }
        for n in range(180)
    ]
    body["input"][0]["content"][0]["text"] = json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    )
    return body


def projected_request():
    original = oversized_request()
    projected = project_source_request(original)
    assert projected is not None and len(projected["input"][0]["content"][0]["text"]) > 1048576
    return original, projected


def test_exact_guards_unicode_source_and_structure_reconstruct_without_loss() -> None:
    module = address_module()
    original, intermediate = projected_request()
    before = copy.deepcopy(intermediate)
    native = module.project_address_request(intermediate)
    assert native is not None and len(native["input"][0]["content"][0]["text"]) < 1048576
    payload = json.loads(native["input"][0]["content"][0]["text"])
    restored = module.restore_address_payload(payload)
    assert restored == json.loads(intermediate["input"][0]["content"][0]["text"])
    assert restore_source_payload(restored) == json.loads(
        original["input"][0]["content"][0]["text"]
    )
    assert intermediate == before
    table = payload["addressed_spans"]
    assert len(table["hashes"]) < sum(len(values) for values in table["fields"].values())
    assert all(len(value) == 64 for value in table["hashes"])
    assert len(payload["structural_addresses"]) == len(restored["structural_addresses"])
    assert "Ω" in payload["fields"]["body"]


def test_original_images_output_schema_and_prompt_version_are_unchanged() -> None:
    module = address_module()
    _, intermediate = projected_request()
    images = [{"type": "input_image", "image_url": "data:image/png;base64,AA=="}] * 3
    intermediate["input"][0]["content"].extend(images)
    native = module.project_address_request(intermediate)
    assert native is not None
    assert native["input"][0]["content"][1:] == images
    assert native["text"] == intermediate["text"]
    assert (
        native["model"] == intermediate["model"]
        and native["reasoning"] == intermediate["reasoning"]
    )
    assert native["instructions"].endswith("Prompt version: source-privacy/2")
    assert request_hash(native) != request_hash(intermediate)


@pytest.mark.parametrize(
    "tamper",
    [
        "hash",
        "index",
        "boolean_index",
        "field_order",
        "missing_field",
        "slice_start",
        "slice_end",
        "slice_hash",
        "position",
        "version",
    ],
)
def test_changed_guard_or_source_reference_cannot_reconstruct(tamper: str) -> None:
    module = address_module()
    _, intermediate = projected_request()
    native = module.project_address_request(intermediate)
    assert native is not None
    value = json.loads(native["input"][0]["content"][0]["text"])
    table = value["addressed_spans"]
    field = table["field_order"][0]
    if tamper == "hash":
        table["hashes"][0] = "0" * 64
    elif tamper == "index":
        table["fields"][field][0][2] = len(table["hashes"])
    elif tamper == "boolean_index":
        table["fields"][field][0][2] = False
    elif tamper == "field_order":
        table["field_order"].append(field)
    elif tamper == "missing_field":
        table["fields"].pop(field)
    elif tamper in {"slice_start", "slice_end", "slice_hash"}:
        ref = value["structural_addresses"][0]["text"][module.REFERENCE]
        ref[{"slice_start": "start", "slice_end": "end", "slice_hash": "sha256"}[tamper]] = (
            "0" * 64
            if tamper == "slice_hash"
            else -1
            if tamper == "slice_start"
            else len(value["fields"]["body"]) + 1
        )
    elif tamper == "position":
        value[module.MARKER]["text_positions"].append(value[module.MARKER]["text_positions"][0])
    else:
        value[module.MARKER]["version"] = "unknown"
    with pytest.raises(ValueError):
        module.restore_address_payload(value)


def test_bounded_and_unprojected_requests_keep_their_original_representation() -> None:
    module = address_module()
    _, intermediate = projected_request()
    assert module.project_address_request(logical_request()) is None
    bounded = copy.deepcopy(intermediate)
    payload = json.loads(bounded["input"][0]["content"][0]["text"])
    payload["structural_addresses"] = []
    payload["addressed_spans"] = payload["addressed_spans"][:1]
    # A small request is left intact before inspecting or regenerating any guard table.
    bounded["input"][0]["content"][0]["text"] = json.dumps(
        {"source_input_projection": {}, "body": "small"}
    )
    assert module.project_address_request(bounded) is None


def test_nested_projection_keeps_actual_native_response_and_original_logical_request(
    tmp_path: Path,
) -> None:
    address_module()
    original = oversized_request()
    client = Client()
    evidence = execute_source_request(original, client, tmp_path)
    assert len(client.requests) == 1
    assert evidence.request == client.requests[0]
    assert evidence.request_sha256 == request_hash(client.requests[0]) != request_hash(original)
    assert source_logical_request(evidence) == original
    decision = parse_source_response(
        evidence, PrivacyDecision, EDITOR_MODEL, request_hash(original)
    )
    assert decision.identity == "www-f5-com:example"
    altered = evidence.model_copy(
        update={"request": original, "request_sha256": request_hash(original)}
    )
    with pytest.raises(ValueError):
        parse_source_response(altered, PrivacyDecision, EDITOR_MODEL, request_hash(original))


def test_guard_mutation_is_rejected_before_projection() -> None:
    module = address_module()
    _, intermediate = projected_request()
    value = json.loads(intermediate["input"][0]["content"][0]["text"])
    value["addressed_spans"][0][3] = "0" * 64
    intermediate["input"][0]["content"][0]["text"] = json.dumps(value)
    with pytest.raises(ValueError):
        module.project_address_request(intermediate)
