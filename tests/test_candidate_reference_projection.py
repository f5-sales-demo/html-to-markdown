"""Candidate reference constraints keep the complete original request intact."""

import json
from copy import deepcopy

import pytest
import test_curation_renewal as fixtures
from jsonschema import Draft202012Validator
from test_curation_section_validation import Client, inputs
from test_source_provenance_projection import logical_request

from html_to_markdown import candidate_reference_projection as refs
from html_to_markdown.curation_input_capacity import request_payload
from html_to_markdown.curation_input_pool import pack
from html_to_markdown.curation_renewal_review import RenewalValidation
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_boundary_review import (
    execute_source_request,
    parse_source_response,
    source_logical_request,
)


def test_complete_candidate_reference_constraints_preserve_source_and_media():
    _, body = inputs()
    original = deepcopy(body)
    result = refs.project_candidate_references(body)
    assert result is not None and body == original
    assert result["input"][0]["content"][:-1] == body["input"][0]["content"]
    assert result["instructions"] == body["instructions"]
    assert result["model"] == body["model"] and result["reasoning"] == body["reasoning"]
    blocks = request_payload(body)["candidate_blocks"]
    properties = result["text"]["format"]["schema"]["$defs"]["FactV2"]["properties"]
    assert properties["candidate_addresses"]["items"]["enum"] == sorted(
        {b["address"] for b in blocks}
    )
    assert properties["candidate_sha256"]["items"]["enum"] == sorted({b["sha256"] for b in blocks})
    assert refs.project_candidate_references(result) is None


def test_unrelated_source_phases_keep_their_original_request():
    _, body = inputs()
    body["text"]["format"]["name"] = "privacydecision"
    assert refs.project_candidate_references(body) is None


def test_unknown_projection_contract_rejects():
    _, body = inputs()
    body["metadata"][refs.MARKER] = "unknown/1"
    with pytest.raises(ValueError):
        refs.project_candidate_references(body)


def test_foreign_or_malformed_candidate_inventory_rejects():
    _, body = inputs()
    payload = request_payload(body)
    payload["candidate_blocks"][0]["address"] = "0:42"

    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    with pytest.raises(ValueError):
        refs.project_candidate_references(body)


def test_empty_inventory_only_permits_empty_references():
    _, body = inputs()
    payload = request_payload(body)
    payload["candidate"]["body"] = ""
    payload["candidate_blocks"] = []
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    result = refs.project_candidate_references(body)
    Draft202012Validator.check_schema(result["text"]["format"]["schema"])
    fields = result["text"]["format"]["schema"]["$defs"]["FactV2"]["properties"]
    for name in ("candidate_addresses", "candidate_sha256"):
        assert fields[name]["maxItems"] == 0
        assert "enum" not in fields[name]["items"]


@pytest.mark.parametrize("mutation", ["missing", "hash", "text", "duplicate", "body"])
def test_every_candidate_inventory_entry_is_independently_reconstructed(mutation):
    _, body = inputs()
    payload = request_payload(body)
    if mutation == "missing":
        payload["candidate_blocks"].pop()
    elif mutation == "duplicate":
        payload["candidate_blocks"].append(payload["candidate_blocks"][0])
    elif mutation == "body":
        payload["candidate"]["body"] += "\nNew unsupported action.\n"
    else:
        payload["candidate_blocks"][0][mutation if mutation == "text" else "sha256"] = "changed"
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    with pytest.raises(ValueError, match="inventory"):
        refs.project_candidate_references(body)


def test_lossless_packed_input_and_native_media_are_byte_exact():

    _, body = inputs()
    payload = request_payload(body)
    body["input"][0]["content"][0]["text"] = json.dumps(pack(payload))
    body["input"][0]["content"].append(
        {"type": "input_image", "image_url": "data:image/png;base64,AA=="}
    )
    result = refs.project_candidate_references(body)
    assert result["input"][0]["content"][:-1] == body["input"][0]["content"]
    assert request_payload(result) == payload


def test_known_marker_cannot_hide_altered_constraints():
    _, body = inputs()
    result = refs.project_candidate_references(body)
    result["text"]["format"]["schema"]["$defs"]["FactV2"]["properties"]["candidate_sha256"][
        "items"
    ]["enum"] = ["f" * 64]
    with pytest.raises(ValueError, match="constraints"):
        refs.project_candidate_references(result)


def test_actual_response_has_a_separate_complete_logical_proof(tmp_path):

    _, body = inputs()
    original = deepcopy(body)
    calls = []

    class IndependentClient:
        def execute(self, actual):
            calls.append(actual)
            payload = request_payload(actual)
            return Client.evidence(actual, fixtures.validation(payload, payload["candidate"]))

    evidence = execute_source_request(body, IndependentClient(), tmp_path)
    assert len(calls) == 1 and body == original
    assert evidence.request == calls[0] != body
    assert evidence.request_sha256 == request_hash(calls[0]) != request_hash(body)
    assert source_logical_request(evidence) == body
    assert parse_source_response(evidence, RenewalValidation, body["model"], body).approved
    rebound = evidence.model_copy(update={"request": body, "request_sha256": request_hash(body)})
    with pytest.raises(ValueError):
        parse_source_response(rebound, RenewalValidation, body["model"], body)
    dropped = evidence.model_copy(update={"source_boundary": None})
    with pytest.raises(ValueError, match="missing its complete boundary"):
        parse_source_response(dropped, RenewalValidation, body["model"], dropped.request_sha256)
    directory = tmp_path / refs.VERSION.replace("/", "-")
    assert json.loads((directory / "logical-request.json").read_bytes()) == body
    assert json.loads((directory / "projected-request.json").read_bytes()) == calls[0]


def test_unrelated_schema_with_renewal_phase_keeps_its_original_guards():
    _, body = inputs()
    body["text"]["format"]["schema"] = {"type": "object"}
    assert refs.project_candidate_references(body) is None


def test_validation_schema_without_candidate_rejects():
    _, body = inputs()
    payload = request_payload(body)
    payload.pop("candidate")
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    with pytest.raises(ValueError, match="complete candidate body"):
        refs.project_candidate_references(body)


def test_candidate_projection_and_lossless_source_proof_compose(tmp_path):

    _, body = inputs()
    payload = request_payload(body)
    payload["replacement_provenance"] = request_payload(logical_request())["replacement_provenance"]
    body["input"][0]["content"][0]["text"] = json.dumps(payload)

    class IndependentClient:
        def execute(self, actual):
            # Native input may use the lossless source registry; the complete
            # original fixture remains the independent validator result here.
            return Client.evidence(actual, fixtures.validation(payload, payload["candidate"]))

    evidence = execute_source_request(body, IndependentClient(), tmp_path)
    assert evidence.source_boundary["version"] == refs.VERSION
    assert evidence.source_boundary["boundary"]["version"] == "source-provenance-projection/1"
    assert parse_source_response(evidence, RenewalValidation, body["model"], body).approved


def test_compact_reference_pairs_are_complete_exact_and_separate_from_source():
    _, body = inputs()
    result = refs.project_candidate_references(body)
    table = json.loads(result["input"][0]["content"][-1]["text"])
    inventory = request_payload(body)["candidate_blocks"]
    assert table == {
        "version": refs.VERSION,
        "reference_kind": "exact_markdown_candidate_block",
        "candidate_references": [
            {"candidate_address": b["address"], "candidate_sha256": b["sha256"]} for b in inventory
        ],
    }
    assert body["input"][0]["content"] == result["input"][0]["content"][:-1]
    assert result["instructions"] == body["instructions"]


@pytest.mark.parametrize("mutation", ["missing", "hash", "address", "duplicate", "kind"])
def test_altered_reference_pair_index_rejects(mutation):
    _, body = inputs()
    result = refs.project_candidate_references(body)
    if mutation == "missing":
        result["input"][0]["content"].pop()
    else:
        table = json.loads(result["input"][0]["content"][-1]["text"])
        if mutation == "hash":
            table["candidate_references"][0]["candidate_sha256"] = "f" * 64
        elif mutation == "address":
            table["candidate_references"][0]["candidate_address"] = "media/0"
        elif mutation == "duplicate":
            table["candidate_references"].append(table["candidate_references"][0])
        else:
            table["reference_kind"] = "media_frames"
        result["input"][0]["content"][-1]["text"] = json.dumps(table)
    with pytest.raises(ValueError, match="reference index"):
        refs.project_candidate_references(result)


def test_legacy_projection_request_and_proof_still_replay(tmp_path):
    _, body = inputs()
    old = refs.project_candidate_references(body, legacy=True)
    assert old["input"] == body["input"]
    assert old["metadata"][refs.MARKER] == refs.LEGACY_VERSION
    assert refs.project_candidate_references(old) is None
    payload = request_payload(body)
    evidence = Client.evidence(old, fixtures.validation(payload, payload["candidate"]))
    evidence = evidence.model_copy(
        update={
            "source_boundary": {
                "version": refs.LEGACY_VERSION,
                "logical_request": body,
                "boundary": None,
            }
        }
    )
    assert source_logical_request(evidence) == body
    assert parse_source_response(evidence, RenewalValidation, body["model"], body).approved
