"""Current independent checks cannot renew editors or accept divergent proposals."""

import json

import pytest
from test_source_existing_context import prepared
from test_source_existing_selection import history, seal
from test_source_review_jobs import LocalClient

from html_to_markdown import source_existing_validation as review
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.contracts import ResponseEvidence
from html_to_markdown.enrichment.gates import request_hash
from html_to_markdown.models import PageMetadata
from html_to_markdown.render import serialize_document
from html_to_markdown.source_existing_selection import prepare_source_selection


class IndependentClient(LocalClient):
    def __init__(self, *, failure=None):
        self.calls = []
        self.failure = failure
        self.invalidated = []

    def invalidate(self, evidence):
        self.invalidated.append(evidence)

    def execute(self, body):
        self.calls.append(body)
        payload = json.loads(body["input"][0]["content"][0]["text"])
        phase = body["text"]["format"]["name"]
        assert body["model"] == "gpt-6.1-sol"
        assert body["reasoning"]["effort"] == "high"
        assert not body.get("tools")
        if phase == "finalclassification":
            value = {
                "identity": payload["source"]["identity"],
                "binding_sha256": payload["source"]["binding_sha256"],
                "candidate_sha256": payload["candidate_sha256"],
                "findings": [
                    {
                        "finding_id": finding["id"],
                        "disposition": "unresolved"
                        if self.failure == "final_unresolved"
                        else "documentation_example",
                        "reason": "The candidate matches a synthetic documentation example.",
                    }
                    for finding in payload["candidate"]["findings"]
                ],
            }
            if self.failure == "final_wrong_binding":
                value["binding_sha256"] = "f" * 64
        elif phase == "sourceledgerresolution":
            valid = [
                r for r in payload["candidates"] if r["disposition"] == "independently_validated"
            ]
            selected = valid[-1]["record_sha256"] if valid else None
            value = {
                "identity": payload["identity"],
                "binding_sha256": payload["binding_sha256"],
                "selected_record_sha256": selected,
                "complete_evidence_reviewed": True,
                "dispositions": [
                    {
                        "record_sha256": row["record_sha256"],
                        "disposition": "select"
                        if row["record_sha256"] == selected
                        else "equivalent_validated"
                        if row in valid
                        else "reject",
                        "reason": "Current complete independent validation passed"
                        if row in valid
                        else "Original input failed its complete source guard",
                    }
                    for row in payload["candidates"]
                ],
                "unresolved": [],
            }
            if self.failure == "selection_coverage":
                value["dispositions"].pop()
        else:
            evidence = super().execute(body)
            value = json.loads(evidence.response["output"][0]["content"][0]["text"])
            if phase == "admissionvalidation":
                assert payload["existing_source_proposal"]["new_editor_allowances"] == 0
                original = payload["original_privacy_decision"]["binding_sha256"]
                assert original != payload["binding_sha256"]
                assert payload["existing_source_proposal"]["original_binding_sha256"] == original
                assert "curation_candidate" in payload
                value["approved_safe_findings"] = [
                    finding["id"] for finding in payload["candidate"]["findings"]
                ]
                if self.failure in {
                    "privacy_valid",
                    "media_valid",
                    "retirement_valid",
                    "technical_relationships_preserved",
                    "complete_document_reviewed",
                    "complete_media_reviewed",
                    "extraction_valid",
                }:
                    value[self.failure] = False
                    value["approved"] = False
                    value["failures"] = ["Independent current check failed"]
        response = {
            "status": "completed",
            "model": body["model"],
            "output": [{"content": [{"type": "output_text", "text": json.dumps(value)}]}],
        }
        return ResponseEvidence(
            request_sha256=request_hash(body),
            response_sha256=sha(json.dumps(response, sort_keys=True, separators=(",", ":"))),
            model=body["model"],
            reasoning="high",
            prompt_version=body["instructions"].rsplit("Prompt version: ", 1)[-1].strip(),
            request=body,
            response=response,
            error=None,
            transport="codex_litellm",
            runtime_version="test",
        )


def test_current_validation_selects_only_a_completed_original_and_replays_read_only(
    capture, tmp_path
):
    journal, current, original, root = seal(capture, tmp_path, second=True)
    originals = {p: p.read_bytes() for p in [current, *root.glob("*.json")]}
    output = tmp_path / "validation"
    client = IndependentClient()
    result = review.review_source_selection(journal, output, client)
    assert result["new_editor_allowances"] == 0
    assert result["admission_approved"] is False
    assert len(result["results"]) == 2
    assert all(r["editor_corrections_consumed"] == 2 for r in result["results"])
    assert [b["text"]["format"]["name"] for b in client.calls].count("privacydecision") == 0
    assert all(p.read_bytes() == raw for p, raw in originals.items())
    files = {p: sha(p.read_bytes()) for p in output.rglob("*") if p.is_file()}
    assert review.review_source_selection(journal, output) == result
    assert files == {p: sha(p.read_bytes()) for p in output.rglob("*") if p.is_file()}
    assert not (output / "reviewed").exists()
    assert original.exists()


@pytest.mark.parametrize(
    "failure",
    [
        "privacy_valid",
        "media_valid",
        "retirement_valid",
        "technical_relationships_preserved",
        "complete_document_reviewed",
        "complete_media_reviewed",
        "extraction_valid",
        "selection_coverage",
    ],
)
def test_failed_complete_checks_leave_current_records_and_allowances_unchanged(
    capture, tmp_path, failure
):
    journal, current, original, _ = seal(capture, tmp_path)
    before = current.read_bytes(), original.read_bytes()
    client = IndependentClient(failure=failure)
    with pytest.raises(ValueError, match="selection|histories|validation"):
        review.review_source_selection(journal, tmp_path / "validation", client)
    assert (current.read_bytes(), original.read_bytes()) == before
    assert all(b["text"]["format"]["name"] != "privacydecision" for b in client.calls)
    assert client.invalidated


def test_missing_selected_evidence_cannot_be_repaired_by_offline_replay(capture, tmp_path):
    journal, current, original, _ = seal(capture, tmp_path)
    output = tmp_path / "validation"
    result = review.review_source_selection(journal, output, IndependentClient())
    selected = result["selected_record_sha256"]
    evidence = next((output / journal.stem / selected / "validation").glob("*.json"))
    evidence.unlink()
    before = {p: sha(p.read_bytes()) for p in output.rglob("*") if p.is_file()}
    with pytest.raises(ValueError):
        review.review_source_selection(journal, output)
    assert before == {p: sha(p.read_bytes()) for p in output.rglob("*") if p.is_file()}
    assert current.exists() and original.exists()


def test_distinct_currently_validated_outputs_cannot_be_chosen_by_hash_order(capture, tmp_path):
    journal, _, _, _ = seal(capture, tmp_path, second=True)
    inputs = review.verify_source_selection(journal)
    strongest = [r for r in inputs["candidates"] if r["strongest"]]
    results = [
        {
            "record_sha256": row["record_sha256"],
            "disposition": "independently_validated",
            "candidate_sha256": str(index) * 64,
        }
        for index, row in enumerate(strongest)
    ]
    body = review.selector_request(journal.stem, inputs, results)
    ev = IndependentClient().execute(body)
    value = review.parse_source_response(ev, review.SourceLedgerResolution, "gpt-6.1-sol", body)
    with pytest.raises(ValueError, match="complete independent selection"):
        review.check_selection(value, body, results)


def prepare_source_with_final_findings(capture, tmp_path):
    inventory_path = capture / "inventory.json"
    inventory = json.loads(inventory_path.read_bytes())
    item = inventory["documents"][0]
    body = "# Configure service\n\nRun the documented check.\n\nSite name: SOURCE_SITE_A.\n"
    article = serialize_document(PageMetadata.model_validate(item["metadata"]), body).encode()
    (capture / item["article_path"]).write_bytes(article)
    item["article_sha256"] = sha(article)
    inventory_path.write_bytes(json_bytes(inventory))
    current, original, saved, context = prepared(capture, tmp_path)
    evidence = saved["phases"]["privacy"]
    value = json.loads(evidence["response"]["output"][0]["content"][0]["text"])
    marker = "SOURCE_SITE_A"
    replacement = "00000000-0000-4000-8000-000000000001"
    start = context["body"].index(marker)
    value["values"] = [{"source_sha256": sha(marker), "replacement": replacement}]
    value["text_changes"] = [
        {
            "field": "body",
            "start": start,
            "end": start + len(marker),
            "source_sha256": sha(marker),
            "replacement": replacement,
            "reason": "Use a synthetic documentation example.",
        }
    ]
    evidence["response"]["output"][0]["content"][0]["text"] = json.dumps(value)
    evidence["response_sha256"] = sha(
        json.dumps(evidence["response"], sort_keys=True, separators=(",", ":"))
    )
    original.write_bytes(json_bytes(saved))
    preserved = original.read_bytes()
    root = tmp_path / "history"
    history(original, root)
    journal = prepare_source_selection(
        capture, current, sha(current.read_bytes()), [root], tmp_path / "selection"
    )
    return original, preserved, saved["binding_sha256"], journal


@pytest.mark.parametrize("failure", [None, "final_unresolved", "final_wrong_binding"])
def test_final_classification_uses_original_binding_before_current_validation(
    capture, tmp_path, failure
):
    original, preserved, original_binding, journal = prepare_source_with_final_findings(
        capture, tmp_path
    )
    client = IndependentClient(failure=failure)
    output = tmp_path / "validation"
    if failure is None:
        result = review.review_source_selection(journal, output, client)
        assert result["selected_record_sha256"] == sha(preserved)
        assert not result["admission_approved"] and not result["new_editor_allowances"]
        assert review.review_source_selection(journal, output) == result
    else:
        with pytest.raises(ValueError, match="complete independent selection"):
            review.review_source_selection(journal, output, client)
    calls = {b["text"]["format"]["name"]: b for b in client.calls}
    assert "privacydecision" not in calls
    final_source = json.loads(calls["finalclassification"]["input"][0]["content"][0]["text"])
    assert final_source["source"]["binding_sha256"] == original_binding
    if failure is None:
        admission = json.loads(calls["admissionvalidation"]["input"][0]["content"][0]["text"])
        assert admission["binding_sha256"] != original_binding
    else:
        assert "admissionvalidation" not in calls
    assert original.read_bytes() == preserved
