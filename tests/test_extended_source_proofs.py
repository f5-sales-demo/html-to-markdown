"""Exact native pixels, input restoration and response lineage remain mandatory."""

from __future__ import annotations

# These tests exercise the controller's complete replay interface.
# pylint: disable=protected-access,cyclic-import
import base64
import hashlib
import io
import json
from copy import deepcopy

import pytest
from PIL import Image
from test_source_native_boundaries import Client, body, evidence

import html_to_markdown.enrichment.native_visuals as visuals
from html_to_markdown import source_boundary_requests as requests
from html_to_markdown import source_boundary_review as core
from html_to_markdown import source_input_pool as pool
from html_to_markdown import source_native_region_feedback as regions
from html_to_markdown import source_native_scoped as scoped
from html_to_markdown import source_serialized_lines as lines
from html_to_markdown import source_shared_serialized as shared
from html_to_markdown.curation import json_bytes
from html_to_markdown.curation_input_capacity import native_characters


def large_source():
    logical = body(1)
    text = "\n".join("Keep literal escaped source line " + str(i % 7) for i in range(40000))
    payload = {
        "nested_json": json.dumps({"source": text, "candidate": text}, ensure_ascii=False),
        "unicode": "é☃",
        "escaped": '\\n\\\\n"',
        "original": None,
    }
    logical["input"][0]["content"][0]["text"] = json.dumps(payload, ensure_ascii=False)
    return logical, payload


def test_exact_serialized_source_and_native_pixels_replay():
    logical, payload = large_source()
    actual = shared.project(logical)
    assert actual is not None and native_characters(actual, allow_image_boundaries=True) <= 1048576
    encoded = json.loads(actual["input"][0]["content"][0]["text"])
    assert pool.canonical(pool.restore(encoded)) == pool.canonical(payload)
    assert actual["input"][0]["content"][1:] == logical["input"][0]["content"][1:]
    receipt = evidence(actual, {"identity": "article", "retained_facts": ["TLS"]})
    receipt = receipt.model_copy(
        update={
            "source_boundary": core.InputProjectionProof(
                version=shared.VERSION, logical_request=logical, boundary=None
            ).model_dump()
        }
    )
    assert shared.replay(receipt) == logical
    assert core.source_logical_request(receipt) == logical
    assert core.validate_boundary_evidence(receipt) == logical


@pytest.mark.parametrize("mutation", ["source", "actual", "hash", "pixels"])
def test_shared_source_rejects_changed_receipt(mutation):
    logical, _ = large_source()
    actual = shared.project(logical)
    assert actual is not None
    receipt = evidence(actual, {"identity": "article", "retained_facts": []})
    receipt = receipt.model_copy(
        update={
            "source_boundary": core.InputProjectionProof(
                version=shared.VERSION, logical_request=logical, boundary=None
            ).model_dump()
        }
    )
    changed = receipt.model_copy(deep=True)
    if mutation == "source":
        changed.source_boundary["logical_request"]["instructions"] += "changed"
    elif mutation == "actual":
        changed.request["instructions"] += "changed"
    elif mutation == "hash":
        changed.request_sha256 = "0" * 64
    else:
        changed.request["input"][0]["content"][2] = body(1)["input"][0]["content"][2] | {
            "detail": "low"
        }
    with pytest.raises(ValueError):
        core.validate_boundary_evidence(changed)


def test_legacy_encoding_remains_exact_and_changed_unit_rejects():
    payload = {
        "value": "same\n" * 100,
        "json": json.dumps({"nested": "same\n" * 100}),
        "unicode": "é☃",
    }
    original = pool.pack(payload)
    assert pool.pack(payload, text_units=lambda text: text.splitlines(keepends=True)) == original
    encoded = lines.pack(payload)
    assert pool.canonical(pool.restore(encoded)) == pool.canonical(payload)
    changed = deepcopy(encoded)
    changed["texts"][0] += "changed"
    with pytest.raises(ValueError):
        pool.restore(changed)


@pytest.fixture
def native_limit(monkeypatch):

    monkeypatch.setattr(visuals, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)


def validation_value(plan, scope, analysis):
    return {
        "logical_request_sha256": plan["logical_request_sha256"],
        "partition_sha256": scope["partition_sha256"],
        "analysis_sha256": hashlib.sha256(json_bytes(analysis.model_dump())).hexdigest(),
        "covered_positions": [x["position"] for x in scope["positions"]],
        "approved": True,
        "assigned_scope_approved": True,
        "whole_document_admission_approved": False,
        "complete_text_reviewed": True,
        "complete_assigned_visuals_reviewed": True,
        "all_necessary_facts_captured": True,
        "relationships_and_privacy_context_checked": True,
        "assigned_phase_checks": [
            {"name": "source_evidence_complete", "passed": True, "reason": "Exact fixture checked"}
        ],
        "failures": [],
        "unresolved": [],
        "known_source_limitations": [],
        "all_uncertainty_accounted_for": True,
        "no_unexamined_content": True,
        "all_required_technical_relationships_verified": True,
        "no_unverified_candidate_changes": True,
        "publication_approved": False,
    }


# pylint: disable-next=too-many-locals
def region_receipt():
    logical = body(6, paired=True)
    for index in range(3):
        original = logical["input"][0]["content"][2 + index * 2]
        copied = deepcopy(original)
        if index == 0:
            with Image.open(
                io.BytesIO(base64.b64decode(original["image_url"].split(",", 1)[1]))
            ) as opened:
                image = opened.convert("RGB")
            image.putpixel((7, 7), (255, 255, 255))
            stream = io.BytesIO()
            image.save(stream, format="PNG")
            copied["image_url"] = (
                "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode()
            )
        logical["input"][0]["content"][8 + index * 2] = copied
    plan = requests.boundary_plan(logical)
    assert plan is not None
    parts = []
    summaries = []
    for scope in plan["partitions"]:
        question = scoped.analysis_body(logical, plan, scope, True)
        observed = Client().execute(question)
        analysis = scoped.matching_analysis(observed, logical, plan, scope)
        value = validation_value(plan, scope, analysis)
        prior = None
        if scope["index"] == 0:
            analysis = analysis.model_copy(
                update={"unresolved": ["Keep this synthetic authored inconsistency explicit."]}
            )
            observed = evidence(question, analysis.model_dump())
            value = validation_value(plan, scope, analysis)
            source, candidate = [x["position"] for x in scope["positions"]]
            limitation = {
                "category": "authored_inconsistency",
                "unresolved_indices": [0],
                "regions": [
                    {"position": source, "rectangle": [0, 0, 8, 8]},
                    {"position": candidate, "rectangle": [0, 0, 8, 8]},
                ],
                "reason": "Synthetic source/candidate relationship fixture.",
            }
            value["known_source_limitations"] = [limitation]
            prior = evidence(scoped.validation_body(logical, plan, scope, analysis), value)
            feedback = regions.returned_feedback(logical, plan, scope, analysis, prior)
            assert feedback["changed_regions"][0]["changed_pixel_count"] == 1
            assert feedback["changed_regions"][0]["excluded_changed_bbox"] == [7, 7, 8, 8]
            limitation = deepcopy(limitation)
            limitation["regions"][1]["rectangle"] = [0, 0, 8, 7]
            value["known_source_limitations"] = [limitation]
        request = (
            regions.validation_body(logical, plan, scope, analysis, prior)
            if prior is not None
            else scoped.validation_body(logical, plan, scope, analysis)
        )
        checked = scoped.SourceValidation.model_validate(value)
        scoped.validate_limits(checked, analysis, plan, scope, logical)
        validated = evidence(request, value)
        part = regions.Part(
            analysis=observed,
            validation=validated,
            mode="source-limitations",
            prior_validation=prior,
        )
        parts.append(part)
        summaries.append(core._summary(part, analysis, checked))
    final = scoped.final_body(logical, plan, summaries)
    receipt = evidence(final, {"identity": "article", "retained_facts": ["TLS"]})
    return receipt.model_copy(
        update={
            "source_boundary": regions.Proof(
                version=regions.VERSION,
                logical_request=logical,
                coverage_plan=plan,
                parts=parts,
                contract_sha256=regions.contract(),
            ).model_dump()
        }
    ), logical


def test_native_region_feedback_preserves_exact_prior_and_replays(native_limit):
    receipt, logical = region_receipt()
    assert regions.replay(receipt) == logical
    assert core.source_logical_request(receipt) == logical
    assert core.validate_boundary_evidence(receipt) == logical
    assert receipt.source_boundary["parts"][0]["prior_validation"]


@pytest.mark.parametrize(
    "mutation", ["contract", "prior", "coverage", "source", "actual", "validation"]
)
def test_native_region_feedback_rejects_changed_evidence(native_limit, mutation):
    receipt, _ = region_receipt()
    changed = receipt.model_copy(deep=True)
    proof = changed.source_boundary
    if mutation == "contract":
        proof["contract_sha256"] = "0" * 64
    elif mutation == "prior":
        proof["parts"][0]["prior_validation"]["request_sha256"] = "0" * 64
    elif mutation == "coverage":
        proof["parts"].pop()
    elif mutation == "source":
        proof["logical_request"]["instructions"] += "changed"
    elif mutation == "actual":
        changed.request["instructions"] += "changed"
    else:
        proof["parts"][0]["validation"]["request"]["instructions"] += "changed"
    with pytest.raises(ValueError):
        core.validate_boundary_evidence(changed)


def test_changed_candidate_cannot_inherit_broad_region(native_limit):
    receipt, logical = region_receipt()
    proof = regions.Proof.model_validate(receipt.source_boundary)
    scope = proof.coverage_plan["partitions"][0]
    part = proof.parts[0]
    analysis = scoped.matching_analysis(part.analysis, logical, proof.coverage_plan, scope)
    prior = part.prior_validation
    assert prior is not None
    value = core.parse_source_response(prior, scoped.SourceValidation, prior.model, prior.request)
    with pytest.raises(ValueError, match="changed or unpaired"):
        scoped.validate_limits(value, analysis, proof.coverage_plan, scope, logical)


def test_native_producer_uses_exact_serialized_fallback(monkeypatch, tmp_path):
    logical, _ = large_source()
    monkeypatch.setattr(core, "project_shared_request", lambda _body: None)
    calls = []

    class CapturedClient:
        def execute(self, actual):
            calls.append(actual)
            assert actual == shared.project(logical)
            return evidence(actual, {"identity": "article", "retained_facts": ["TLS"]})

    result = core.execute_source_request(logical, CapturedClient(), tmp_path)
    assert len(calls) == 1
    assert result.source_boundary["version"] == shared.VERSION
    assert core.validate_boundary_evidence(result) == logical
