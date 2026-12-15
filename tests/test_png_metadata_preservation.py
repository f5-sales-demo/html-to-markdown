"""Exercise exact source metadata, actual rendered pixels and independent replay."""

import binascii
import copy
import hashlib
import io
import struct

import pytest
from PIL import Image, PngImagePlugin

from html_to_markdown.community_media import (
    apply_labels_and_rectangles,
    privacy_png,
    reviewed_media,
)
from html_to_markdown.errors import PublicationBlockedError
from html_to_markdown.media_encoding import png_bytes
from html_to_markdown.png_metadata import metadata_proof, preserve_png_metadata
from html_to_markdown.source_review import MediaChange, preview_media


def source():
    image = Image.new("RGB", (32, 20), "navy")
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Description", "retained exact text")
    metadata.add_itxt("Localized", "résumé", lang="fr")
    metadata.add_text("Compressed", "repeat " * 80, zip=True)
    stream = io.BytesIO()
    image.save(stream, format="PNG", dpi=(144, 144), pnginfo=metadata)
    return stream.getvalue()


def encoded_info(raw):
    with Image.open(io.BytesIO(raw)) as image:
        image.load()
        return image.info.copy(), image.convert("RGBA").tobytes()


def test_preserves_exact_metadata_and_rendered_pixels():
    original = source()
    image = Image.new("RGB", (32, 20), "navy")
    image.putpixel((3, 4), (255, 255, 255))
    rendered = png_bytes(image, encoding_version=2)
    transform = {"strip_metadata": False, "png_metadata": metadata_proof(original)}
    result = preserve_png_metadata(original, rendered, transform)
    assert encoded_info(result)[0] == encoded_info(original)[0]
    assert encoded_info(result)[1] == encoded_info(rendered)[1]
    assert metadata_proof(result) == metadata_proof(original)
    assert preserve_png_metadata(original, result, transform) == result


@pytest.mark.parametrize("strip", [False, True])
def test_historical_receipts_do_not_change(strip):
    original = source()
    rendered = png_bytes(Image.new("RGB", (32, 20)))
    assert preserve_png_metadata(original, rendered, {"strip_metadata": strip}) == rendered


@pytest.mark.parametrize("field", ["version", "sha256", "chunks"])
def test_rejects_changed_source_proof(field):
    original = source()
    proof = copy.deepcopy(metadata_proof(original))
    proof[field] = [] if field == "chunks" else "changed"
    rendered = png_bytes(Image.new("RGB", (32, 20)))
    with pytest.raises(ValueError, match="original proof"):
        preserve_png_metadata(original, rendered, {"strip_metadata": False, "png_metadata": proof})


@pytest.mark.parametrize("strip", [True, None, 0])
def test_rejects_conflicting_stripping_authority(strip):
    original = source()
    with pytest.raises(ValueError, match="stripping authorization"):
        preserve_png_metadata(
            original, original, {"strip_metadata": strip, "png_metadata": metadata_proof(original)}
        )


@pytest.mark.parametrize("change", ["crc", "truncated", "trailing", "missing_image"])
def test_rejects_malformed_source_bytes(change):
    original = source()
    if change == "crc":
        original = original[:40] + bytes([original[40] ^ 1]) + original[41:]
    elif change == "truncated":
        original = original[:-1]
    elif change == "trailing":
        original += b"extra"
    else:
        original = original[:33] + original[-12:]
    with pytest.raises(ValueError):
        metadata_proof(original)


def test_unknown_ancillary_metadata_is_explicitly_rejected():
    original = source()
    kind, data = b"vpAg", b"retained unknown"
    raw = (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)
    )
    with pytest.raises(ValueError, match="unsupported PNG metadata"):
        metadata_proof(original[:33] + raw + original[33:])


def test_metadata_free_and_non_png_do_not_add_a_contract():
    assert metadata_proof(png_bytes(Image.new("RGB", (32, 20)))) is None
    assert metadata_proof(b"GIF89a") is None


@pytest.mark.parametrize("strip", [False, True])
def test_source_compiler_honors_original_metadata_directive(strip):
    original = source()
    change = MediaChange(
        source_sha256=hashlib.sha256(original).hexdigest(),
        rectangles=[[1, 2, 5, 7]],
        labels=[],
        frames=[],
        strip_metadata=strip,
        reason="independently reviewed identifying region",
    )
    saved = change.model_dump_json()
    candidate, transform = preview_media(original, change, {})
    assert change.model_dump_json() == saved
    assert ("png_metadata" in transform) is (not strip)
    assert encoded_info(candidate)[0] == ({} if strip else encoded_info(original)[0])
    policy = {
        "assets": {"captured": hashlib.sha256(original).hexdigest()},
        "asset_redactions": {"captured": transform},
    }
    assert reviewed_media(original, "captured", policy)[0] == candidate


def test_independent_media_replay_produces_exact_metadata_and_pixels():
    original = source()
    image = Image.new("RGB", (32, 20), "navy")
    transform = {
        "rectangles": [[1, 2, 5, 7]],
        "labels": [],
        "strip_metadata": False,
        "png_encoding": "portable-2",
        "png_metadata": metadata_proof(original),
    }
    apply_labels_and_rectangles(image, transform)
    expected = preserve_png_metadata(original, privacy_png(image, transform), transform)
    transform["output_sha256"] = hashlib.sha256(expected).hexdigest()
    policy = {
        "assets": {"captured": hashlib.sha256(original).hexdigest()},
        "asset_redactions": {"captured": transform},
    }
    actual, mime = reviewed_media(original, "captured", policy)
    assert actual == expected and mime == "image/png"
    assert encoded_info(actual)[0] == encoded_info(original)[0]
    changed = copy.deepcopy(policy)
    changed["asset_redactions"]["captured"]["png_metadata"]["sha256"] = "0" * 64
    with pytest.raises(PublicationBlockedError, match="invalid"):
        reviewed_media(original, "captured", changed)


@pytest.mark.parametrize("disposition", ["accepted", "policy_excluded"])
def test_historical_png_replay_is_exact_and_scoped(monkeypatch, disposition):
    from html_to_markdown import policy_activation
    from html_to_markdown import review_controller_compatibility as registry
    from html_to_markdown.png_metadata import historical_png_replay

    original = source()
    source_sha = hashlib.sha256(original).hexdigest()
    change = MediaChange(
        source_sha256=source_sha,
        rectangles=[[1, 2, 5, 7]],
        labels=[],
        frames=[],
        strip_metadata=False,
        reason="independently reviewed identifying region",
    )
    current, transform = preview_media(original, change, {})
    retained = {key: value for key, value in transform.items() if key != "png_metadata"}
    with Image.open(io.BytesIO(original)) as image:
        clean = Image.new("RGB", image.size)
        clean.paste(image)
    apply_labels_and_rectangles(clean, retained)
    historical = privacy_png(clean, retained)
    retained["output_sha256"] = hashlib.sha256(historical).hexdigest()

    original_registry = registry.read_registry()
    item = next(
        value for value in original_registry["previous"] if value["software_tag"] == "v1.14.59"
    )
    monkeypatch.setattr(
        policy_activation, "controller_digest", lambda: original_registry["controller_sha256"]
    )
    saved = {
        "binding": {"request_context_sha256": item["request_context_sha256"]},
        "disposition": disposition,
        "phases": {"validation": {"error": None}},
        "transforms": {source_sha: retained},
    }
    with historical_png_replay(saved):
        assert preview_media(original, change, {}) == (historical, retained)
    assert preview_media(original, change, {}) == (current, transform)
    retained["output_sha256"] = "0" * 64
    with historical_png_replay(saved), pytest.raises(ValueError, match="exact admitted transform"):
        preview_media(original, change, {})
    saved["binding"]["request_context_sha256"] = "a" * 64
    with historical_png_replay(saved):
        assert preview_media(original, change, {}) == (current, transform)
