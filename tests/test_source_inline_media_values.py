"""Existing media-only declarations require exact native guards, never new edits."""

import copy
import io

import pytest
from PIL import Image, ImageDraw

from html_to_markdown import source_candidate
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.media import all_frame_inputs
from html_to_markdown.models import PageMetadata
from html_to_markdown.source_inline_media_values import execution_proposal
from html_to_markdown.source_replacements import replacement_provenance
from html_to_markdown.source_review import (
    Label,
    MediaChange,
    PrivacyDecision,
    SyntheticValue,
    preview_media,
)


@pytest.fixture
def media_only():
    image = Image.new("RGB", (180, 50), "white")
    ImageDraw.Draw(image).text((3, 3), "original-node", fill="black")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    raw = stream.getvalue()
    digest = sha(raw)
    literal = "original-node"
    rectangle = [0, 0, 120, 30]
    context = {
        "media": {digest: {"frame_count": 1, "frames": [{"frame": 0}]}},
        "confirmed_media_values": [
            {
                "media_sha256": digest,
                "frame": 0,
                "rectangle": rectangle,
                "value": literal,
                "value_sha256": sha(literal),
            }
        ],
    }
    proposal = PrivacyDecision(
        identity="article",
        binding_sha256="a" * 64,
        findings=[],
        values=[],
        text_changes=[],
        media_changes=[
            MediaChange(
                source_sha256=digest,
                rectangles=[rectangle],
                labels=[
                    Label(
                        rectangle=rectangle,
                        source_value_sha256=sha(literal),
                        text="demo-node",
                        size=12,
                    )
                ],
                frames=[],
                strip_metadata=True,
                reason="Replace the identifying node name.",
            )
        ],
        unresolved=[],
    )
    return context, proposal, raw


def test_exact_media_only_declarations_render_and_replay_without_changing_proposal(media_only):
    context, proposal, raw = media_only
    original = (copy.deepcopy(context), proposal.model_dump())
    with pytest.raises(ValueError, match="replacements disagree"):
        preview_media(raw, proposal.media_changes[0], {})
    effective, proof = execution_proposal(context, proposal)
    assert len(effective.values) == 1 and proof["new_editor_grants"] == 0
    assert execution_proposal(context, proposal) == (effective, proof)
    values = {item.source_sha256: item.replacement for item in effective.values}
    output, _ = preview_media(raw, effective.media_changes[0], values)
    repeated, _ = preview_media(raw, effective.media_changes[0], values)
    assert output == repeated and output != raw
    with Image.open(io.BytesIO(raw)) as before, Image.open(io.BytesIO(output)) as after:
        assert after.size == before.size
        assert after.getpixel((170, 45)) == before.getpixel((170, 45))
    assert (context, proposal.model_dump()) == original


@pytest.mark.parametrize("damage", ["media", "frame", "rectangle", "literal", "missing", "count"])
def test_missing_or_changed_native_binding_rejects_declaration(media_only, damage):
    context, proposal, _ = media_only
    changed = copy.deepcopy(context)
    observation = changed["confirmed_media_values"][0]
    if damage == "media":
        observation["media_sha256"] = "b" * 64
    elif damage == "frame":
        observation["frame"] = 1
    elif damage == "rectangle":
        observation["rectangle"][2] -= 1
    elif damage == "literal":
        observation["value"] += "changed"
    elif damage == "missing":
        changed["confirmed_media_values"] = []
    else:
        next(iter(changed["media"].values()))["frame_count"] = 2
    with pytest.raises(ValueError):
        execution_proposal(changed, proposal)


def test_conflicting_inline_labels_reject_before_render(media_only):
    context, proposal, _ = media_only
    label = proposal.media_changes[0].labels[0]
    proposal.media_changes[0].labels.append(label.model_copy(update={"text": "other-node"}))
    with pytest.raises(ValueError, match="conflicting"):
        execution_proposal(context, proposal)


def test_identifying_region_does_not_assert_an_unreadable_literal(media_only):
    context, proposal, _ = media_only
    observation = context["confirmed_media_values"][0]
    observation.update(value=None, guard_kind="identifying_region")
    effective, proof = execution_proposal(context, proposal)
    assert effective.values[0].replacement == "demo-node"
    assert proof["bindings"][0]["guard_kind"] == "identifying_region"
    assert proof["bindings"][0]["source_literal_confirmed"] is False
    observation["guard_kind"] = "visible_text"
    with pytest.raises(ValueError, match="independent native guard"):
        execution_proposal(context, proposal)


def test_metadata_only_media_changes_do_not_require_label_evidence(media_only):
    context, proposal, _ = media_only
    proposal.media_changes[0].labels = []
    context.clear()
    assert execution_proposal(context, proposal) == (proposal, None)


def test_existing_explicit_values_keep_their_original_strict_comparison(media_only):
    context, proposal, raw = media_only
    source = proposal.media_changes[0].labels[0].source_value_sha256
    proposal.values = [SyntheticValue(source_sha256=source, replacement="different-node")]
    effective, proof = execution_proposal(context, proposal)
    assert effective is proposal and proof is None
    with pytest.raises(ValueError, match="replacements disagree"):
        preview_media(raw, effective.media_changes[0], {source: "different-node"})


def test_global_animation_labels_require_independent_guards_in_every_frame(media_only):
    context, proposal, _ = media_only
    digest = proposal.media_changes[0].source_sha256
    context["media"][digest] = {"frame_count": 2, "frames": [{"frame": 0}, {"frame": 1}]}
    with pytest.raises(ValueError, match="independent native guard"):
        execution_proposal(context, proposal)
    second = {**context["confirmed_media_values"][0], "frame": 1}
    context["confirmed_media_values"].append(second)
    effective, proof = execution_proposal(context, proposal)
    assert len(effective.values) == 1 and len(proof["bindings"]) == 2


def test_shared_renderer_preserves_originals_and_records_exact_inline_provenance(
    media_only, tmp_path
):
    context, proposal, raw = media_only
    article = "content/my-f5-com/inline-label/index.md"
    asset = "content/my-f5-com/inline-label/assets/original.png"
    path = tmp_path / "capture" / asset
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    context.update(
        identity=proposal.identity,
        binding_sha256=proposal.binding_sha256,
        metadata=PageMetadata(
            sourceId="my-f5-com",
            title="Cloud load balancer",
            slug="inline-label",
            category="Guides",
            url="https://my.f5.com/inline-label",
        ).model_dump(mode="json"),
        body="# Cloud load balancer\n\nKeep port 8443.\n\n![Node](assets/original.png)\n",
        findings=[],
    )
    item = {
        "identity": proposal.identity,
        "article_path": article,
        "published_path": article,
        "media": [
            {
                "path": asset,
                "sha256": sha(raw),
                "media_type": "image/png",
                "url": "https://my.f5.com/original.png",
            }
        ],
    }
    before = (copy.deepcopy(context), proposal.model_dump(), path.read_bytes())

    def frames(path, *, perform_ocr=True):
        return all_frame_inputs(path, perform_ocr=False)

    def media_context(*args, **kwargs):
        return source_candidate.media_context(*args, **kwargs, frame_inputs=frames)

    candidate, _, _, files = source_candidate.render_source_proposal(
        tmp_path / "capture",
        tmp_path / "review",
        {"item": item},
        context,
        proposal,
        media_context=media_context,
    )
    assert "Keep port 8443." in candidate["body"]
    assert len(candidate["inline_media_values"]["bindings"]) == 1
    assert candidate["inline_media_values"]["original_proposal_sha256"] == sha(
        json_bytes(proposal.model_dump())
    )
    assert {name: sha(data) for name, data in files.items()} == candidate["file_hashes"]
    assert (context, proposal.model_dump(), path.read_bytes()) == before
    assert not replacement_provenance(context, candidate, proposal)
    changed = copy.deepcopy(candidate)
    changed["inline_media_values"]["original_proposal_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="provenance changed"):
        replacement_provenance(context, changed, proposal)
