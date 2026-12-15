"""Retained feedback must refine complete source without renewing failed requests."""

# This test exercises the same intentional native-controller dependency as v2.
# pylint: disable=cyclic-import

import json
from copy import deepcopy

import pytest
from test_source_native_boundaries import Client, body, evidence

import html_to_markdown.enrichment.native_visuals as native
from html_to_markdown import source_boundary_limitations as limits
from html_to_markdown import source_boundary_refinement as refinement
from html_to_markdown import source_boundary_requests as requests
from html_to_markdown import source_boundary_review as core
from html_to_markdown.curation import json_bytes
from html_to_markdown.source_input_pool import restore


class ProtocolClient(Client):
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail

    def execute(self, current):  # pylint: disable=arguments-renamed
        actual = current
        payload = json.loads(current["input"][0]["content"][0]["text"])
        if payload.get("version") == "complete-source-input/1":
            current = deepcopy(current)
            current["input"][0]["content"][0]["text"] = json.dumps(restore(payload))
        if current["text"]["format"]["name"] != "sourcelimitationsvalidation":
            result = super().execute(current)
            value = json.loads(result.response["output"][0]["content"][0]["text"])
            return evidence(actual, value)
        alternate = deepcopy(current)
        alternate["text"]["format"]["name"] = "boundaryvalidation"
        alternate["text"]["format"]["schema"] = requests.BoundaryValidation.model_json_schema()
        base = super().execute(alternate)
        value = json.loads(base.response["output"][0]["content"][0]["text"])
        value.update(
            known_source_limitations=[],
            all_uncertainty_accounted_for=True,
            no_unexamined_content=True,
            all_required_technical_relationships_verified=True,
            no_unverified_candidate_changes=not self.fail,
            publication_approved=False,
        )
        return evidence(actual, value)


def prior(original, plan, scope):
    client = ProtocolClient()
    observation = client.execute(limits.analysis_body(original, plan, scope, True))
    analysis = limits.matching_analysis(observation, original, plan, scope)
    validation = client.execute(limits.validation_body(original, plan, scope, analysis))
    value = json.loads(validation.response["output"][0]["content"][0]["text"])
    value["all_necessary_facts_captured"] = False
    value["failures"] = ["Synthetic prior missing readable control text."]
    return observation, evidence(validation.request, value)


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)
    original = body()
    plan = requests.boundary_plan(original)
    assert plan is not None
    return original, plan


def expanded_observation(builder):
    def complete_observation(*args):
        result = builder(*args)
        payload = json.loads(result["input"][0]["content"][0]["text"])
        payload["repeated_source_metadata"] = [
            "Complete supplied synthetic source metadata. " * 200
        ] * 140
        result["input"][0]["content"][0]["text"] = json.dumps(payload)
        return result

    return complete_observation


@pytest.mark.parametrize("projected_observation", [False, True])
def test_feedback_refines_complete_parts_and_exact_final_replay(
    source, tmp_path, monkeypatch, projected_observation
):
    original, plan = source
    if projected_observation:
        monkeypatch.setattr(
            refinement, "analysis_body", expanded_observation(refinement.analysis_body)
        )
    originals = {}
    for scope in plan["partitions"]:
        observation, validation = prior(original, plan, scope)
        base = tmp_path / "native-source-limitations-v2" / str(scope["index"])
        base.mkdir(parents=True)
        (base / "scope-analysis.json").write_bytes(json_bytes(observation.model_dump(mode="json")))
        (base / "scope-validation.json").write_bytes(json_bytes(validation.model_dump(mode="json")))
        originals.update({p: p.read_bytes() for p in base.iterdir()})
    client = ProtocolClient()
    result = core.execute_source_request(original, client, tmp_path)
    assert result.source_boundary["version"] == refinement.VERSION
    assert len(result.source_boundary["parts"]) == len(plan["partitions"])
    assert core.validate_boundary_evidence(result) == original
    assert core.source_logical_request(result) == original
    assert all(p.read_bytes() == raw for p, raw in originals.items())
    for part in result.source_boundary["parts"]:
        if projected_observation:
            assert part["analysis"]["source_boundary"]["version"] == "source-shared-input/1"
        assert (
            "Synthetic prior missing readable control text."
            in part["analysis"]["request"]["instructions"]
        )
        assert "[x0,y0,x1,y1]" in part["analysis"]["request"]["instructions"]
        assert part["prior_validation"] is not None
    calls = len(client.calls)
    for scope in plan["partitions"]:
        refinement.review_part(original, plan, scope, client, tmp_path)
    assert len(client.calls) == calls
    for fault in ("contract", "source", "pixels", "prior", "coverage"):
        altered = result.model_copy(deep=True)
        proof = altered.source_boundary
        if fault == "contract":
            proof["contract_sha256"] = "0" * 64
        elif fault == "source":
            proof["logical_request"]["instructions"] += "changed"
        elif fault == "pixels":
            picture = next(
                item
                for item in proof["logical_request"]["input"][0]["content"]
                if item["type"] == "input_image"
            )
            picture["image_url"] += "changed"
        elif fault == "prior":
            proof["parts"][0]["prior_validation"] = proof["parts"][1]["prior_validation"]
        else:
            proof["parts"].pop()
        with pytest.raises(ValueError):
            core.validate_boundary_evidence(altered)


def test_failed_refinement_is_retained_without_unchanged_inference(source, tmp_path):
    original, plan = source
    scope = plan["partitions"][0]
    observation, validation = prior(original, plan, scope)
    client = ProtocolClient(fail=True)
    with pytest.raises(ValueError):
        refinement.review_refinement(
            original, plan, scope, client, tmp_path, observation, validation
        )
    calls = len(client.calls)
    with pytest.raises(ValueError):
        refinement.review_refinement(
            original, plan, scope, client, tmp_path, observation, validation
        )
    assert len(client.calls) == calls
    assert (tmp_path / "native-validator-feedback-v1" / "0" / "validation.json").is_file()


def test_successful_validation_cannot_grant_a_refinement(source):
    original, plan = source
    scope = plan["partitions"][0]
    client = ProtocolClient()
    observation = client.execute(limits.analysis_body(original, plan, scope, True))
    analysis = limits.matching_analysis(observation, original, plan, scope)
    validation = client.execute(limits.validation_body(original, plan, scope, analysis))
    with pytest.raises(ValueError, match="successful prior"):
        refinement.feedback(original, plan, scope, observation, validation)
