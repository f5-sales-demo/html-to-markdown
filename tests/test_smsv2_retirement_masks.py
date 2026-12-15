"""Unapproved Fleet masks preserve every unrelated pixel and source fact."""

import io
from copy import deepcopy

import pytest
from PIL import Image
from test_shared_retirement_masks import source_and_proposal

from html_to_markdown.curation_existing_validation import _qualified_compilation_failure
from html_to_markdown.curation_media import replay_mask
from html_to_markdown.curation_renewal import Proposal, compile_proposal
from html_to_markdown.curation_renewal_review import review_request
from html_to_markdown.enrichment.gates import request_hash


def test_smsv2_retired_fleet_mask_preserves_unrelated_controls_and_source():
    source, value, raw, digest, first, _ = source_and_proposal()
    for topic in value["topics"]:
        topic["media"][0]["masks"] = []
    first = {
        **first,
        "reason": "Remove the positive retired Fleet menu while preserving current controls.",
    }
    value["topics"][1]["media"][0]["masks"] = [first]
    original = deepcopy(value)
    result = compile_proposal(source, value, {digest: raw})
    assert value == original and result["proposal"] == original
    assert result["independent_validation_required"] is True
    assert "Use port 8443" in result["body"]
    transform = result["media_transforms"][digest]
    assert transform["topic"] == "smsv2-current"
    output = replay_mask(raw, transform["specification"])
    with Image.open(io.BytesIO(raw)) as before, Image.open(io.BytesIO(output)) as after:
        for y in range(16):
            for x in range(16):
                if 1 <= x < 4 and 1 <= y < 4:
                    assert after.getpixel((x, y)) == (255, 255, 255)
                else:
                    assert after.getpixel((x, y)) == before.getpixel((x, y))


def test_smsv2_and_legacy_masks_share_one_exact_final_asset():
    source, value, raw, digest, _, second = source_and_proposal()
    value["topics"][2]["media"][0]["masks"] = []
    value["topics"][1]["media"][0]["masks"] = [{**second, "reason": "Positive retired Fleet menu."}]
    original = deepcopy(value)
    result = compile_proposal(source, value, {digest: raw})
    assert value == original and len(result["media_transforms"]) == 1
    assert len(result["media_transforms"][digest]["specification"]["masks"]) == 2
    assert result["independent_validation_required"] is True


@pytest.mark.parametrize("topic_index", [3, 4])
def test_unrelated_topics_cannot_authorize_retirement_masks(topic_index):
    source, value, raw, digest, _, second = source_and_proposal()
    value["topics"][topic_index]["media"][0]["masks"] = [second]
    with pytest.raises(ValueError):
        compile_proposal(source, value, {digest: raw})


def test_new_mask_scope_keeps_complete_inputs_and_fixed_prompt_marker():
    source, _, _, _, _, _ = source_and_proposal()
    historical = review_request(source, [], legacy_masks=True)
    current = review_request(source, [], legacy_masks=False)
    assert historical["input"] == current["input"]
    assert historical["text"] == current["text"]
    assert historical["model"] == current["model"]
    assert historical["instructions"].endswith("Prompt version: curation-renewal/1")
    assert current["instructions"].endswith("Prompt version: curation-renewal/1")
    assert "Retirement mask scope version 2:" not in historical["instructions"]
    assert "Retirement mask scope version 2:" in current["instructions"]
    assert request_hash(historical) != request_hash(current)


def test_smsv2_mask_cannot_remove_the_whole_shared_image():
    source, value, raw, digest, first, _ = source_and_proposal()
    value["topics"][1]["media"][0]["masks"] = [first]
    value["topics"][1]["media"][0]["disposition"] = "remove"
    with pytest.raises(ValueError):
        compile_proposal(source, value, {digest: raw})


def test_smsv2_mask_requires_exact_original_media_bytes():
    source, value, raw, digest, first, _ = source_and_proposal()
    value["topics"][1]["media"][0]["masks"] = [first]
    with pytest.raises(ValueError):
        compile_proposal(source, value, {digest: raw + b"changed"})


def test_exact_old_unsupported_sms_mask_can_receive_validation_only():
    _, value, _, _, first, _ = source_and_proposal()
    for topic in value["topics"]:
        topic["media"][0]["masks"] = []
    value["topics"][1]["media"][0]["masks"] = [first]
    candidate = Proposal.model_validate(value)
    assert _qualified_compilation_failure(
        candidate,
        {
            "error": "retirement masks need one current AppStack or Legacy keep placement",
        },
    )
    assert not _qualified_compilation_failure(candidate, {"error": "source bytes changed"})
