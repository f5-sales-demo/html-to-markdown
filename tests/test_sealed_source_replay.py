"""Record-specific historical outputs require the exact sealed capture custody."""

import json
from hashlib import sha256

import pytest
from PIL import Image, ImageDraw

from html_to_markdown import sealed_source_replay
from html_to_markdown.community_media import draw_label, historical_privacy_labels


@pytest.fixture
def registered(monkeypatch, tmp_path):
    capture = tmp_path / "capture"
    capture.mkdir()
    inventory = capture / "inventory.json"
    inventory.write_text('{"documents":[]}')
    identity = "docs-cloud-f5-com:exact-archived-case"
    record = tmp_path / "record.json"
    saved = {
        "disposition": "accepted",
        "item": {"identity": identity},
        "binding": {"curation_policy_sha256": "c" * 64, "api_policy_sha256": "a" * 64},
    }
    record.write_text(json.dumps(saved))
    digest = sha256(record.read_bytes()).hexdigest()
    selected = {
        "identity": identity,
        "curation_policy_sha256": "c" * 64,
        "content_policy_sha256": "a" * 64,
        "capture_inventory_sha256": sha256(inventory.read_bytes()).hexdigest(),
    }
    registry = {"records": {digest: selected}}
    monkeypatch.setattr(sealed_source_replay, "_registry", lambda: registry)
    return capture, record, saved, digest


def test_unregistered_record_uses_the_ordinary_reader(registered, tmp_path):
    capture, record, saved, _ = registered
    assert (
        sealed_source_replay.replay_sealed_history(capture, tmp_path, record, saved, "0" * 64)
        is None
    )


def test_registered_record_rejects_changed_capture_before_child_process(registered, tmp_path):
    capture, record, saved, digest = registered
    (capture / "inventory.json").write_text("{}")
    with pytest.raises(ValueError, match="capture inventory changed"):
        sealed_source_replay.replay_sealed_history(capture, tmp_path, record, saved, digest)


def test_registered_record_refuses_changed_original_bytes(registered, tmp_path):
    capture, record, saved, digest = registered
    record.write_text("{}")
    with pytest.raises(ValueError, match="scope does not match"):
        sealed_source_replay.replay_sealed_history(capture, tmp_path, record, saved, digest)


def test_historical_split_label_requires_the_exact_reviewed_placement():
    rectangle = [0, 0, 100, 80]
    text = "Example\nlabel"
    label = {"rectangle": rectangle, "text": text, "size": 14}
    original = Image.new("RGB", (100, 80), "white")
    observed = original.copy()
    observed_draw = ImageDraw.Draw(observed)

    with pytest.raises(ValueError, match="control character"):
        draw_label(observed_draw, label)
    with historical_privacy_labels(frozenset({(text, tuple(rectangle), 14)})):
        with pytest.raises(ValueError, match="control character"):
            draw_label(observed_draw, {**label, "rectangle": [1, 0, 100, 80]})
        draw_label(observed_draw, label)
    with pytest.raises(ValueError, match="control character"):
        draw_label(observed_draw, label)

    expected = original.copy()
    expected_draw = ImageDraw.Draw(expected)
    draw_label(expected_draw, {**label, "text": "Example", "rectangle": [0, 0, 100, 40]})
    draw_label(expected_draw, {**label, "text": "label", "rectangle": [0, 40, 100, 80]})
    assert observed.tobytes() == expected.tobytes()
