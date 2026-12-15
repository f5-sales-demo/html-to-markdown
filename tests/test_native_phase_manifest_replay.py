"""Transport phase declarations bind their own immutable requests and native images."""

# pylint: disable=protected-access,cyclic-import
import json

import pytest
import test_source_boundary_refinement as fixtures
from test_source_boundary_refinement import ProtocolClient, prior
from test_source_native_boundaries import evidence

from html_to_markdown import source_boundary_followup as followup
from html_to_markdown import source_boundary_refinement as older
from html_to_markdown import source_boundary_review as core
from html_to_markdown import source_native_phase_manifests as phases
from html_to_markdown.enrichment import native_visuals as native
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.gates import request_hash


def physical_evidence(request, value):
    result = evidence(request, value)
    _, manifest = native.native_visual_view(request)
    assert manifest is not None
    text = [
        c["text"] for item in request["input"] for c in item["content"] if c["type"] == "input_text"
    ]
    text.append(native.visual_manifest_text(manifest))
    response = {
        **result.response,
        "native_visual_manifest": manifest,
        "native_prompt_sha256": sha("\n\n".join(text)),
    }
    return result.model_copy(
        update={
            "response": response,
            "response_sha256": sha(json.dumps(response, sort_keys=True, separators=(",", ":"))),
        }
    )


def parent_part(original, plan, scope):
    first, failed = prior(original, plan, scope)
    refinement = older.Part(analysis=first, validation=failed, mode="source-limitations")
    request = followup.analysis_body(original, plan, scope, refinement)
    output = ProtocolClient().execute(request)
    value = json.loads(output.response["output"][0]["content"][0]["text"])
    value["technical_relationships"].append(
        "Physical manifest separately declares " + request_hash(request)
    )
    observed = physical_evidence(request, value)
    analysis = core.parse_source_response(
        observed, phases.BoundaryAnalysis, request["model"], request
    )
    request = followup.validation_body(original, plan, scope, refinement, analysis)
    output = ProtocolClient().execute(request)
    value = json.loads(output.response["output"][0]["content"][0]["text"])
    value["approved"] = False
    value["failures"] = [
        "Physical manifest observation "
        + observed.request_sha256
        + " differs from validator "
        + request_hash(request)
    ]
    value["unresolved"] = []
    validated = physical_evidence(request, value)
    return followup.Part(
        analysis=observed,
        validation=validated,
        previous_refinement=refinement,
        mode="source-limitations",
    ), analysis


@pytest.fixture
def fixture_source(monkeypatch):
    original, plan = fixtures.source.__wrapped__(monkeypatch)
    monkeypatch.setattr(native, "MAX_ENCODED_BYTES", 0)
    return original, plan


def test_exact_phase_manifests_reconstruct_source_and_final(fixture_source):
    original, plan = fixture_source
    parts = []
    summaries = []
    for scope in plan["partitions"]:
        parent, analysis = parent_part(original, plan, scope)
        feedback = phases.phase_feedback(original, plan, scope, parent)
        assert feedback["analysis_request_sha256"] != feedback["failed_validator_request_sha256"]
        assert feedback["same_native_attachments_across_prior_phases"]
        request = phases.validation_body(original, plan, scope, parent, analysis)
        output = ProtocolClient().execute(request)
        value = json.loads(output.response["output"][0]["content"][0]["text"])
        checked = followup.limits.SourceValidation.model_validate(value)
        followup.limits.validate_limits(checked, analysis, plan, scope, original)
        part = phases.Part(
            analysis=parent.analysis,
            validation=physical_evidence(request, value),
            previous_refinement=parent.previous_refinement,
            previous_followup=parent,
            mode="source-limitations",
        )
        parts.append(part)
        summaries.append(core._summary(part, analysis, checked))
    request = phases.final_body(original, plan, summaries)
    final = evidence(request, {"identity": "article", "retained_facts": ["TLS"]})
    final = final.model_copy(
        update={
            "source_boundary": phases.Proof(
                version=phases.VERSION,
                logical_request=original,
                coverage_plan=plan,
                parts=parts,
                contract_sha256=phases.contract(),
            ).model_dump()
        }
    )
    assert phases.replay(final) == original
    assert core.validate_boundary_evidence(final) == original
    assert core.source_logical_request(final) == original


@pytest.mark.parametrize("mutation", ["analysis_digest", "validator_digest", "source"])
def test_phase_manifest_requires_exact_originals(fixture_source, mutation):
    original, plan = fixture_source
    scope = plan["partitions"][0]
    parent, _ = parent_part(original, plan, scope)
    if mutation == "analysis_digest":
        parent = parent.model_copy(
            update={"analysis": parent.analysis.model_copy(update={"response_sha256": "0" * 64})}
        )
    elif mutation == "validator_digest":
        parent = parent.model_copy(
            update={"validation": parent.validation.model_copy(update={"request_sha256": "0" * 64})}
        )
    else:
        original = {**original, "instructions": original["instructions"] + "changed"}
    with pytest.raises(ValueError):
        phases.phase_feedback(original, plan, scope, parent)
