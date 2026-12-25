"""Complete native validation leaves preserve input and actual response custody."""

import json
from copy import deepcopy

import pytest
from test_source_native_boundaries import Client as ProtocolBase
from test_source_native_boundaries import body as original_body
from test_source_native_boundaries import evidence, image_content
from test_source_provenance_projection import Decision, logical_request

import html_to_markdown.enrichment.native_visuals as native
import html_to_markdown.source_boundary_requests as requests
from html_to_markdown import native_validation_capacity as capacity
from html_to_markdown import source_boundary_limitations as limits
from html_to_markdown.curation_input_capacity import native_characters
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_boundary_review import (
    BoundaryTransportFailure,
    _check_input_size,
    _part_response,
)
from html_to_markdown.source_input_pool import restore


def original():
    result = logical_request()
    result["text"]["format"]["name"] = "sourcelimitationsvalidation"
    result["input"][0]["content"].append(image_content(1))
    return result


class Client:
    def __init__(self, error=None, complete=True):
        self.calls = []
        self.invalidated = []
        self.error = error
        self.complete = complete

    def execute(self, actual):
        self.calls.append(actual)
        return evidence(actual, {"complete": self.complete}, error=self.error)

    def invalidate(self, item):
        self.invalidated.append(item)


def checked(value):
    if not value.complete:
        raise ValueError("required independent phase failed")


def test_complete_oversized_validator_keeps_every_input_and_original_failure(tmp_path):
    body = original()
    before = deepcopy(body)
    with pytest.raises(ValueError, match="native character limit"):
        _check_input_size(body, tmp_path)
    old_failure = (tmp_path / "input-limit-request.json").read_bytes()
    client = Client()
    path = tmp_path / "validation.json"
    result, value = _part_response(path, body, client, Decision, checked)
    assert value.complete and body == before and len(client.calls) == 1
    actual = client.calls[0]
    assert native_characters(body) > capacity.LIMIT > native_characters(actual)
    assert restore(json.loads(actual["input"][0]["content"][0]["text"])) == json.loads(
        body["input"][0]["content"][0]["text"]
    )
    assert actual["input"][0]["content"][1:] == body["input"][0]["content"][1:]
    assert actual["text"] == body["text"]
    assert result.request == actual and result.request_sha256 == request_hash(
        actual
    ) != request_hash(body)
    assert capacity.logical_leaf_request(result) == body
    assert _part_response(path, body, None, Decision, checked) == (result, value)
    assert (tmp_path / "input-limit-request.json").read_bytes() == old_failure


def test_ordinary_and_other_phase_leaves_keep_their_exact_original(tmp_path):
    body = original()
    body["input"][0]["content"][0]["text"] = "{}"
    assert capacity.project_validation(body) is None
    client = Client()
    result, _ = _part_response(tmp_path / "plain.json", body, client, Decision, checked)
    assert result.source_boundary is None and client.calls == [body]
    unrelated = original()
    unrelated["text"]["format"]["name"] = "privacydecision"
    assert capacity.project_validation(unrelated) is None
    body["text"]["format"]["name"] = "boundaryanalysis"
    assert capacity.project_validation(body) is None


@pytest.mark.parametrize("schema", ["boundaryanalysis", "boundaryvalidation"])
def test_serialized_native_leaf_preserves_exact_pixels_and_replays(tmp_path, schema):
    body = original()
    body["text"]["format"]["name"] = schema
    path = tmp_path / "leaf.json"
    client = Client()
    result, value = _part_response(path, body, client, Decision, checked)
    assert result.source_boundary["version"] == "source-shared-input/2"
    assert value.complete and len(client.calls) == 1
    assert native_characters(body) > capacity.LIMIT > native_characters(result.request)
    assert restore(json.loads(result.request["input"][0]["content"][0]["text"])) == json.loads(
        body["input"][0]["content"][0]["text"]
    )
    assert result.request["input"][0]["content"][1:] == body["input"][0]["content"][1:]
    assert result.request["text"] == body["text"]
    assert _part_response(path, body, None, Decision, checked) == (result, value)

    changed = result.model_copy(deep=True)
    changed.request["input"][0]["content"][-1] = image_content(2)
    changed.request_sha256 = request_hash(changed.request)
    with pytest.raises(ValueError, match="changed or is rebound"):
        capacity.logical_leaf_request(changed)


def test_bound_refined_observation_leaf_preserves_full_text_and_pixels(tmp_path):
    body = original()
    body["text"]["format"]["name"] = "boundaryanalysis"
    body["metadata"] = {"native_validator_feedback": "1"}
    before = deepcopy(body)
    client = Client()
    result, value = _part_response(tmp_path / "observation.json", body, client, Decision, checked)
    assert value.complete and body == before and len(client.calls) == 1
    assert native_characters(body) > capacity.LIMIT > native_characters(result.request)
    assert capacity.logical_leaf_request(result) == body
    assert result.request["input"][0]["content"][1:] == body["input"][0]["content"][1:]
    assert restore(json.loads(result.request["input"][0]["content"][0]["text"])) == json.loads(
        body["input"][0]["content"][0]["text"]
    )
    changed = result.model_copy(deep=True)
    changed.source_boundary["logical_request"]["metadata"].clear()
    with pytest.raises(ValueError):
        capacity.logical_leaf_request(changed)


@pytest.mark.parametrize(
    "mutation", ["logical", "actual", "rebound", "version", "nested", "extra", "dropped"]
)
def test_changed_or_unknown_leaf_evidence_rejects(tmp_path, mutation):
    body = original()
    result, _ = _part_response(tmp_path / "validation.json", body, Client(), Decision, checked)
    altered = result.model_copy(deep=True)
    if mutation == "logical":
        altered.source_boundary["logical_request"]["instructions"] += "Altered phase."
    elif mutation == "actual":
        altered.request["input"][0]["content"][0]["text"] = "{}"
        altered.request_sha256 = request_hash(altered.request)
    elif mutation == "rebound":
        altered.request = body
        altered.request_sha256 = request_hash(body)
    elif mutation == "dropped":
        altered.source_boundary = None
    elif mutation == "version":
        altered.source_boundary["version"] = "unknown/1"
    elif mutation == "nested":
        altered.source_boundary["boundary"] = result.source_boundary
    else:
        altered.source_boundary["extra"] = True
    with pytest.raises(ValueError):
        capacity.parse_leaf(altered, Decision, body)


def test_projected_validation_cannot_waive_a_failed_required_check(tmp_path):
    body = original()
    client = Client(complete=False)
    path = tmp_path / "validation.json"
    with pytest.raises(ValueError, match="required independent phase"):
        _part_response(path, body, client, Decision, checked)
    assert client.invalidated and list(tmp_path.glob("history/*.json"))
    with pytest.raises(ValueError, match="required independent phase"):
        _part_response(path, body, None, Decision, checked)


def test_interrupted_projected_leaf_resumes_same_input_and_preserves_failure(tmp_path):

    body = original()
    path = tmp_path / "validation.json"
    with pytest.raises(BoundaryTransportFailure):
        _part_response(
            path, body, Client(error="HTTP 503 temporarily unavailable"), Decision, checked
        )
    failed = path.read_bytes()
    result, value = _part_response(path, body, Client(), Decision, checked)
    assert value.complete
    assert failed in [p.read_bytes() for p in tmp_path.glob("history/*.json")]
    assert _part_response(path, body, None, Decision, checked) == (result, value)


@pytest.mark.parametrize("project_observation", [False, True])
@pytest.mark.parametrize("reject_phase", [False, True])
def test_projected_validation_in_complete_native_v2_replay(
    monkeypatch, tmp_path, reject_phase, project_observation
):

    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)

    def complete_input(builder):
        def expanded(*args, **kwargs):
            result = builder(*args, **kwargs)
            payload = json.loads(result["input"][0]["content"][0]["text"])
            payload["repeated_source_metadata"] = [
                "Complete supplied synthetic source metadata. " * 200
            ] * 140
            result["input"][0]["content"][0]["text"] = json.dumps(payload)
            return result

        return expanded

    monkeypatch.setattr(limits, "validation_body", complete_input(limits.validation_body))
    if project_observation:
        monkeypatch.setattr(limits, "analysis_body", complete_input(limits.analysis_body))

    class ProtocolClient(ProtocolBase):
        def execute(self, body):
            current = body
            name = current["text"]["format"]["name"]
            if name == "sourcelimitationsvalidation":
                payload = json.loads(current["input"][0]["content"][0]["text"])
                if payload.get("version") == "complete-source-input/1":
                    payload = restore(payload)
                interpreted = deepcopy(current)
                interpreted["input"][0]["content"][0]["text"] = json.dumps(payload)
                interpreted["text"]["format"]["name"] = "boundaryvalidation"
                interpreted["text"]["format"]["schema"] = (
                    limits.BoundaryValidation.model_json_schema()
                )
                base = super().execute(interpreted)
                value = json.loads(base.response["output"][0]["content"][0]["text"])
                value.update(
                    known_source_limitations=[
                        {
                            "category": "unreadable_identifier",
                            "unresolved_indices": [0],
                            "regions": [
                                {"position": pos["position"], "rectangle": [0, 0, 1, 1]}
                                for pos in payload["assigned_partition"]["positions"]
                            ],
                            "reason": "Independently located synthetic source clipping.",
                        }
                    ],
                    all_uncertainty_accounted_for=True,
                    no_unexamined_content=True,
                    all_required_technical_relationships_verified=True,
                    no_unverified_candidate_changes=True,
                    publication_approved=False,
                )
                if reject_phase:
                    value["assigned_phase_checks"][0].update(
                        passed=False, reason="Necessary source relationship missing."
                    )
                return evidence(current, value)
            if name == "boundaryanalysis":
                interpreted = deepcopy(current)
                payload = json.loads(current["input"][0]["content"][0]["text"])
                if payload.get("version") == "complete-source-input/1":
                    interpreted["input"][0]["content"][0]["text"] = json.dumps(restore(payload))
                result = super().execute(interpreted)
                value = json.loads(result.response["output"][0]["content"][0]["text"])
                for visual in value["visuals"]:
                    visual["uncertain"] = True
                value["unresolved"] = ["Synthetic identifying literal is clipped."]
                return evidence(current, value)
            return super().execute(current)

    original = original_body()
    if reject_phase:
        with pytest.raises(ValueError, match="Necessary source relationship missing"):
            limits.core.execute_source_request(original, ProtocolClient(), tmp_path)
        return
    result = limits.core.execute_source_request(original, ProtocolClient(), tmp_path)
    proof = result.source_boundary
    assert proof["version"] == "source-native-boundaries/2"
    assert all(
        part["validation"]["source_boundary"]["version"] == "source-shared-input/1"
        for part in proof["parts"]
    )
    if project_observation:
        assert all(
            part["analysis"]["source_boundary"]["version"] == "source-shared-input/2"
            for part in proof["parts"]
        )
    assert limits.core.validate_boundary_evidence(result) == original
    damaged = result.model_copy(deep=True)
    damaged.source_boundary["parts"][0]["validation"].pop("source_boundary")
    with pytest.raises(ValueError, match="missing its complete input proof"):
        limits.core.validate_boundary_evidence(damaged)


def test_serialized_legacy_validation_uses_replayable_native_proof(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)
    builder = limits.LEGACY_REQUEST

    def oversized_validation(*args, **kwargs):
        result = builder(*args, **kwargs)
        if result["text"]["format"]["name"] == "boundaryvalidation":
            payload = json.loads(result["input"][0]["content"][0]["text"])
            payload["repeated_phase_detail"] = ["Complete synthetic phase detail. " * 400] * 110
            result["input"][0]["content"][0]["text"] = json.dumps(payload)
        return result

    monkeypatch.setattr(limits, "LEGACY_REQUEST", oversized_validation)

    class ProtocolClient(ProtocolBase):
        def execute(self, body):
            if body.get("metadata", {}).get("source_shared_input") != "source-shared-input/2":
                return super().execute(body)
            projected = deepcopy(body)
            packed = json.loads(body["input"][0]["content"][0]["text"])
            projected["input"][0]["content"][0]["text"] = json.dumps(restore(packed))
            response = super().execute(projected)
            value = json.loads(response.response["output"][0]["content"][0]["text"])
            return evidence(body, value)

    original = original_body()
    result = limits.core.execute_source_request(original, ProtocolClient(), tmp_path)
    proof = result.source_boundary
    assert proof["version"] == "source-native-boundaries/2"
    assert all(
        part["mode"] == "legacy"
        and part["analysis"].get("source_boundary") is None
        and part["validation"]["source_boundary"]["version"] == "source-shared-input/2"
        for part in proof["parts"]
    )
    assert limits.core.validate_boundary_evidence(result) == original
