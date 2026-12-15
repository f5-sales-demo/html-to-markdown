"""Original coordinates must survive only declared, independently checked edits."""

from copy import deepcopy

import pytest
from test_retirement_media_pipeline import prepared

from html_to_markdown.curation import blocks
from html_to_markdown.curation_fact_projection import fact_span, projected_fact, verify_witnesses
from html_to_markdown.curation_renewal import TOPICS, compile_proposal, proposal_context
from html_to_markdown.curation_renewal_review import candidate_fact_blocks


def nested_image():
    original, proposal, raw, digest = prepared()
    body = f"# Procedure\n\n1. Retain port 8443 and Kubernetes 1.23.\n\n    ![Current controls](assets/{digest}.png)\n\n2. Verify healthy status.\n"
    context = proposal_context(
        original["metadata"],
        body,
        original["media"],
        original["source_files_sha256"],
        original["policy_sha256"],
    )
    proposal["binding_sha256"] = context["binding_sha256"]
    candidate = compile_proposal(context, proposal, {digest: raw})
    return context, candidate, digest


def test_nested_image_keeps_complete_parent_context_and_actual_asset_reference():
    context, candidate, digest = nested_image()
    source = next(
        b for b in context["blocks"] if b["kind"] == "paragraph" and "assets/" in b["text"]
    )
    output = candidate["media_transforms"][digest]["output_sha256"]
    expected = source["text"].replace(digest, output)
    assert projected_fact(context, candidate, source) == expected
    assert any(b["text"] == expected for b in candidate_fact_blocks(candidate["body"]))
    before = deepcopy((context, candidate))
    assert projected_fact(context, candidate, source) == expected
    assert (context, candidate) == before


def test_compound_list_fact_accounts_for_exact_retired_child_removal():
    original, _, _, _ = prepared()
    body = "# Procedure\n\n- Retain port 8443.\n\n  Retired child procedure.\n\n  Verify healthy within 30 seconds.\n"
    context = proposal_context(original["metadata"], body, {}, "a" * 64, original["policy_sha256"])
    retired = next(
        b
        for b in context["blocks"]
        if b["kind"] == "paragraph" and b["text"].strip() == "Retired child procedure."
    )
    decision = {
        "identity": context["identity"],
        "binding_sha256": context["binding_sha256"],
        "unresolved": [],
        "topics": [
            {
                "topic": topic,
                "disposition": "keep",
                "reason": "Keep the current prerequisites.",
                "media": [],
                "reference_edits": [],
                "removals": [
                    {
                        "address": retired["address"],
                        "source_sha256": retired["sha256"],
                        "reason": "Only this child is retired.",
                    }
                ]
                if topic == TOPICS[0]
                else [],
            }
            for topic in TOPICS
        ],
    }
    candidate = compile_proposal(context, decision)
    parent = next(b for b in context["blocks"] if b["kind"] == "list_item")
    projected = projected_fact(context, candidate, parent)
    assert "Retired child procedure." not in projected
    assert "Retain port 8443." in projected and "Verify healthy within 30 seconds." in projected
    witness = next(b for b in blocks(candidate["body"]) if b.kind == "list_item")
    verify_witnesses(context, candidate, parent, [{"start": witness.start, "end": witness.end}])
    assert fact_span(context, candidate, retired) is None


def test_identical_text_elsewhere_cannot_witness_a_different_occurrence():
    original, _, _, _ = prepared()
    body = "# Procedure\n\nRetain port 8443.\n\nRetain port 8443.\n"
    context = proposal_context(original["metadata"], body, {}, "a" * 64, original["policy_sha256"])
    decision = {
        "identity": context["identity"],
        "binding_sha256": context["binding_sha256"],
        "unresolved": [],
        "topics": [
            {
                "topic": topic,
                "disposition": "keep",
                "reason": "Current content.",
                "media": [],
                "reference_edits": [],
                "removals": [],
            }
            for topic in TOPICS
        ],
    }
    candidate = compile_proposal(context, decision)
    source = next(b for b in context["blocks"] if b["kind"] == "paragraph")
    paragraphs = [b for b in blocks(candidate["body"]) if b.kind == "paragraph"]
    assert paragraphs[0].text == paragraphs[1].text
    with pytest.raises(ValueError, match="different source occurrence"):
        verify_witnesses(
            context, candidate, source, [{"start": paragraphs[1].start, "end": paragraphs[1].end}]
        )


@pytest.mark.parametrize("mutation", ["input", "output", "digest", "body", "source"])
def test_changed_stage_or_original_source_rejects(mutation):
    context, candidate, _ = nested_image()
    source = next(
        b for b in context["blocks"] if b["kind"] == "paragraph" and "assets/" in b["text"]
    )
    if mutation == "input":
        candidate["stages"][0]["input_body"] += "Changed."
    elif mutation == "output":
        candidate["stages"][0]["output_body"] += "Changed."
    elif mutation == "digest":
        candidate["stages"][0]["document"]["input_sha256"] = "f" * 64
    elif mutation == "body":
        candidate["body"] += "Changed."
    else:
        source["sha256"] = "f" * 64
    with pytest.raises(ValueError):
        projected_fact(context, candidate, source)


def test_media_relocation_cannot_change_an_inline_protected_payload():
    original, proposal, raw, digest = prepared()
    body = original["body"] + f"\nKeep `![literal](assets/{digest}.png)` exactly.\n"
    context = proposal_context(
        original["metadata"],
        body,
        original["media"],
        original["source_files_sha256"],
        original["policy_sha256"],
    )
    proposal["binding_sha256"] = context["binding_sha256"]
    candidate = compile_proposal(context, proposal, {digest: raw})
    source = next(b for b in context["blocks"] if b["kind"] == "paragraph")
    with pytest.raises(ValueError, match="protected payload"):
        projected_fact(context, candidate, source)
