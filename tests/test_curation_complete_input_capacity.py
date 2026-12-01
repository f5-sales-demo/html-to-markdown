"""Oversized curation reviews retain all inputs before any native model submission."""

import copy
import json

import pytest
import test_curation_structural_projection as fixtures

from html_to_markdown.curation_input_capacity import (
    CompleteInputCapacityRequired,
    fit_request,
    indexed_input,
    native_characters,
    request_payload,
)
from html_to_markdown.curation_input_pool import pack
from html_to_markdown.curation_renewal import compile_proposal, proposal_context
from html_to_markdown.curation_renewal_jobs import run_renewal
from html_to_markdown.curation_renewal_review import ReviewCapacityRequired, review_request
from html_to_markdown.curation_section_validation import _scope_request, _source


def oversized():
    context, proposal = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    evidence = {"first": "complete observation " * 40000, "second": "complete observation " * 40000}
    context = proposal_context(
        context["metadata"],
        context["body"],
        {},
        context["source_files_sha256"],
        context["policy_sha256"],
        evidence,
    )
    proposal["binding_sha256"] = context["binding_sha256"]
    return context, proposal


def test_small_requests_keep_their_complete_original_layout():
    context, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    legacy = review_request(context, [], legacy_capacity=True)
    current = review_request(context, [])
    assert current == legacy
    before = copy.deepcopy(current)
    fit_request(current)
    assert current == before


def test_oversized_editor_keeps_complete_data_schema_and_binding():
    context, _ = oversized()
    original = review_request(context, [], legacy_capacity=True)
    assert native_characters(original) > 1048576
    current = review_request(context, [])
    assert indexed_input(current)
    assert native_characters(current) <= 1048576
    assert request_payload(current) == request_payload(original)
    assert current["text"] == original["text"]
    assert current["model"] == original["model"] == "gpt-6.1-sol"
    assert current["reasoning"] == {"effort": "high"}


def test_validator_and_scoped_sections_keep_complete_source_and_candidate():
    context, proposal = oversized()
    candidate = compile_proposal(context, proposal)
    body = review_request(context, [], candidate)
    reconstructed, restored_candidate = _source(body)
    assert restored_candidate == candidate
    assert all(reconstructed[key] == context[key] for key in reconstructed)
    address = next(b["address"] for b in context["blocks"] if b["kind"] == "paragraph")
    scoped = _scope_request(body, [address], {"section": 0})
    source, after = _source(scoped)
    assert source == reconstructed
    assert after == candidate
    assert native_characters(scoped) <= 1048576


def test_other_native_text_positions_cannot_be_omitted_to_fit():
    context, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    body = review_request(context, [], legacy_capacity=True)
    body["input"][0]["content"].append({"type": "input_text", "text": "distinct tail " * 100000})
    before = body["input"][0]["content"][1]["text"]
    with pytest.raises(CompleteInputCapacityRequired):
        fit_request(body)
    assert body["input"][0]["content"][1]["text"] == before


def test_native_visual_manifest_is_included_in_capacity_measurement(monkeypatch):
    context, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    body = review_request(context, [], legacy_capacity=True)
    monkeypatch.setattr(
        "html_to_markdown.curation_input_capacity.native_visual_view",
        lambda _: (
            [],
            {"schema_version": 1, "distinct_complete_manifest": "manifest data " * 100000},
        ),
    )
    with pytest.raises(CompleteInputCapacityRequired):
        fit_request(body)


def test_corrupt_registry_is_rejected_even_when_small_enough():
    context, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    body = review_request(context, [], legacy_capacity=True)
    encoded = pack(request_payload(body))
    encoded["logical_payload_sha256"] = "0" * 64
    body["input"][0]["content"][0]["text"] = json.dumps(encoded)
    with pytest.raises(ValueError, match="logical payload changed"):
        fit_request(body)


def test_unfit_distinct_source_does_not_spend_a_correction(tmp_path):
    context, _ = fixtures.prepared("# Current\n\nKeep port 8443.\n")
    source = proposal_context(
        context["metadata"],
        context["body"],
        {},
        context["source_files_sha256"],
        context["policy_sha256"],
        {"one_distinct_input": "distinct source " * 100000},
    )

    class NoSubmission:
        def execute(self, _):
            pytest.fail("capacity failure must precede inference")

    with pytest.raises(ReviewCapacityRequired):
        run_renewal(source, [], tmp_path, NoSubmission())
    state = json.loads((tmp_path / source["binding_sha256"] / "state.json").read_bytes())
    assert state["attempt"] == 0
    assert state["feedback"] == []
    assert state["status"] == "queued"
    assert not list(tmp_path.rglob("editor.json"))
