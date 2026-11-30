"""Both admission paths preserve exact OCR/native guards through shared rendering."""

# Exercise the production admission compiler and unapproved original-source renderer.
# pylint: disable=protected-access
import copy
import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from test_source_existing_context import call, prepared
from test_source_ocr_edits import ORIGINAL, REPLACEMENT, case

from html_to_markdown import source_candidate, source_review_jobs
from html_to_markdown.curation import json_bytes
from html_to_markdown.enrichment.analysis import sha
from html_to_markdown.enrichment.media import all_frame_inputs
from html_to_markdown.source_existing_context import compile_source_proposal
from html_to_markdown.source_ocr_edits import compile_text
from html_to_markdown.source_phase_bindings import privacy_context


def original_ocr(capture, tmp_path, monkeypatch, path_kind):
    """Pin real source pixels with a deterministic saved OCR observation."""
    image = Image.new("RGB", (240, 40), "white")
    ImageDraw.Draw(image).text((2, 2), ORIGINAL, fill="black")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    raw = stream.getvalue()
    digest = sha(raw)
    inventory = json.loads((capture / "inventory.json").read_bytes())
    path = capture / Path(inventory["documents"][0]["article_path"]).parent / "assets/sample.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    inventory["documents"][0]["media"] = [
        {
            "path": path.relative_to(capture).as_posix(),
            "sha256": digest,
            "media_type": "image/png",
            "url": "https://my.f5.com/sample.png",
        }
    ]
    (capture / "inventory.json").write_bytes(json_bytes(inventory))

    def frames(path, *, perform_ocr=True):
        # Native representation, hash and geometry verification remain real.
        result = all_frame_inputs(path, perform_ocr=False)
        if perform_ocr:
            text = ORIGINAL if sha(path.read_bytes()) == digest else REPLACEMENT
            for _, info in result:
                info["text"] = text
        return result

    monkeypatch.setattr(source_review_jobs, "all_frame_inputs", frames)
    render = source_candidate.render_source_proposal

    def candidate_frames(*args, **kwargs):
        return source_candidate.media_context(*args, **kwargs, frame_inputs=frames)

    def candidate_render(*args, **kwargs):
        kwargs["media_context"] = candidate_frames
        return render(*args, **kwargs)

    monkeypatch.setattr(source_candidate, "render_source_proposal", candidate_render)
    current, original, saved, context = prepared(capture, tmp_path)
    _, proposal = case()
    proposal.identity = context["identity"]
    proposal.binding_sha256 = context["binding_sha256"]
    proposal.text_changes[0].field = f"media/{digest}/0/ocr"
    proposal.media_changes[0].source_sha256 = digest
    assert not context["findings"]
    ev = saved["phases"]["privacy"]
    ev["response"]["output"][0]["content"][0]["text"] = json.dumps(proposal.model_dump())
    ev["response_sha256"] = sha(json.dumps(ev["response"], sort_keys=True, separators=(",", ":")))
    original.write_bytes(json_bytes(saved))
    if path_kind == "ordinary":
        saved = json.loads(current.read_bytes())
        context, _ = source_review_jobs._context(capture, tmp_path / "review", saved)
        proposal.binding_sha256 = privacy_context(context)["binding_sha256"]
    return current, original, saved, context, proposal, raw


@pytest.mark.parametrize("path", ["ordinary", "existing"])
def test_shared_compiler_preserves_ocr_guard_source_and_real_native_transformation(
    capture, tmp_path, monkeypatch, path
):
    current, original, saved, context, proposal, raw = original_ocr(
        capture, tmp_path, monkeypatch, path
    )
    before = (
        current.read_bytes(),
        original.read_bytes(),
        copy.deepcopy(context),
        proposal.model_dump(),
    )
    if path == "ordinary":
        result = source_review_jobs._compile(
            capture, tmp_path / "candidate", saved, context, proposal
        )
    else:
        qualified = call(capture, current, original)
        result = compile_source_proposal(
            capture, tmp_path / "candidate", current, original, qualified
        )
        assert qualified["new_editor_allowances"] == 0 and not qualified["admission_approved"]
    candidate, _, _, files = result
    guard = candidate["ocr_edit_guards"]
    assert guard == compile_text(context, proposal)[2]
    assert guard["changes"][0]["media_sha256"] == sha(raw)
    assert guard["changes"][0]["frame"] == 0
    assert ORIGINAL not in json_bytes(guard).decode()
    assert candidate["body"] == context["body"]
    assert "curl --retry 3" in candidate["body"] and "30 seconds" in candidate["body"]
    assert {name: sha(data) for name, data in files.items()} == candidate["file_hashes"]
    native = next(data for name, data in files.items() if name.endswith(".png"))
    assert sha(native) != sha(raw)
    with Image.open(io.BytesIO(raw)) as source, Image.open(io.BytesIO(native)) as rendered:
        assert source.size == rendered.size
        assert rendered.getpixel((200, 35)) == source.getpixel((200, 35))
        assert rendered.tobytes() != source.tobytes()
    assert (current.read_bytes(), original.read_bytes(), context, proposal.model_dump()) == before


@pytest.mark.parametrize("path", ["ordinary", "existing"])
def test_shared_compiler_rejects_changed_ocr_span_before_native_render(
    capture, tmp_path, monkeypatch, path
):
    current, original, saved, context, proposal, _ = original_ocr(
        capture, tmp_path, monkeypatch, path
    )
    proposal.text_changes[0].source_sha256 = "f" * 64
    if path == "ordinary":
        with pytest.raises(ValueError, match="OCR"):
            source_review_jobs._compile(capture, tmp_path / "candidate", saved, context, proposal)
    else:
        ev = saved["phases"]["privacy"]
        ev["response"]["output"][0]["content"][0]["text"] = json.dumps(proposal.model_dump())
        ev["response_sha256"] = sha(
            json.dumps(ev["response"], sort_keys=True, separators=(",", ":"))
        )
        original.write_bytes(json_bytes(saved))
        qualified = call(capture, current, original)
        with pytest.raises(ValueError, match="OCR"):
            compile_source_proposal(capture, tmp_path / "candidate", current, original, qualified)
    assert not (tmp_path / "candidate/reviewed").exists()
