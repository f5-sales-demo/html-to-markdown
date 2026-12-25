"""Retained candidates require classification before independent final enforcement."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
import test_baseline_source_review as fixtures
from test_source_native_boundaries import evidence

from html_to_markdown import baseline_final_findings as final
from html_to_markdown import baseline_late_validation as late
from html_to_markdown import baseline_source_review as source
from html_to_markdown.baseline_review_renewal import prepare_existing_proposal
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.source_phase_bindings import privacy_context
from html_to_markdown.source_review import CREDENTIALS, FindingDecision


class Client(fixtures.Client):
    def __init__(self, unresolved=False):
        super().__init__()
        self.reject_classification = unresolved

    def execute(self, body):
        payload = json.loads(body["input"][0]["content"][0]["text"])
        if body["text"]["format"]["name"] == "finalclassification":
            self.calls.append(body)
            return evidence(
                body,
                {
                    "identity": payload["source"]["identity"],
                    "binding_sha256": payload["source"]["binding_sha256"],
                    "candidate_sha256": payload["candidate_sha256"],
                    "findings": [
                        {
                            "finding_id": f["id"],
                            "disposition": "unresolved"
                            if self.reject_classification
                            else "documentation_example",
                            "reason": "Synthetic retained OCR finding checked in complete source context.",
                        }
                        for f in payload["candidate"]["findings"]
                    ],
                },
            )
        response = super().execute(body)
        if body["text"]["format"]["name"] == "admissionvalidation":
            value = json.loads(response.response["output"][0]["content"][0]["text"])
            value["approved_safe_findings"] = [f["id"] for f in payload["candidate"]["findings"]]
            return evidence(body, value)
        return response


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    state = fixtures.prepared.__wrapped__(tmp_path, monkeypatch)
    _, output, record, _ = state
    with pytest.raises(ValueError, match="exhausted"):
        source.review_baseline_privacy(output, record, fixtures.Client(reject=True))
    compile_original = final._compile  # pylint: disable=protected-access

    def compiled(*args):
        candidate, visual, proposal, files = compile_original(*args)
        # Represent a new scanner match of a public heading; all bytes stay exact.
        finding = {
            "id": "f" * 64,
            "kind": "organization",
            "location": "body",
            "start": 2,
            "end": 21,
            "value": "Cloud origin health",
            "value_sha256": sha("Cloud origin health"),
        }
        decision = FindingDecision(
            finding_id=finding["id"], disposition="unresolved", reason="new final finding"
        )
        candidate = {
            **candidate,
            "findings": [finding],
            "finding_decisions": [decision.model_dump()],
        }
        return candidate, visual, proposal.model_copy(update={"findings": [decision]}), files

    monkeypatch.setattr(final, "_compile", compiled)
    return state


def test_retained_candidate_classifies_once_then_independently_validates(prepared):
    _, output, record, _ = prepared
    original = json.loads(record.read_bytes())
    input_hashes = {
        str(p): sha(p.read_bytes()) for p in (output / original["source"]).rglob("*") if p.is_file()
    }
    client = Client()
    result = late.validate_existing_baseline(output, record, client)
    assert [b["text"]["format"]["name"] for b in client.calls] == [
        "finalclassification",
        "admissionvalidation",
    ]
    assert result["privacy_feedback"] == original["privacy_feedback"]
    assert result["phases"] == original["phases"]
    assert result["existing_final_classification_evidence"]
    assert all(sha(Path(name).read_bytes()) == pin for name, pin in input_hashes.items())
    raw = record.read_bytes()
    assert late.validate_existing_baseline(output, record, None) == result
    assert record.read_bytes() == raw


def test_unresolved_classifier_retains_original_and_is_not_re_requested(prepared):
    _, output, record, _ = prepared
    original = record.read_bytes()
    with pytest.raises(ValueError, match="unresolved"):
        late.validate_existing_baseline(output, record, Client(unresolved=True))
    assert record.read_bytes() == original
    following = Client()
    with pytest.raises(ValueError, match="unresolved"):
        late.validate_existing_baseline(output, record, following)
    assert not following.calls and record.read_bytes() == original
    assert list((output / "existing-final-findings").rglob("*.rejected-*"))


def test_changed_supplemental_classification_rejects_before_inference(prepared):
    _, output, record, _ = prepared
    result = late.validate_existing_baseline(output, record, Client())
    result = deepcopy(result)
    result["existing_final_classification_evidence"]["request_sha256"] = "0" * 64
    record.write_bytes(json_bytes(result))
    client = Client()
    with pytest.raises(ValueError):
        late.validate_existing_baseline(output, record, client)
    assert not client.calls


def test_final_classifier_cannot_approve_credential_finding(prepared, monkeypatch):
    _, output, record, _ = prepared
    original = record.read_bytes()
    compiled = final._compile  # pylint: disable=protected-access

    def credential(*args):
        candidate, visual, proposal, files = compiled(*args)
        candidate["findings"][0]["kind"] = sorted(CREDENTIALS)[0]
        return candidate, visual, proposal, files

    monkeypatch.setattr(final, "_compile", credential)
    with pytest.raises(ValueError, match="credential enforcement"):
        late.validate_existing_baseline(output, record, Client())
    assert record.read_bytes() == original


@pytest.mark.parametrize("historical", ["valid", "different_source", "unresolved"])
def test_verify_historical_final_rendering_before_current_review(prepared, historical):
    _, output, record, _ = prepared
    original = json.loads(record.read_bytes())
    context, visual, proposal = late._context(output, original)  # pylint: disable=protected-access
    capture = output / original["source"]
    candidate, candidate_visual, _, _ = final._compile(  # pylint: disable=protected-access
        capture, output, original, context, proposal
    )
    prior_candidate = {**candidate, "body": candidate["body"] + "\nHistorical rendering.\n"}
    prior_context = privacy_context(context)
    if historical == "different_source":
        prior_context = {**prior_context, "body": prior_context["body"] + "\nDifferent source."}
    body = final.final_request(
        prior_context,
        prior_candidate,
        visual + candidate_visual,
        original["privacy_feedback"],
        proposal=proposal,
        version=final.VERSION_TWO,
    )
    old_client = Client(unresolved=historical == "unresolved")
    original["phases"]["privacy_reconciliation"] = old_client.execute(body).model_dump(mode="json")
    pending = prepare_existing_proposal(
        output,
        original,
        original["binding"],
        late._execution_digest(),  # pylint: disable=protected-access
    )
    assert pending is not None
    record.write_bytes(json_bytes(pending))
    client = Client()
    if historical != "valid":
        with pytest.raises(ValueError):
            late.validate_existing_baseline(output, record, client)
        assert not client.calls and record.read_bytes() == json_bytes(pending)
        return
    verified = late.validate_existing_baseline(output, record, client)
    assert verified["phases"] == original["phases"]
    assert verified["privacy_feedback"] == original["privacy_feedback"]
    assert [request["text"]["format"]["name"] for request in client.calls] == [
        "finalclassification",
        "admissionvalidation",
    ]
    response = verified["existing_final_classification_evidence"]
    assert (
        response["request_sha256"] != original["phases"]["privacy_reconciliation"]["request_sha256"]
    )
    assert late.validate_existing_baseline(output, record, None) == verified
