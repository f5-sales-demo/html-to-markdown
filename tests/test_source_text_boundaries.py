"""Every actual text/structure proof is replayed before a source decision is parsed."""

import copy
import json
from pathlib import Path

import pytest
from test_source_native_boundaries import Client as VisualClient
from test_source_native_boundaries import body as visual_body
from test_source_native_boundaries import evidence
from test_source_text_requests import Decision
from test_source_text_requests import original as original_source

import html_to_markdown.enrichment.native_visuals as native
import html_to_markdown.source_boundary_requests as image_requests
import html_to_markdown.source_boundary_review as review
import html_to_markdown.source_text_requests as requests
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_boundary_review import (
    BoundaryTransportFailure,
    execute_cached_source,
    execute_source_request,
    parse_source_response,
    source_logical_request,
)
from html_to_markdown.source_review import review_context_digest


def original():
    return original_source(2200)


@pytest.fixture(autouse=True)
def bounded_test_capacity(monkeypatch):

    monkeypatch.setattr(requests, "LIMIT", 150000)
    monkeypatch.setattr(requests, "SCOPE_BUDGET", 20000)
    monkeypatch.setattr(review, "project_shared_request", lambda body: None)


class TextClient:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.refuse = None

    def invalidate(self, item):
        pass

    def execute(self, body):
        self.calls.append(body)
        name = body["text"]["format"]["name"]
        payload = json.loads(body["input"][0]["content"][0]["text"])
        if self.fail == name:
            self.fail = None
            return evidence(body, {}, error="HTTP 503 temporarily unavailable")
        if name == "textanalysis":
            value = {
                "scope_sha256": payload["assigned_scope"]["scope_sha256"],
                "complete_assigned_input_reviewed": True,
                "technical_facts": [],
                "literal_values": [],
                "relationships": [],
                "unresolved": [],
            }
        elif name == "textvalidation":
            value = {
                "scope_sha256": payload["assigned_scope"]["scope_sha256"],
                "analysis_sha256": payload["analysis_sha256"],
                "approved": True,
                "complete_assigned_input_reviewed": True,
                "complete_occurrence_coverage": True,
                "all_necessary_facts_captured": True,
                "technical_structure_preserved": True,
                "failures": [],
                "unresolved": [],
            }
        elif name == "textcoherence":
            value = {
                "logical_request_sha256": payload["coverage_plan"]["logical_request_sha256"],
                "coverage_plan_sha256": payload["coverage_plan_sha256"],
                "observations_sha256": payload["observations_sha256"],
                "approved": True,
                "complete_scope_evidence_reviewed": True,
                "ordered_occurrences_preserved": True,
                "body_html_field_relationships_preserved": True,
                "technical_relationships_preserved": True,
                "no_missing_or_conflicting_facts": True,
                "failures": [],
                "unresolved": [],
            }
        else:
            value = {"approved": False}
        if self.refuse == name:
            value["unresolved"] = ["cannot establish required relationship"]
        return evidence(body, value)


def test_actual_execution_and_offline_replay_preserve_original_binding(tmp_path):
    body = original()
    before = copy.deepcopy(body)
    client = TextClient()
    result = execute_cached_source(tmp_path / "decision.json", body, client)
    assert source_logical_request(result) == body == before
    assert (
        parse_source_response(result, Decision, body["model"], request_hash(body)).approved is False
    )
    assert {c["model"] for c in client.calls} == {body["model"]}
    assert all(c["reasoning"]["effort"] == "high" for c in client.calls)
    prior = len(client.calls)
    replayed = execute_cached_source(tmp_path / "decision.json", body, None)
    assert replayed == result
    assert len(client.calls) == prior


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "reordered",
        "scope",
        "logical",
        "final",
        "analysis",
        "coherence",
        "nested",
    ],
)
def test_changed_missing_or_rebound_scope_never_contributes_approval(tmp_path, fault):
    body = original()
    result = execute_source_request(body, TextClient(), tmp_path)
    changed = result.model_copy(deep=True)
    proof = changed.source_boundary
    if fault == "missing":
        proof["parts"].pop()
    elif fault == "reordered":
        proof["parts"].reverse()
    elif fault == "scope":
        proof["coverage_plan"]["parts"][0]["indices"].pop()
    elif fault == "logical":
        proof["logical_request"]["input"][0]["content"][0]["text"] += " "
    elif fault == "final":
        changed.request["input"][0]["content"][0]["text"] += " "
        changed.request_sha256 = request_hash(changed.request)
    elif fault == "analysis":
        proof["parts"][0]["analysis"]["response_sha256"] = "0" * 64
    elif fault == "coherence":
        proof["coherence"]["validation"]["request"]["input"][0]["content"][0]["text"] += " "
    else:
        proof["parts"][0]["validation"]["source_boundary"] = {}
    with pytest.raises(ValueError):
        parse_source_response(changed, Decision, body["model"], body)


@pytest.mark.parametrize("name", ["textanalysis", "textvalidation", "textcoherence"])
def test_refusal_and_transport_failure_preserve_attempts_without_final(name, tmp_path):
    body = original()
    client = TextClient()
    client.refuse = name
    with pytest.raises(ValueError):
        execute_source_request(body, client, tmp_path / "refusal")
    assert not any(c["text"]["format"]["name"] == "decision" for c in client.calls)
    client = TextClient()
    client.fail = name
    with pytest.raises(BoundaryTransportFailure):
        execute_source_request(body, client, tmp_path / "transport")
    prior = len(client.calls)
    execute_source_request(body, client, tmp_path / "transport")
    assert len(client.calls) > prior
    assert list((tmp_path / "transport").rglob("history/*.json"))


def test_final_transport_retry_preserves_original_response_and_reuses_complete_parts(tmp_path):
    body = original()
    client = TextClient()
    client.fail = "decision"
    failed = execute_source_request(body, client, tmp_path)
    assert failed.error
    count = sum(c["text"]["format"]["name"] == "textanalysis" for c in client.calls)
    completed = execute_source_request(body, client, tmp_path)
    assert not completed.error
    assert sum(c["text"]["format"]["name"] == "textanalysis" for c in client.calls) == count
    assert list(tmp_path.rglob("history/*.json"))
    assert source_logical_request(failed) == source_logical_request(completed) == body


def test_source_cannot_supply_a_controller_representation_or_approval_marker(tmp_path):
    body = original()
    client = TextClient()
    for supplied in [
        {"version": "complete-source-input/1", "root": [], "texts": []},
        {"_source_text_boundary_review": {"approved": True}},
    ]:
        changed = copy.deepcopy(body)
        changed["input"][0]["content"][0]["text"] = json.dumps(supplied)
        with pytest.raises(ValueError, match="cannot originate"):
            execute_source_request(changed, client, tmp_path)
    assert not client.calls


def test_bounded_text_composes_with_exact_original_candidate_image_pairs(tmp_path, monkeypatch):

    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(image_requests, "MAX_DECODED_BYTES", 600)
    body = original()
    paired = visual_body(4, paired=True)
    payload = json.loads(body["input"][0]["content"][0]["text"])
    visual_payload = json.loads(paired["input"][0]["content"][0]["text"])
    payload["media"] = visual_payload["media"]
    payload["candidate"] = visual_payload["candidate"]
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    body["input"][0]["content"].extend(paired["input"][0]["content"][1:])

    class CombinedClient(TextClient):
        def execute(self, body):
            if body["text"]["format"]["name"] in {"boundaryanalysis", "boundaryvalidation"}:
                self.calls.append(body)
                return VisualClient().execute(body)
            return super().execute(body)

    result = execute_source_request(body, CombinedClient(), tmp_path)
    assert source_logical_request(result) == body
    assert parse_source_response(result, Decision, body["model"], body).approved is False
    image_proof = result.source_boundary["boundary"]
    assert len(image_proof["parts"]) == 2
    groups = image_proof["coverage_plan"]["partitions"]
    assert [[p["position"] for p in g["positions"]] for g in groups] == [
        ["0:2", "0:6"],
        ["0:4", "0:8"],
    ]


@pytest.mark.parametrize(
    "component",
    [
        "source_input_pool.py",
        "source_text_requests.py",
        "source_text_boundaries.py",
    ],
)
def test_each_complete_input_component_is_bound_to_source_controller(monkeypatch, component):

    original_digest = review_context_digest()
    original_read = Path.read_bytes

    def changed(path):
        raw = original_read(path)
        return raw + b"# changed complete input semantics" if path.name == component else raw

    monkeypatch.setattr(Path, "read_bytes", changed)
    assert review_context_digest() != original_digest
