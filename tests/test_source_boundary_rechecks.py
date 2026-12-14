"""A bounded source observation recheck preserves every original response."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_source_native_boundaries import Client, body, evidence

import html_to_markdown.enrichment.native_visuals as native
import html_to_markdown.source_boundary_requests as requests
from html_to_markdown import source_boundary_limitations as limits
from html_to_markdown.curation import json_bytes


class ScopeClient(Client):
    def __init__(self, keep_scope=False):
        super().__init__()
        self.rechecks = 0
        self.keep_scope = keep_scope

    def execute(self, body):
        name = body["text"]["format"]["name"]
        if name == "sourcelimitationsvalidation":
            alternate = deepcopy(body)
            alternate["text"]["format"]["name"] = "boundaryvalidation"
            alternate["text"]["format"]["schema"] = limits.BoundaryValidation.model_json_schema()
            result = super().execute(alternate)
            value = json.loads(result.response["output"][0]["content"][0]["text"])
            value.update(
                known_source_limitations=[
                    {
                        "category": "documented_stage_limit",
                        "unresolved_indices": [0],
                        "regions": [],
                        "reason": "Later publication approval is outside this source phase.",
                    }
                ],
                all_uncertainty_accounted_for=True,
                no_unexamined_content=True,
                all_required_technical_relationships_verified=True,
                no_unverified_candidate_changes=True,
                publication_approved=False,
            )
            return evidence(body, value)
        result = super().execute(body)
        if name == "boundaryanalysis":
            if "Assigned-source scope recheck" in body["instructions"]:
                self.rechecks += 1
                if not self.keep_scope:
                    return result
            value = json.loads(result.response["output"][0]["content"][0]["text"])
            value["unresolved"] = ["Later publication approval is outside this source phase."]
            return evidence(body, value)
        return result


def test_scope_recheck_preserves_original_observation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)

    original = body()
    before = json_bytes(original)
    client = ScopeClient()
    journal = tmp_path / "journal"
    result = limits.core.execute_source_request(original, client, journal)
    assert result.source_boundary is not None
    assert result.source_boundary["version"] == limits.VERSION
    assert limits.core.validate_boundary_evidence(result) == original
    assert json_bytes(original) == before
    assert client.rechecks == 2
    for index in range(2):
        source = limits.ResponseEvidence.model_validate_json(
            (journal / str(index) / "analysis.json").read_bytes()
        )
        value = json.loads(source.response["output"][0]["content"][0]["text"])
        assert value["unresolved"] == ["Later publication approval is outside this source phase."]
        recheck = limits.ResponseEvidence.model_validate(
            result.source_boundary["parts"][index]["analysis"]
        )
        assert recheck.request != source.request
        assert recheck.request_sha256 != source.request_sha256
        assert (
            journal / "native-source-limitations-v2" / str(index) / "scoped-validation.json"
        ).exists()


def test_a_failed_scope_recheck_stops_without_another_observation(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)
    client = ScopeClient(keep_scope=True)
    with pytest.raises(ValueError, match="unlocated source uncertainty"):
        limits.core.execute_source_request(body(), client, tmp_path / "journal")
    assert client.rechecks == 1
    assert not (tmp_path / "journal" / "final-response.json").exists()


def test_first_v2_prompt_contract_still_replays(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(requests, "MAX_DECODED_BYTES", 600)

    class LegacyClient(Client):
        def execute(self, body):
            name = body["text"]["format"]["name"]
            if name == "sourcelimitationsvalidation":
                alternate = deepcopy(body)
                alternate["text"]["format"]["name"] = "boundaryvalidation"
                alternate["text"]["format"]["schema"] = (
                    limits.BoundaryValidation.model_json_schema()
                )
                result = super().execute(alternate)
                value = json.loads(result.response["output"][0]["content"][0]["text"])
                payload = json.loads(body["input"][0]["content"][0]["text"])
                value.update(
                    known_source_limitations=[
                        {
                            "category": "unreadable_identifier",
                            "unresolved_indices": [0],
                            "regions": [
                                {"position": p["position"], "rectangle": [0, 0, 1, 1]}
                                for p in payload["assigned_partition"]["positions"]
                            ],
                            "reason": "Independently located synthetic identifying-source limitation.",
                        }
                    ],
                    all_uncertainty_accounted_for=True,
                    no_unexamined_content=True,
                    all_required_technical_relationships_verified=True,
                    no_unverified_candidate_changes=True,
                    publication_approved=False,
                )
                return evidence(body, value)
            result = super().execute(body)
            if name == "boundaryanalysis":
                value = json.loads(result.response["output"][0]["content"][0]["text"])
                value["unresolved"] = ["Synthetic identifying literal is unknown."]
                for visual in value["visuals"]:
                    visual["uncertain"] = True
                return evidence(body, value)
            return result

    original = body()
    with monkeypatch.context() as historical:
        historical.setattr(limits, "OBSERVATION_NOTE", limits.LEGACY_OBSERVATION_NOTE)
        historical.setattr(limits, "VALIDATION_NOTE", limits.LEGACY_VALIDATION_NOTE)
        result = limits.core.execute_source_request(original, LegacyClient(), tmp_path / "journal")
    assert result.source_boundary["contract_sha256"] == limits.contract(legacy=True)
    assert result.source_boundary["contract_sha256"] != limits.contract()
    assert limits.core.validate_boundary_evidence(result) == original
