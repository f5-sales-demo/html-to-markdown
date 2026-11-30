"""Rejected exclusions can enter complete admission only after bound independent relevance."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_irrelevance_exclusion import animated_capture
from test_source_review_jobs import LocalClient

from html_to_markdown.content_inventory import atomic_private
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.source_binding_context import privacy_context
from html_to_markdown.source_inputs import seal_source, verify_source
from html_to_markdown.source_review_jobs import prepare_reviews, run_reviews, verify_reviews


def contradiction_client(
    monkeypatch: pytest.MonkeyPatch,
    critic: dict[str, Any] | None = None,
    final: dict[str, Any] | None = None,
    reject_first_privacy: bool = False,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    class Client(LocalClient):
        def execute(self, body: dict[str, Any]):
            calls.append(copy.deepcopy(body))
            result = super().execute(body)
            raw = result.response
            value = json.loads(raw["output"][0]["content"][0]["text"])
            phase = body["text"]["format"]["name"]
            if phase == "relevancedecision":
                value.update(
                    disposition="exclude", reason="Editor incorrectly proposed unrelated content"
                )
            elif phase == "irrelevancevalidation":
                value.update(
                    exclusion_basis="relevant_content",
                    approved=False,
                    reason="Complete source supplies a Distributed Cloud procedure",
                    failures=["The proposed unrelated-content exclusion is wrong"],
                )
                value.update(critic or {})
            elif (
                phase == "privacydecision"
                and reject_first_privacy
                and sum(b["text"]["format"]["name"] == phase for b in calls) == 1
            ):
                value["findings"] = [
                    {
                        "finding_id": "unknown",
                        "disposition": "documentation_example",
                        "reason": "rejected test proposal",
                    }
                ]
            elif phase == "admissionvalidation":
                payload = json.loads(body["input"][0]["content"][0]["text"])
                assert payload["relevance_decision"]["disposition"] == "exclude"
                assert (
                    payload["full_source_relevance"]["decision"]["exclusion_basis"]
                    == "relevant_content"
                )
                assert (
                    payload["curation_candidate"]["source_files_sha256"]
                    == payload["candidate"]["output_sha256"]
                )
                value.update(final or {})
            raw["output"][0]["content"][0]["text"] = json.dumps(value)
            return result.model_copy(
                update={
                    "response_sha256": sha(json.dumps(raw, sort_keys=True, separators=(",", ":")))
                }
            )

    monkeypatch.setattr("html_to_markdown.source_review_jobs.CodexClient", Client)
    return calls


@pytest.mark.parametrize("animated", [False, True])
def test_relevant_contradiction_completes_full_admission_and_sealed_replay(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, animated: bool
) -> None:
    inventory = json.loads((capture / "inventory.json").read_bytes())
    inventory["binding"] = {"source": "my-f5-com", "full": True}
    inventory["completeness"]["capture"] = True
    inventory["ended_at"] = "2026-11-30T00:03:00Z"
    atomic_private(capture / "inventory.json", json_bytes(inventory))
    if animated:
        animated_capture(capture)
        inventory = json.loads((capture / "inventory.json").read_bytes())
        for media in inventory["documents"][0]["media"]:
            media["media_type"] = "image/gif"
        atomic_private(capture / "inventory.json", json_bytes(inventory))
    originals = {
        str(p.relative_to(capture)): p.read_bytes() for p in capture.rglob("*") if p.is_file()
    }
    calls = contradiction_client(monkeypatch)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert result["documents"][0]["disposition"] == "accepted" and not result["exceptions"], [
        p.read_text() for p in (review / "errors").glob("*.json")
    ]
    path = next((review / "documents").glob("*.json"))
    saved = json.loads(path.read_bytes())
    assert (
        json.loads(saved["phases"]["relevance"]["response"]["output"][0]["content"][0]["text"])[
            "disposition"
        ]
        == "exclude"
    )
    assert (
        json.loads(
            saved["phases"]["irrelevance_validation"]["response"]["output"][0]["content"][0]["text"]
        )["approved"]
        is False
    )
    assert "irrelevance_exclusion_version" not in saved and saved["full_source_relevance"]
    phases = [body["text"]["format"]["name"] for body in calls]
    assert phases.count("relevancedecision") == phases.count("irrelevancevalidation") == 1
    assert phases.count("privacydecision") == phases.count("admissionvalidation") == 1
    assert all(
        body["model"] == "gpt-6.1-sol" and body["reasoning"]["effort"] == "high" for body in calls
    )
    assert len({request_hash(body) for body in calls}) == len(calls)
    count = len(calls)
    assert verify_reviews(capture, review)["accepted_files"]
    sealed = tmp_path / "sealed"
    seal_source(capture, review, sealed)
    verify_source(sealed, sha((sealed / "source-review-receipt.json").read_bytes()))
    assert len(calls) == count
    assert {name: (capture / name).read_bytes() for name in originals} == originals
    assert saved.get("privacy_feedback", []) == []


@pytest.mark.parametrize(
    "critic",
    [
        {"exclusion_basis": "uncertain", "unresolved": ["source scope remains uncertain"]},
        {"complete_document_reviewed": False},
        {"complete_media_reviewed": False},
        {"extraction_valid": False},
        {"policy_versions_checked": False},
        {"media_coverage": []},
        {"binding_sha256": "0" * 64},
        {"privacy_history_sha256": "0" * 64},
    ],
)
def test_uncertain_incomplete_or_changed_independent_evidence_cannot_start_privacy(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, critic: dict[str, Any]
) -> None:
    animated_capture(capture)
    calls = contradiction_client(monkeypatch, critic)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert result["documents"][0]["disposition"] == "queued" and result["exceptions"]
    assert "privacydecision" not in [body["text"]["format"]["name"] for body in calls]
    assert not verify_reviews(capture, review)["accepted_files"]


@pytest.mark.parametrize(
    "field",
    [
        "relevance_valid",
        "privacy_valid",
        "technical_relationships_preserved",
        "media_valid",
        "retirement_valid",
        "extraction_valid",
    ],
)
def test_full_route_never_overrides_final_independent_failure(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    calls = contradiction_client(
        monkeypatch, final={field: False, "approved": False, "failures": ["independent rejection"]}
    )
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    phases = [body["text"]["format"]["name"] for body in calls]
    assert "privacydecision" in phases and "admissionvalidation" in phases
    assert result["documents"][0]["disposition"] == "queued" and result["exceptions"]
    assert not verify_reviews(capture, review)["accepted_files"]


def test_relevance_contradiction_cannot_buy_an_exhausted_privacy_proposal(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = contradiction_client(monkeypatch)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    run_reviews(capture, review, phase="relevance", journal=tmp_path / "journal")
    path = next((review / "documents").glob("*.json"))
    saved = json.loads(path.read_bytes())
    saved.update(
        privacy_feedback=["first rejected correction", "second rejected correction"],
        privacy_exhausted=True,
    )
    atomic_private(path, json_bytes(saved))
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    current = json.loads(path.read_bytes())
    assert result["documents"][0]["disposition"] == "queued"
    assert (
        current["privacy_feedback"] == saved["privacy_feedback"]
        and current["privacy_exhausted"] is True
    )
    assert "privacydecision" not in [body["text"]["format"]["name"] for body in calls]


@pytest.mark.parametrize(
    "field",
    ["source_binding_sha256", "evidence_response_sha256", "private_history", "schema_version"],
)
def test_changed_route_proof_cannot_replay_or_mutate_original_responses(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    calls = contradiction_client(monkeypatch)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert result["documents"][0]["disposition"] == "accepted"
    path = next((review / "documents").glob("*.json"))
    saved = json.loads(path.read_bytes())
    proof = saved["full_source_relevance"]
    if field == "private_history":
        proof[field]["privacy_feedback"] = ["invented weaker or changed history"]
    elif field == "schema_version":
        proof[field] = 2
    else:
        proof[field] = "0" * 64
    atomic_private(path, json_bytes(saved))
    original = path.read_bytes()
    count = len(calls)
    with pytest.raises(ValueError):
        verify_reviews(capture, review)
    assert path.read_bytes() == original and len(calls) == count


def test_full_source_routing_cannot_change_the_original_privacy_context() -> None:

    original = {
        "binding": {"identity": "source", "curation_policy_sha256": "a" * 64},
        "binding_sha256": "b" * 64,
        "body": "complete original",
        "media": {},
    }
    routed = {**original, "full_source_relevance": {"untrusted": "routing evidence"}}
    assert privacy_context(routed) == privacy_context(original)


@pytest.mark.parametrize("tamper", ["bytes", "link", "size"])
def test_route_history_is_bounded_and_cannot_follow_changed_or_linked_inputs(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tamper: str
) -> None:
    calls = contradiction_client(monkeypatch)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert result["documents"][0]["disposition"] == "accepted"
    record = next((review / "documents").glob("*.json"))
    original = record.read_bytes()
    proof = json.loads(original)["full_source_relevance"]
    path = review / proof["private_history"]["path"]
    if tamper == "bytes":
        path.write_bytes(b"changed private state")
    elif tamper == "link":
        target = tmp_path / "outside-private-history.json"
        target.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(target)
    else:
        monkeypatch.setattr("html_to_markdown.source_relevance_route.MAX_HISTORY_BYTES", 0)
    count = len(calls)
    with pytest.raises(ValueError):
        verify_reviews(capture, review)
    assert record.read_bytes() == original and len(calls) == count


def test_route_replays_original_private_state_after_an_allowed_privacy_correction(
    capture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = contradiction_client(monkeypatch, reject_first_privacy=True)
    review = tmp_path / "review"
    prepare_reviews(capture, review)
    run_reviews(capture, review, phase="relevance", journal=tmp_path / "journal")
    path = next((review / "documents").glob("*.json"))
    record = json.loads(path.read_bytes())
    record["privacy_feedback"] = ["prior rejected correction"]
    atomic_private(path, json_bytes(record))
    result = run_reviews(capture, review, phase="all", journal=tmp_path / "journal")
    assert result["documents"][0]["disposition"] == "accepted"
    record = json.loads(path.read_bytes())
    assert (
        len(record["privacy_feedback"]) == 2
        and record["privacy_feedback"][0] == "prior rejected correction"
    )
    proof = record["full_source_relevance"]
    private = json.loads((review / proof["private_history"]["path"]).read_bytes())
    assert private["privacy_feedback"] == ["prior rejected correction"]
    count = len(calls)
    assert verify_reviews(capture, review)["accepted_files"] and len(calls) == count
    phases = [body["text"]["format"]["name"] for body in calls]
    assert phases.count("relevancedecision") == phases.count("irrelevancevalidation") == 1
    assert phases.count("privacydecision") == 2
