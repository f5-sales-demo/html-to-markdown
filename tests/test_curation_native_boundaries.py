"""Native curation coverage, original histories, and exact replay are independent gates."""

from __future__ import annotations

import json

import pytest
from test_source_native_boundaries import Client as BoundaryClient
from test_source_native_boundaries import evidence, image_content

import html_to_markdown.enrichment.native_visuals as native
import html_to_markdown.source_boundary_requests as boundaries
from html_to_markdown.curation import json_bytes, load_curation_policy
from html_to_markdown.curation_input_capacity import request_payload
from html_to_markdown.curation_input_pool import canonical, pack
from html_to_markdown.curation_model_evidence import execute
from html_to_markdown.curation_renewal import TOPICS, Proposal, compile_proposal, proposal_context
from html_to_markdown.curation_renewal_jobs import run_renewal
from html_to_markdown.curation_renewal_review import (
    ReviewCapacityRequired,
    fit_complete_curation,
    review_request,
)
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.contracts import EDITOR_MODEL
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.errors import TransportFailure
from html_to_markdown.source_boundary_review import parse_source_response, source_logical_request


def inputs():
    original_ids = [sha("original-" + str(i)) for i in range(2)]
    current_ids = [sha("privacy-" + str(i)) for i in range(2)]
    original = "# Procedure\n\nRetain the prerequisite and command order.\n\n" + "\n".join(
        "![source](assets/" + key + ")" for key in original_ids
    )
    body = original
    for old, new in zip(original_ids, current_ids, strict=True):
        body = body.replace(old, new)
    media = {key: {"frame_count": 1, "frames": [{"frame": 0}]} for key in current_ids}
    evidence_data = {
        "original": {
            "body": original,
            "media": {key: {"frame_count": 1, "frames": [{"frame": 0}]} for key in original_ids},
        },
        "privacy_candidate": {
            "body": body,
            "media": media,
            "media_transforms": {
                old: {"output_sha256": new}
                for old, new in zip(original_ids, current_ids, strict=True)
            },
        },
    }
    context = proposal_context(
        {"sourceId": "community-f5-com", "url": "https://community.f5.com/t/65170"},
        body,
        media,
        sha("complete-test-inputs"),
        load_curation_policy().sha256,
        evidence_data,
    )
    visual = []
    for index, key in enumerate(original_ids + current_ids):
        visual.extend([{"type": "input_text", "text": "media/" + key + "/0"}, image_content(index)])
    return context, visual


@pytest.fixture
def bounded(monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 600)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 600)


class Client(BoundaryClient):
    def execute(self, body):
        name = body["text"]["format"]["name"]
        if name in {"boundaryanalysis", "boundaryvalidation"}:
            return super().execute(body)
        self.calls.append(body)
        payload = request_payload(body)
        value = {
            "identity": payload["identity"],
            "binding_sha256": payload["binding_sha256"],
            "unresolved": [],
            "topics": [
                {
                    "topic": topic,
                    "disposition": "keep",
                    "reason": "Complete independent procedure remains current; no retired step dependency.",
                    "removals": [],
                    "reference_edits": [],
                    "media": [
                        {
                            "sha256": key,
                            "disposition": "keep",
                            "reason": "Retain the exact useful source state.",
                            "masks": [],
                        }
                        for key in payload["media"]
                    ],
                }
                for topic in TOPICS
            ],
        }
        return evidence(body, value)


def test_actual_editor_uses_complete_part_coverage_and_final_response(bounded, tmp_path):
    context, visual = inputs()
    body = review_request(context, visual)
    client = Client()
    result = execute(tmp_path / "editor.json", body, client)
    assert result.request_sha256 != request_hash(body)
    assert source_logical_request(result) == body
    assert len(result.source_boundary["parts"]) == 2
    parsed = parse_source_response(result, Proposal, EDITOR_MODEL, request_hash(body))
    assert parsed.binding_sha256 == context["binding_sha256"]
    assert parsed.unresolved == []
    assert [c["text"]["format"]["name"] for c in client.calls] == [
        "boundaryanalysis",
        "boundaryvalidation",
        "boundaryanalysis",
        "boundaryvalidation",
        "proposal",
    ]
    first = set(
        result.source_boundary["coverage_plan"]["partitions"][0]["positions"][i]["position"]
        for i in range(2)
    )
    assert first == {"0:2", "0:6"}
    assert parsed.topics[0].media[0].sha256 in context["media"]


def test_complete_aggregate_replays_without_any_client(bounded, tmp_path):
    context, visual = inputs()
    body = review_request(context, visual)
    original = execute(tmp_path / "editor.json", body, Client())
    replayed = execute(tmp_path / "editor.json", body, None)
    assert replayed == original
    assert (
        parse_source_response(replayed, Proposal, EDITOR_MODEL, request_hash(body)).binding_sha256
        == context["binding_sha256"]
    )


def test_missing_leaf_cannot_replay_or_invoke_model(bounded, tmp_path):
    context, visual = inputs()
    body = review_request(context, visual)
    result = execute(tmp_path / "editor.json", body, Client())
    changed = result.model_copy(deep=True)
    changed.source_boundary["parts"].pop()
    (tmp_path / "editor.json").write_text(changed.model_dump_json())
    with pytest.raises(ValueError, match="coverage changed"):
        execute(tmp_path / "editor.json", body, None)


def test_changed_native_pixels_reject_saved_aggregate(bounded, tmp_path):
    context, visual = inputs()
    body = review_request(context, visual)
    result = execute(tmp_path / "editor.json", body, Client())
    changed = result.model_copy(deep=True)
    changed.source_boundary["logical_request"]["input"][0]["content"][2] = image_content(21)
    with pytest.raises(ValueError):
        parse_source_response(changed, Proposal, EDITOR_MODEL, request_hash(body))


def test_transient_part_failure_preserves_original_editor_budget(bounded, tmp_path):
    context, visual = inputs()
    client = Client()
    client.fail_once = "boundaryvalidation"
    with pytest.raises(TransportFailure):
        run_renewal(context, visual, tmp_path, client)
    directory = tmp_path / context["binding_sha256"]
    state = json.loads((directory / "state.json").read_bytes())
    assert state["attempt"] == 0 and state["feedback"] == [] and state["retryable"]
    assert not (directory / "attempt-000/editor.json").exists()
    assert list((directory / "attempt-000/native-boundaries").glob("**/analysis.json"))
    assert list((directory / "attempt-000/native-boundaries").glob("**/validation.json"))
    assert not (directory / "validated.json").exists()


def test_original_frame_missing_is_a_pre_inference_failure(bounded):
    context, visual = inputs()
    visual = visual[2:]
    with pytest.raises(ValueError, match="placement coverage"):
        boundaries.boundary_plan(review_request(context, visual, legacy_capacity=True))


def test_extra_frame_cannot_be_used_as_a_retirement_derivative(bounded):
    context, visual = inputs()
    visual.append(image_content(40))
    body = review_request(context, visual, legacy_capacity=True)
    with pytest.raises(ValueError, match="retirement frame placement"):
        boundaries.boundary_plan(body)


def test_altered_original_candidate_mapping_is_rejected(bounded):
    context, visual = inputs()
    context["evidence"]["privacy_candidate"]["media_transforms"].pop(
        next(iter(context["evidence"]["privacy_candidate"]["media_transforms"]))
    )
    with pytest.raises(ValueError, match="relationships changed"):
        review_request(context, visual)


def test_frame_count_mismatch_is_rejected(bounded):
    context, visual = inputs()
    next(iter(context["media"].values()))["frame_count"] = 2
    with pytest.raises(ValueError, match="frame count changed"):
        review_request(context, visual)


def test_validator_requires_each_actual_phase_check(bounded):
    context, visual = inputs()
    body = review_request(context, visual)
    body["text"]["format"]["name"] = "renewalvalidation"
    assert boundaries.phase_checks(body) == [
        "privacy_valid",
        "retirement_valid",
        "media_valid",
        "technical_relationships_preserved",
    ]


def test_normal_small_editor_stays_exact():
    context, visual = inputs()
    assert review_request(context, visual) == review_request(context, visual, legacy_capacity=True)
    assert boundaries.boundary_plan(review_request(context, visual)) is None


def test_partition_identity_covers_complete_unchanged_text(bounded):
    context, visual = inputs()
    body = review_request(context, visual)
    plan = boundaries.boundary_plan(body)
    assigned = boundaries.partition_request(body, plan, plan["partitions"][0])
    data = request_payload(assigned)
    text = "\n".join(
        content["text"]
        for item in data["complete_original_phase_text"]
        for content in item["content"]
        if content["type"] == "input_text"
    )
    assert (
        request_payload({"input": data["complete_original_phase_text"]})["body"] == context["body"]
    )
    assert "Retain the prerequisite and command order." in text
    assert data["complete_coverage_plan"] == plan
    assert native.native_visual_view(assigned)[0]


def test_indexed_final_cannot_claim_acceptance_without_native_proof(bounded):

    context, visual = inputs()
    body = review_request(context, visual)
    plan = boundaries.boundary_plan(body)
    actual = boundaries.final_request(body, plan, [])
    actual["input"][0]["content"][0]["text"] = canonical(pack(request_payload(actual))).decode()
    response = evidence(
        actual,
        {
            "identity": context["identity"],
            "binding_sha256": context["binding_sha256"],
            "topics": [],
            "unresolved": [],
        },
    )
    with pytest.raises(ValueError, match="missing its complete boundary evidence"):
        parse_source_response(response, Proposal, EDITOR_MODEL, request_hash(actual))


def test_complete_descriptions_do_not_waive_failed_candidate_phase(bounded, tmp_path):
    class FailedPrivacy(Client):
        def execute(self, body):
            result = super().execute(body)
            if body["text"]["format"]["name"] == "boundaryvalidation":
                value = json.loads(result.response["output"][0]["content"][0]["text"])
                value["assigned_phase_checks"][0].update(
                    passed=False, reason="Candidate removed a necessary empty-field source state."
                )
                return evidence(body, value)
            return result

    context, visual = inputs()
    body = review_request(context, visual)
    body["text"]["format"]["name"] = "renewalvalidation"
    client = FailedPrivacy()
    with pytest.raises(ValueError, match="necessary empty-field source state"):
        execute(tmp_path / "validator.json", body, client)
    assert all(call["text"]["format"]["name"] != "renewalvalidation" for call in client.calls)
    assert not (tmp_path / "validator.json").exists()
    assert list((tmp_path / "native-boundaries").glob("**/history/*.json"))


def test_unreferenced_native_media_cannot_disappear(bounded):
    context, visual = inputs()
    context["body"] = context["body"].split("![source]")[0]
    with pytest.raises(ValueError, match="no bound original/current article placement"):
        review_request(context, visual)


def test_retirement_derivative_stays_with_original_and_privacy_frame(bounded, monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 900)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 900)
    context, visual = inputs()
    body = review_request(context, visual, legacy_capacity=True)
    payload = request_payload(body)
    source = next(iter(context["media"]))
    target = sha("retirement-output")
    payload["candidate"] = {
        "media_transforms": {
            source: {
                "output_sha256": target,
                "specification": {"source_sha256": source, "output_sha256": target},
            }
        }
    }
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    body["input"][0]["content"].extend(
        [
            {"type": "input_text", "text": "retirement-media/" + source + "/" + target + "/0"},
            image_content(41),
        ]
    )
    plan = boundaries.boundary_plan(body)
    assert len(plan["positions"]) == 5
    assert [len(part["positions"]) for part in plan["partitions"]] == [3, 2]
    assert {p["position"] for p in plan["partitions"][0]["positions"]} == {"0:2", "0:6", "0:10"}


def test_actual_planner_preserves_source_privacy_and_final_frame_family(bounded, monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 900)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 900)
    context, visual = inputs()
    body = review_request(context, visual, legacy_capacity=True)
    payload = {
        "source": context,
        "reviewed_proposal": {"candidate": {"media_transforms": {}}},
        "candidate": {"disposition": "keep", "body": context["body"], "media": context["media"]},
    }
    body["text"]["format"]["name"] = "plannervalidation"
    body["input"][0]["content"][0]["text"] = json.dumps(payload)
    body["input"][0]["content"].extend(visual[4:])
    plan = boundaries.boundary_plan(body)
    assert len(plan["positions"]) == 6
    assert [len(part["positions"]) for part in plan["partitions"]] == [3, 3]
    assert {p["position"] for p in plan["partitions"][0]["positions"]} == {"0:2", "0:6", "0:10"}
    assert "retirement_valid" in boundaries.phase_checks(body)


def test_over_capacity_compared_family_grants_no_editor_allowance(bounded, monkeypatch, tmp_path):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 400)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 400)
    context, visual = inputs()
    client = Client()
    with pytest.raises(ReviewCapacityRequired, match="compared pair exceeds"):
        run_renewal(context, visual, tmp_path, client)
    state = json.loads((tmp_path / context["binding_sha256"] / "state.json").read_bytes())
    assert state["attempt"] == 0 and state["feedback"] == []
    assert not state["retryable"]
    assert not client.calls


def _multiple_mask_request():
    context, visual = inputs()
    body = review_request(context, visual, legacy_capacity=True)
    sources = sorted(context["media"], reverse=True)
    transforms = {
        source: {
            "output_sha256": sha("retirement-" + source),
            "specification": {
                "source_sha256": source,
                "output_sha256": sha("retirement-" + source),
            },
        }
        for source in sources
    }
    candidate = {"media_transforms": transforms}
    payload = request_payload(body)
    payload["candidate"] = candidate
    body["text"]["format"]["name"] = "renewalvalidation"
    body["input"][0]["content"][0]["text"] = json.dumps(payload, sort_keys=True)
    body["input"][0]["content"].extend([image_content(43), image_content(44)])
    return body, candidate


def test_multiple_masks_ignore_serialized_dictionary_order(monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 1200)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 1200)
    body, candidate = _multiple_mask_request()
    fit_complete_curation(body, candidate)
    plan = boundaries.boundary_plan(body)
    assert [len(p["positions"]) for p in plan["partitions"]] == [3, 3]
    source = request_payload(body)["evidence"]["privacy_candidate"]["media_transforms"]
    original_first = (
        request_payload(body)["evidence"]["original"]["body"].split("assets/")[1].split(")")[0]
    )
    current_first = source[original_first]["output_sha256"]
    raw_order = list(candidate["media_transforms"])
    expected = "0:10" if raw_order[0] == current_first else "0:12"
    assert plan["partitions"][0]["positions"][-1]["position"] == expected


def test_retirement_label_target_tampering_is_rejected(monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 1200)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 1200)
    body, candidate = _multiple_mask_request()
    fit_complete_curation(body, candidate)
    content = body["input"][0]["content"]
    marker = next(v for v in content if v.get("text", "").startswith("retirement-media/"))
    source = marker["text"].split("/")[1]
    marker["text"] = "retirement-media/" + source + "/" + sha("wrong output") + "/0"
    with pytest.raises(ValueError, match="label or source/output guard"):
        boundaries.boundary_plan(body)


def test_small_mask_requests_retain_exact_legacy_body():
    body, candidate = _multiple_mask_request()
    original = json.dumps(body, sort_keys=True)
    fit_complete_curation(body, candidate)
    assert json.dumps(body, sort_keys=True) == original


def test_ordinary_candidate_builder_preserves_multiple_mask_frame_labels(monkeypatch):
    monkeypatch.setattr(native, "MAX_DECODED_BYTES", 1200)
    monkeypatch.setattr(boundaries, "MAX_DECODED_BYTES", 1200)
    context, visual = inputs()
    editor = Client().execute(review_request(context, visual, legacy_capacity=True))
    proposal = parse_source_response(editor, Proposal, EDITOR_MODEL, editor.request_sha256)
    candidate = compile_proposal(context, proposal.model_dump())
    sources = sorted(context["media"], reverse=True)
    candidate["media_transforms"] = {
        source: {
            "output_sha256": sha("retirement-" + source),
            "specification": {
                "source_sha256": source,
                "output_sha256": sha("retirement-" + source),
            },
        }
        for source in sources
    }
    candidate["output_sha256"] = sha(
        json_bytes({k: v for k, v in candidate.items() if k != "output_sha256"})
    )
    body = review_request(context, visual + [image_content(43), image_content(44)], candidate)
    plan = boundaries.boundary_plan(body)
    assert [len(part["positions"]) for part in plan["partitions"]] == [3, 3]
    assert (
        len(
            [
                v
                for v in body["input"][0]["content"]
                if v.get("text", "").startswith("retirement-media/")
            ]
        )
        == 2
    )
